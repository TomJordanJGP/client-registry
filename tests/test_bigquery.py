import uuid

import pandas as pd
import pytest

from registry import bq, config
from registry.names import name_key

pytestmark = pytest.mark.bq


def test_dataset_has_tables_lock_row_and_starting_lists(bqds):
    cl, ds = bqds
    import create_dataset
    create_dataset.build(cl, ds)                       # a rerun must not add anything twice
    for table in ("client_list", "client_mapping", "client_details", "not_duplicates", "change_log",
                  "client_successors", "list_values"):
        assert bq.count(cl, ds, table) == 0
    assert bq.count(cl, ds, "write_lock") == 1
    assert bq.count(cl, ds, "capture_methods") == len(config.STARTING_CAPTURE_METHODS)
    assert bq.count(cl, ds, "output_feeds") == len(config.STARTING_OUTPUT_FEEDS)


def _v(value):
    """A SQL literal for these fixed test rows (test data only, never user input)."""
    if value is None:
        return "NULL"
    return str(value) if isinstance(value, int) else f"'{value}'"


def _insert_bad_rows(cl, ds):
    """One row (or pair) breaking each rule, inserted directly (the app could never write these)."""
    stamp = "CURRENT_TIMESTAMP(), 't', CURRENT_TIMESTAMP(), 't'"

    def client(i, name, boards="jobsgopublic", feed=None, status="active", since="CURRENT_TIMESTAMP()"):
        return (f"({i}, {_v(name)}, {_v(name_key(name))}, {_v(boards)}, {_v(feed)}, {_v(status)}, {stamp}, "
                f"{since})")

    def row(mid, cid, name, method, jid, status="active"):
        return (f"({_v(mid)}, {_v(cid)}, {_v(name_key(cid) or None)}, {_v(name)}, {_v(name_key(name))}, "
                f"{_v(method)}, {_v(jid)}, {_v(status)}, {stamp})")

    clients = [client(1, "Dup Id A"), client(1, "Dup Id B"), client(2, "Same Name"), client(3, "Same  Name"),
               client(4, "No Boards", boards=None), client(5, "Odd Feed", feed="Carrier Pigeon"),
               client(6, "Gone", status="merged"), client(7, "Old Word", status="retired"),
               client(8, "Long New", status="new", since="TIMESTAMP '2020-01-01'"),
               client(9, "Just New", status="new")]
    rows = [row("a", "100", "A", "ATS", 2), row("b", "100", "B", "ATS", 2),
            row("c", None, "No Id", "ATS", 2),
            row("d", "Highmoor", "Highmoor Council", "MyJobsScotland", 2),
            row("k", None, "Highmoor  Council.", "Tribepad feed", 2),
            row("e", None, "Some Scrape", "Individual scrape", 2),
            row("f", "200", "Orphan", "ATS", None),
            row("g", "300", "Pending With Id", "ATS", 2, "pending"),
            row("h", "400", "To Merged", "ATS", 6),
            row("l", "700", "To Nowhere", "ATS", 77),
            row("i", "500", "Fax", "Fax", 2), row("j", "600", "No Method", None, 2)]
    bq.run(cl, bq.render("INSERT INTO `{ds}.client_list` VALUES " + ", ".join(clients), ds))
    bq.run(cl, bq.render("INSERT INTO `{ds}.client_mapping` VALUES " + ", ".join(rows), ds))
    bq.run(cl, bq.render(
        "INSERT INTO `{ds}.client_details` (jobiqo_org_id, updated_at, updated_by) VALUES "
        "(99, CURRENT_TIMESTAMP(), 't'), (2, CURRENT_TIMESTAMP(), 't'), (2, CURRENT_TIMESTAMP(), 't')", ds))
    bq.run(cl, bq.render(
        "INSERT INTO `{ds}.client_details` (jobiqo_org_id, tier, paid_basis, paid_from, paid_until, updated_at,"
        " updated_by) VALUES (3, 'paid', 'organisation', '2020-01-01', '2020-12-31', CURRENT_TIMESTAMP(), 't'),"
        " (4, 'organic', NULL, '2099-06-01', '2099-01-01', CURRENT_TIMESTAMP(), 't'),"
        " (5, 'gold', 'advert', NULL, NULL, CURRENT_TIMESTAMP(), 't'),"
        " (8, 'paid', 'organisation', '2020-01-01', '2099-12-31', CURRENT_TIMESTAMP(), 't')", ds))
    bq.run(cl, bq.render(                                  # rules 12 and 13: values off their lists, a bad code
        "INSERT INTO `{ds}.client_details` (jobiqo_org_id, government_code, ats_platform, client_type, council_tier,"
        " hq_region, hq_country, updated_at, updated_by) VALUES (7, 'E0700001', 'Nope', 'Nope', 'Abolished',"
        " 'Narnia', 'UK', CURRENT_TIMESTAMP(), 't'), (9, 'URN: 146368', NULL, NULL, NULL, NULL, NULL,"
        " CURRENT_TIMESTAMP(), 't')", ds))                # a register ID is a good code
    bq.run(cl, bq.render(                                  # rule 11: 6 is merged with no successor; 9 isn't merged
        "INSERT INTO `{ds}.client_successors` (jobiqo_org_id, successor_id, change_type, added_at, added_by)"
        " VALUES (9, 88, 'merged', CURRENT_TIMESTAMP(), 't')", ds))


