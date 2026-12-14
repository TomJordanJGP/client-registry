from concurrent.futures import ThreadPoolExecutor
from datetime import date

import pandas as pd
import pytest

from registry import bq, config, writes
from registry.writes import NewMapping, RuleError

pytestmark = pytest.mark.bq


def rows(cl, ds, table, where="TRUE"):
    return bq.read(cl, f"SELECT * FROM `{config.ds(ds)}.{table}` WHERE {where}")


def test_add_client_with_mapping_writes_both_and_logs(bqds):
    cl, ds = bqds
    writes.add_client(cl, ds, "tom@test", 9001, "Test Borough Council", "jobsgopublic,lgjobs", "JGP ATS",
                      mapping=NewMapping("90001", "Test Borough Council", "Ats client"))
    assert len(rows(cl, ds, "client_list", "jobiqo_org_id = 9001")) == 1
    m = rows(cl, ds, "client_mapping", "client_id = '90001'")
    assert m.iloc[0]["jobiqo_org_id"] == 9001 and m.iloc[0]["status"] == "active"
    assert len(rows(cl, ds, "change_log", "changed_by = 'tom@test'")) == 2


def test_duplicate_id_or_name_is_refused_and_nothing_is_written(bqds):
    cl, ds = bqds
    writes.add_client(cl, ds, "t", 9002, "Unique Trust", "lgjobs", None)
    before = bq.count(cl, ds, "change_log")
    with pytest.raises(RuleError, match="already in the client list"):
        writes.add_client(cl, ds, "t", 9002, "Other Name", "lgjobs", None)
    with pytest.raises(RuleError, match="already has this name"):
        writes.add_client(cl, ds, "t", 9003, "Unique  Trust.", "lgjobs", None)
    with pytest.raises(RuleError, match="needs a Client_ID"):   # mapping fails after the client insert...
        writes.add_client(cl, ds, "t", 9004, "Rolled Back Trust", "lgjobs", None,
                          mapping=NewMapping(None, "Rolled Back Trust", "Ats client"))
    assert rows(cl, ds, "client_list", "jobiqo_org_id = 9004").empty   # ...and the whole save rolled back
    assert bq.count(cl, ds, "change_log") == before


def test_new_client_takes_over_a_pending_row(bqds):
    cl, ds = bqds
    mid = writes.add_mapping(cl, ds, "t", None, "Waiting Employer", "MyJobsScotland", None)
    assert rows(cl, ds, "client_mapping", f"mapping_id = '{mid}'").iloc[0]["status"] == "pending"
    writes.add_client(cl, ds, "t", 9005, "Waiting Employer", "jobsgopublic", "JGP Scrape | My Jobs Scotland",
                      pending_mapping_id=mid)
    now = rows(cl, ds, "client_mapping", f"mapping_id = '{mid}'").iloc[0]
    assert now["status"] == "active" and now["jobiqo_org_id"] == 9005


def test_bad_job_boards_or_output_feed_are_refused(bqds):
    cl, ds = bqds
    with pytest.raises(RuleError, match="jobsgopublic, lgjobs or both"):
        writes.add_client(cl, ds, "t", 9006, "Boardless", "", None)
    with pytest.raises(RuleError, match="output feed from the list"):
        writes.add_client(cl, ds, "t", 9006, "Boardless", "lgjobs", "Carrier pigeon")


def test_mapping_key_rules(bqds):
    cl, ds = bqds
    writes.add_client(cl, ds, "t", 9007, "Keys Council", "jobsgopublic", None)
    writes.add_mapping(cl, ds, "t", None, "Keys & District Council", "MyJobsScotland", 9007)
    with pytest.raises(RuleError, match="already in the mapping for a source that matches on names"):
        writes.add_mapping(cl, ds, "t", None, "Keys and District Council", "All tribepad feed", 9007)
    with pytest.raises(RuleError, match="leave the Client_ID blank"):
        writes.add_mapping(cl, ds, "t", "KDC", "Keys District", "MyJobsScotland", 9007)
    writes.add_mapping(cl, ds, "t", "90072", "Keys and District Council", "Ats client", 9007)  # ID row: fine
    writes.add_mapping(cl, ds, "t", "90072b", "Keys Council HR", "Ats client", 9007)
    with pytest.raises(RuleError, match="already in the mapping"):
        writes.add_mapping(cl, ds, "t", "90072", "Another Name", "Ats client", 9007)
    with pytest.raises(RuleError, match="capture method from the list"):
        writes.add_mapping(cl, ds, "t", "90071", "Keys Council", "Carrier pigeon", 9007)
    writes.add_mapping(cl, ds, "t", None, "Keys Council careers page", "Individual scrape", 9007)  # no key


