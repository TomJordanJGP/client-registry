from concurrent.futures import ThreadPoolExecutor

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
    with pytest.raises(RuleError, match="Move or retire"):
        writes.set_client_status(cl, ds, "t", 9102, "retired")        # still has an active row
    writes.set_client_status(cl, ds, "t", 9101, "retired")            # nothing points here any more
    assert rows(cl, ds, "client_list", "jobiqo_org_id = 9101").iloc[0]["status"] == "retired"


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