def test_problems_view_reports_every_rule(bqds):
    cl, _ = bqds
    import create_dataset
    ds = f"client_registry_test_{uuid.uuid4().hex[:8]}"      # own dataset: these rows stay broken
    create_dataset.build(cl, ds)
    try:
        _insert_bad_rows(cl, ds)
        problems = bq.read(cl, f"SELECT * FROM `{config.ds(ds)}.problems`")
        assert set(problems["rule"]) == set(range(1, 14))
        assert sorted(problems[problems["rule"] == 11]["row_key"]) == ["6", "9", "9"]
        assert sorted(problems[problems["rule"] == 12]["problem"]) == sorted(
            f"{f} not on the list" for f in ("ATS platform", "Client type", "Council tier", "HQ region", "HQ country"))
        assert problems[problems["rule"] == 13]["row_key"].tolist() == ["7"]
        by_problem = problems.groupby("problem").size().to_dict()
        assert by_problem["Points to a merged or dissolved client"] == 1
        assert by_problem["Points to a client that is missing"] == 1
        assert by_problem["Still New after 90 days: set it to Active or Dormant"] == 1   # not 'Just New'
        assert problems[problems["problem"] == "Status not valid"]["detail"].tolist() == ["retired"]
        assert by_problem["Client_ID missing"] == 1               # the scrape row needs none
        assert by_problem["Client_ID should be blank: the source matches on the name"] == 1
        assert by_problem["Name appears more than once for sources matched on names"] == 1
        assert by_problem["Capture method missing or not on the list"] == 2
        paid_ended = "Paid, but the contract has ended: renew the dates or set it to organic"
        assert problems[problems["problem"] == paid_ended]["row_key"].tolist() == ["3"]   # not 8: still running
        assert problems[problems["problem"] == "Paid from a date after paid until"]["row_key"].tolist() == ["4"]
        assert problems[problems["problem"] == "Tier or paid basis not valid"]["row_key"].tolist() == ["5"]
        tiers = bq.read(cl, f"SELECT jobiqo_org_id, tier FROM `{config.ds(ds)}.master_client_list`"
                            " WHERE jobiqo_org_id IN (3, 9)").set_index("jobiqo_org_id")["tier"]
        assert tiers[3] == "paid" and pd.isna(tiers[9])           # a blank tier stays blank: not set yet
    finally:
        cl.delete_dataset(config.ds(ds), delete_contents=True, not_found_ok=True)


def test_views_answer_on_an_empty_dataset(bqds):
    cl, ds = bqds
    for view in ("master_client_list", "master_client_mapping", "problems"):
        assert bq.read(cl, f"SELECT * FROM `{config.ds(ds)}.{view}`").empty