def test_move_a_mapping_row_to_another_client(bqds):
    cl, ds = bqds
    writes.add_client(cl, ds, "t", 9101, "Old Centre", "jobsgopublic", None,
                      mapping=NewMapping("91001", "Old Centre", "Ats client"))
    writes.add_client(cl, ds, "t", 9102, "New Charity", "jobsgopublic", None)
    mid = rows(cl, ds, "client_mapping", "client_id = '91001'").iloc[0]["mapping_id"]
    writes.update_mapping(cl, ds, "t", mid, "91001", "Old Centre", "Ats client", 9102)
    assert rows(cl, ds, "client_mapping", f"mapping_id = '{mid}'").iloc[0]["jobiqo_org_id"] == 9102


def test_client_status_new_then_changed_and_merged_clients_take_no_new_rows(bqds):
    cl, ds = bqds
    writes.add_client(cl, ds, "t", 9111, "Old District Council", "jobsgopublic", None,
                      mapping=NewMapping("91101", "Old District Council", "Ats client"))
    writes.add_client(cl, ds, "t", 9112, "New Unitary Council", "jobsgopublic", None)
    row = rows(cl, ds, "client_list", "jobiqo_org_id = 9111").iloc[0]
    assert row["status"] == "new" and pd.notna(row["status_since"])        # every new client starts New

    writes.set_client_status(cl, ds, "t", 9111, "merged")      # allowed with an active row: Problems lists it
    assert rows(cl, ds, "client_list", "jobiqo_org_id = 9111").iloc[0]["status"] == "merged"
    assert len(rows(cl, ds, "change_log", "row_key = '9111' AND action = 'status'")) == 1
    with pytest.raises(RuleError, match="already has this status"):
        writes.set_client_status(cl, ds, "t", 9111, "merged")
    with pytest.raises(ValueError):
        writes.set_client_status(cl, ds, "t", 9111, "retired")

    with pytest.raises(RuleError, match="merged or dissolved"):                 # no new row to a merged client
        writes.add_mapping(cl, ds, "t", "91102", "Old District HR", "Ats client", 9111)
    mid = rows(cl, ds, "client_mapping", "client_id = '91101'").iloc[0]["mapping_id"]
    writes.update_mapping(cl, ds, "t", mid, "91101", "Old District Council (old ATS)", "Ats client", 9111)
    writes.update_mapping(cl, ds, "t", mid, "91101", "Old District Council (old ATS)", "Ats client", 9112)
    with pytest.raises(RuleError, match="merged or dissolved"):                 # and none moved back to it
        writes.update_mapping(cl, ds, "t", mid, "91101", "Old District Council (old ATS)", "Ats client", 9111)
    pending = writes.add_mapping(cl, ds, "t", "91103", "Old District Schools", "Ats client", None)
    with pytest.raises(RuleError, match="merged or dissolved"):
        writes.activate_mapping(cl, ds, "t", pending, 9111)


def test_set_statuses_changes_many_in_one_go_and_logs_only_changes(bqds):
    cl, ds = bqds
    for i in (9121, 9122, 9123):
        writes.add_client(cl, ds, "t", i, f"Status Load Body {i}", "jobsgopublic", None)
    writes.set_statuses(cl, ds, "load", {9121: "active", 9122: "dormant", 9123: "new"})
    got = rows(cl, ds, "client_list", "jobiqo_org_id IN (9121, 9122, 9123)").set_index("jobiqo_org_id")
    assert got["status"].to_dict() == {9121: "active", 9122: "dormant", 9123: "new"}
    assert len(rows(cl, ds, "change_log", "changed_by = 'load'")) == 2        # 9123 was already new
    with pytest.raises(RuleError, match="not in the client list"):
        writes.set_statuses(cl, ds, "load", {9121: "dormant", 1: "active"})
    assert rows(cl, ds, "client_list", "jobiqo_org_id = 9121").iloc[0]["status"] == "active"  # all or nothing
    with pytest.raises(ValueError):
        writes.set_statuses(cl, ds, "load", {9121: "retired"})


