import uuid

import pytest

from registry import bq, config
from registry.names import name_key

pytestmark = pytest.mark.bq


def test_dataset_has_tables_lock_row_and_starting_lists(bqds):
    cl, ds = bqds
    import create_dataset
    create_dataset.build(cl, ds)                       # a rerun must not add anything twice
    for table in ("client_list", "client_mapping", "client_details", "not_duplicates", "change_log"):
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
    rows = [row("a", "100", "A", "Ats client", 2), row("b", "100", "B", "Ats client", 2),
            row("c", None, "No Id", "Ats client", 2),
            row("d", "Highmoor", "Highmoor Council", "MyJobsScotland", 2),
            row("k", None, "Highmoor  Council.", "All tribepad feed", 2),
            row("e", None, "Some Scrape", "Individual scrape", 2),
            row("f", "200", "Orphan", "Ats client", None),
            row("g", "300", "Pending With Id", "Ats client", 2, "pending"),
            row("h", "400", "To Merged", "Ats client", 6),
            row("l", "700", "To Nowhere", "Ats client", 77),
            row("i", "500", "Fax", "Fax", 2), row("j", "600", "No Method", None, 2)]
    bq.run(cl, bq.render("INSERT INTO `{ds}.client_list` VALUES " + ", ".join(clients), ds))
    bq.run(cl, bq.render("INSERT INTO `{ds}.client_mapping` VALUES " + ", ".join(rows), ds))
    bq.run(cl, bq.render(
        "INSERT INTO `{ds}.client_details` (jobiqo_org_id, updated_at, updated_by) VALUES "
        "(99, CURRENT_TIMESTAMP(), 't'), (2, CURRENT_TIMESTAMP(), 't'), (2, CURRENT_TIMESTAMP(), 't')", ds))


def test_problems_view_reports_every_rule(bqds):
    cl, _ = bqds
    import create_dataset
    ds = f"client_registry_test_{uuid.uuid4().hex[:8]}"      # own dataset: these rows stay broken
    create_dataset.build(cl, ds)
    try:
        _insert_bad_rows(cl, ds)
        problems = bq.read(cl, f"SELECT * FROM `{config.ds(ds)}.problems`")
        assert set(problems["rule"]) == set(range(1, 10))
        by_problem = problems.groupby("problem").size().to_dict()
        assert by_problem["Points to a merged or dissolved client"] == 1
        assert by_problem["Points to a client that is missing"] == 1
        assert by_problem["Still New after 90 days: set it to Active or Dormant"] == 1   # not 'Just New'
        assert problems[problems["problem"] == "Status not valid"]["detail"].tolist() == ["retired"]
        assert by_problem["Client_ID missing"] == 1               # the scrape row needs none
        assert by_problem["Client_ID should be blank: the source matches on the name"] == 1
        assert by_problem["Name appears more than once for sources matched on names"] == 1
        assert by_problem["Capture method missing or not on the list"] == 2
    finally:
        cl.delete_dataset(config.ds(ds), delete_contents=True, not_found_ok=True)


def test_views_answer_on_an_empty_dataset(bqds):
    cl, ds = bqds
    for view in ("master_client_list", "master_client_mapping", "problems"):
        assert bq.read(cl, f"SELECT * FROM `{config.ds(ds)}.{view}`").empty