def test_rename_client_and_retire_mapping(bqds):
    cl, ds = bqds
    writes.add_client(cl, ds, "t", 9201, "Rename Me", "jobsgopublic", None,
                      mapping=NewMapping("92001", "Rename Me", "Ats client"))
    writes.update_client(cl, ds, "t", 9201, "Renamed Council", "jobsgopublic,lgjobs", "JGP ATS Organic Feed")
    row = rows(cl, ds, "client_list", "jobiqo_org_id = 9201").iloc[0]
    assert row["jobiqo_org_name"] == "Renamed Council" and row["output_feed"] == "JGP ATS Organic Feed"
    mid = rows(cl, ds, "client_mapping", "client_id = '92001'").iloc[0]["mapping_id"]
    writes.retire_mapping(cl, ds, "t", mid)
    writes.add_mapping(cl, ds, "t", "92001", "Reused Account", "Ats client", 9201)   # retired IDs are free
    log = rows(cl, ds, "change_log", f"row_key = '{mid}' AND action = 'retire'")
    assert len(log) == 1 and pd.notna(log.iloc[0]["before"])


def test_pending_row_cannot_be_given_a_client_by_editing(bqds):
    cl, ds = bqds
    mid = writes.add_mapping(cl, ds, "t", None, "Edit Pending", "MyJobsScotland", None)
    with pytest.raises(RuleError, match="Pending"):
        writes.update_mapping(cl, ds, "t", mid, None, "Edit Pending", "MyJobsScotland", 9201)


def test_lists_grow_without_duplicates(bqds):
    cl, ds = bqds
    writes.add_capture_method(cl, ds, "t", "Test  api", "id")
    with pytest.raises(RuleError, match="already on the list"):
        writes.add_capture_method(cl, ds, "t", " test API ", "id")
    writes.add_output_feed(cl, ds, "t", "JGP Test Feed")
    with pytest.raises(RuleError, match="already on the list"):
        writes.add_output_feed(cl, ds, "t", "jgp test feed")
    writes.add_client(cl, ds, "t", 9301, "Listed Council", "lgjobs", "JGP Test Feed",
                      mapping=NewMapping("93001", "Listed Council", "Test api"))


def test_mark_not_duplicate_is_stored_once_in_id_order_logged_and_undone(bqds):
    cl, ds = bqds
    writes.add_client(cl, ds, "t", 9502, "Pair Council East", "lgjobs", None)
    writes.add_client(cl, ds, "t", 9501, "Pair Council West", "lgjobs", None)
    writes.mark_not_duplicate(cl, ds, "tom@test", 9502, 9501)
    marked = rows(cl, ds, "not_duplicates", "jobiqo_org_id_a = 9501")
    assert marked[["jobiqo_org_id_b", "marked_by"]].values.tolist() == [[9502, "tom@test"]]
    log = rows(cl, ds, "change_log", "table_name = 'not_duplicates'")
    assert log[["row_key", "action"]].values.tolist() == [["9501-9502", "add"]]
    with pytest.raises(RuleError, match="already marked"):
        writes.mark_not_duplicate(cl, ds, "t", 9501, 9502)
    with pytest.raises(RuleError, match="no longer in the client list"):
        writes.mark_not_duplicate(cl, ds, "t", 9501, 9599)
    with pytest.raises(ValueError):
        writes.mark_not_duplicate(cl, ds, "t", 9501, 9501)
    writes.unmark_not_duplicate(cl, ds, "tom@test", 9502, 9501)
    assert rows(cl, ds, "not_duplicates", "jobiqo_org_id_a = 9501").empty
    log = rows(cl, ds, "change_log", "table_name = 'not_duplicates' AND action = 'remove'")
    assert log[["row_key", "changed_by"]].values.tolist() == [["9501-9502", "tom@test"]]
    with pytest.raises(RuleError, match="no longer marked"):
        writes.unmark_not_duplicate(cl, ds, "t", 9501, 9502)
    writes.mark_not_duplicate(cl, ds, "t", 9501, 9502)          # and it can be marked again


def test_simultaneous_saves_of_the_same_client_leave_one_row(bqds):
    cl, ds = bqds

    def save(n):
        try:
            writes.add_client(bq.client(), ds, f"user{n}", 9401, "Race Council", "jobsgopublic", None)
            return "saved"
        except RuleError as error:
            return str(error)

    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(save, range(3)))
    assert results.count("saved") == 1, results
    assert len(rows(cl, ds, "client_list", "jobiqo_org_id = 9401")) == 1


def test_set_hq_addresses_inserts_updates_and_logs_only_changes(bqds):
    cl, ds = bqds
    for i in (9131, 9132):
        writes.add_client(cl, ds, "t", i, f"HQ Body {i}", "jobsgopublic", None)   # new clients have no details row
    first = {9131: {"hq_street": "1 High Street", "hq_city": "Testtown", "hq_postcode": "TT1 1AA"},
             9132: {"hq_city": "Othertown", "hq_website": " "}}
    writes.set_hq_addresses(cl, ds, "hq", first)
    got = rows(cl, ds, "client_details", "jobiqo_org_id IN (9131, 9132)").set_index("jobiqo_org_id")
    assert got.loc[9131, "hq_postcode"] == "TT1 1AA" and pd.isna(got.loc[9131, "hq_county"])
    assert got.loc[9132, "hq_city"] == "Othertown" and pd.isna(got.loc[9132, "hq_website"])   # blank -> NULL
    assert len(rows(cl, ds, "change_log", "changed_by = 'hq' AND action = 'hq'")) == 2

    writes.set_hq_addresses(cl, ds, "hq2", {9131: first[9131], 9132: {"hq_city": "Newtown"}})
    assert rows(cl, ds, "client_details", "jobiqo_org_id = 9132").iloc[0]["hq_city"] == "Newtown"
    assert len(rows(cl, ds, "client_details", "jobiqo_org_id = 9132")) == 1                # updated, not added
    log = rows(cl, ds, "change_log", "changed_by = 'hq2'")
    assert list(log["row_key"]) == ["9132"] and pd.notna(log.iloc[0]["before"])           # 9131 unchanged

    with pytest.raises(RuleError, match="not in the client list"):
        writes.set_hq_addresses(cl, ds, "hq3", {9131: {"hq_city": "Elsewhere"}, 1: {"hq_city": "Nowhere"}})
    assert rows(cl, ds, "client_details", "jobiqo_org_id = 9131").iloc[0]["hq_city"] == "Testtown"  # all or nothing
    with pytest.raises(ValueError):
        writes.set_hq_addresses(cl, ds, "hq3", {9131: {"address": "x"}})


def test_set_paid_sets_listed_clients_makes_the_rest_organic_and_logs_only_changes(bqds):
    cl, ds = bqds
    for i in (9141, 9142, 9143):
        writes.add_client(cl, ds, "t", i, f"Paying Body {i}", "jobsgopublic", None)   # no details row yet
    first = {9141: {"tier": "paid", "paid_basis": "organisation", "paid_from": date(2026, 1, 1),
                    "paid_until": date(2099, 12, 31)},
             9142: {"tier": "organic", "paid_basis": "advert", "paid_from": date(2025, 1, 1),
                    "paid_until": date(2025, 6, 30)}}
    writes.set_paid(cl, ds, "p1", first)
    got = rows(cl, ds, "client_details", "jobiqo_org_id IN (9141, 9142, 9143)").set_index("jobiqo_org_id")
    assert got.loc[9141, "tier"] == "paid" and got.loc[9141, "paid_until"] == date(2099, 12, 31)
    assert got.loc[9142, "tier"] == "organic" and got.loc[9142, "paid_basis"] == "advert"
    assert got.loc[9143, "tier"] == "organic" and pd.isna(got.loc[9143, "paid_basis"])   # not listed: organic
    logged = set(rows(cl, ds, "change_log", "changed_by = 'p1' AND action = 'paid'")["row_key"])
    assert {"9141", "9142", "9143"} <= logged

    writes.set_paid(cl, ds, "p2", first)                                   # the same list again: no changes
    assert rows(cl, ds, "change_log", "changed_by = 'p2'").empty

    writes.set_paid(cl, ds, "p3", {9142: {"tier": "paid", "paid_basis": "organisation"}})
    got = rows(cl, ds, "client_details", "jobiqo_org_id IN (9141, 9142)").set_index("jobiqo_org_id")
    assert got.loc[9142, "tier"] == "paid" and pd.isna(got.loc[9142, "paid_from"])       # blank date -> NULL
    assert got.loc[9141, "tier"] == "organic" and got.loc[9141, "paid_until"] == date(2099, 12, 31)  # history kept
    assert set(rows(cl, ds, "change_log", "changed_by = 'p3'")["row_key"]) == {"9141", "9142"}
    assert len(rows(cl, ds, "client_details", "jobiqo_org_id = 9142")) == 1                # updated, not added

    with pytest.raises(RuleError, match="not in the client list"):
        writes.set_paid(cl, ds, "p4", {9141: {"tier": "paid"}, 1: {"tier": "paid"}})
    assert rows(cl, ds, "client_details", "jobiqo_org_id = 9141").iloc[0]["tier"] == "organic"   # all or nothing
    for bad in ({"tier": "gold"}, {"tier": "paid", "paid_basis": "per job"}, {"tier": "paid", "note": "x"},
                {"tier": "paid", "paid_from": date(2026, 2, 1), "paid_until": date(2026, 1, 1)}):
        with pytest.raises(ValueError):
            writes.set_paid(cl, ds, "p4", {9141: bad})
