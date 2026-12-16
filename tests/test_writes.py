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
                      mapping=NewMapping("90001", "Test Borough Council", "ATS"))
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
                          mapping=NewMapping(None, "Rolled Back Trust", "ATS"))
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
        writes.add_mapping(cl, ds, "t", None, "Keys and District Council", "Tribepad feed", 9007)
    with pytest.raises(RuleError, match="leave the Client_ID blank"):
        writes.add_mapping(cl, ds, "t", "KDC", "Keys District", "MyJobsScotland", 9007)
    writes.add_mapping(cl, ds, "t", "90072", "Keys and District Council", "ATS", 9007)  # ID row: fine
    writes.add_mapping(cl, ds, "t", "90072b", "Keys Council HR", "ATS", 9007)
    with pytest.raises(RuleError, match="already in the mapping"):
        writes.add_mapping(cl, ds, "t", "90072", "Another Name", "ATS", 9007)
    with pytest.raises(RuleError, match="capture method from the list"):
        writes.add_mapping(cl, ds, "t", "90071", "Keys Council", "Carrier pigeon", 9007)
    writes.add_mapping(cl, ds, "t", None, "Keys Council careers page", "Individual scrape", 9007)  # no key


def test_move_a_mapping_row_to_another_client(bqds):
    cl, ds = bqds
    writes.add_client(cl, ds, "t", 9101, "Old Centre", "jobsgopublic", None,
                      mapping=NewMapping("91001", "Old Centre", "ATS"))
    writes.add_client(cl, ds, "t", 9102, "New Charity", "jobsgopublic", None)
    mid = rows(cl, ds, "client_mapping", "client_id = '91001'").iloc[0]["mapping_id"]
    writes.update_mapping(cl, ds, "t", mid, "91001", "Old Centre", "ATS", 9102)
    assert rows(cl, ds, "client_mapping", f"mapping_id = '{mid}'").iloc[0]["jobiqo_org_id"] == 9102


def test_client_status_new_then_changed_and_merged_clients_take_no_new_rows(bqds):
    cl, ds = bqds
    writes.add_client(cl, ds, "t", 9111, "Old District Council", "jobsgopublic", None,
                      mapping=NewMapping("91101", "Old District Council", "ATS"))
    writes.add_client(cl, ds, "t", 9112, "New Unitary Council", "jobsgopublic", None)
    row = rows(cl, ds, "client_list", "jobiqo_org_id = 9111").iloc[0]
    assert row["status"] == "new" and pd.notna(row["status_since"])        # every new client starts New

    with pytest.raises(RuleError, match="Choose the client or clients it became"):
        writes.set_client_status(cl, ds, "t", 9111, "merged")
    writes.set_client_status(cl, ds, "t", 9111, "merged", successors=[9112])   # allowed with an active row
    assert rows(cl, ds, "client_list", "jobiqo_org_id = 9111").iloc[0]["status"] == "merged"
    assert len(rows(cl, ds, "change_log", "row_key = '9111' AND action = 'status'")) == 1
    writes.set_client_status(cl, ds, "t", 9112, "active")
    with pytest.raises(RuleError, match="already has this status"):
        writes.set_client_status(cl, ds, "t", 9112, "active")
    with pytest.raises(ValueError):
        writes.set_client_status(cl, ds, "t", 9111, "retired")

    with pytest.raises(RuleError, match="merged or dissolved"):                 # no new row to a merged client
        writes.add_mapping(cl, ds, "t", "91102", "Old District HR", "ATS", 9111)
    mid = rows(cl, ds, "client_mapping", "client_id = '91101'").iloc[0]["mapping_id"]
    writes.update_mapping(cl, ds, "t", mid, "91101", "Old District Council (old ATS)", "ATS", 9111)
    writes.update_mapping(cl, ds, "t", mid, "91101", "Old District Council (old ATS)", "ATS", 9112)
    with pytest.raises(RuleError, match="merged or dissolved"):                 # and none moved back to it
        writes.update_mapping(cl, ds, "t", mid, "91101", "Old District Council (old ATS)", "ATS", 9111)
    pending = writes.add_mapping(cl, ds, "t", "91103", "Old District Schools", "ATS", None)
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
                      mapping=NewMapping("92001", "Rename Me", "ATS"))
    writes.update_client(cl, ds, "t", 9201, "Renamed Council", "jobsgopublic,lgjobs", "JGP ATS Organic Feed")
    row = rows(cl, ds, "client_list", "jobiqo_org_id = 9201").iloc[0]
    assert row["jobiqo_org_name"] == "Renamed Council" and row["output_feed"] == "JGP ATS Organic Feed"
    mid = rows(cl, ds, "client_mapping", "client_id = '92001'").iloc[0]["mapping_id"]
    writes.retire_mapping(cl, ds, "t", mid)
    writes.add_mapping(cl, ds, "t", "92001", "Reused Account", "ATS", 9201)   # retired IDs are free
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


def test_set_paid_sets_listed_clients_ends_unlisted_paid_ones_and_logs_only_changes(bqds):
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
    assert 9143 not in got.index                          # not listed, never paid: no tier set, no row made
    logged = set(rows(cl, ds, "change_log", "changed_by = 'p1' AND action = 'paid'")["row_key"])
    assert {"9141", "9142"} <= logged and "9143" not in logged

    writes.set_paid(cl, ds, "p2", first)                                   # the same list again: no changes
    assert rows(cl, ds, "change_log", "changed_by = 'p2'").empty

    writes.set_paid(cl, ds, "p3", {9142: {"tier": "paid", "paid_basis": "organisation"}})
    got = rows(cl, ds, "client_details", "jobiqo_org_id IN (9141, 9142)").set_index("jobiqo_org_id")
    assert got.loc[9142, "tier"] == "paid" and pd.isna(got.loc[9142, "paid_from"])       # blank date -> NULL
    assert got.loc[9141, "tier"] == "organic" and got.loc[9141, "paid_until"] == date(2099, 12, 31)  # history kept
    assert set(rows(cl, ds, "change_log", "changed_by = 'p3'")["row_key"]) == {"9141", "9142"}   # paid -> organic
    writes.set_details(cl, ds, "t", {9141: {"tier": None}})                   # tier cleared: not set
    writes.set_paid(cl, ds, "p5", {9142: {"tier": "paid", "paid_basis": "organisation"}})
    assert rows(cl, ds, "change_log", "changed_by = 'p5'").empty               # a blank tier stays blank
    assert len(rows(cl, ds, "client_details", "jobiqo_org_id = 9142")) == 1                # updated, not added

    with pytest.raises(RuleError, match="not in the client list"):
        writes.set_paid(cl, ds, "p4", {9141: {"tier": "paid"}, 1: {"tier": "paid"}})
    assert pd.isna(rows(cl, ds, "client_details", "jobiqo_org_id = 9141").iloc[0]["tier"])   # all or nothing
    for bad in ({"tier": "gold"}, {"tier": "paid", "paid_basis": "per job"}, {"tier": "paid", "note": "x"},
                {"tier": "paid", "paid_from": date(2026, 2, 1), "paid_until": date(2026, 1, 1)}):
        with pytest.raises(ValueError):
            writes.set_paid(cl, ds, "p4", {9141: bad})


def test_update_client_saves_every_detail_field_and_logs_only_real_changes(bqds):
    cl, ds = bqds
    writes.add_client(cl, ds, "t", 9601, "Detail Council", "jobsgopublic", None)       # no details row yet
    writes.add_list_value(cl, ds, "t", "client_type", "District council")
    writes.add_list_value(cl, ds, "t", "ats_platform", "Jobtrain")
    every = {"government_code": "E07000001", "client_type": "District council",
             "council_tier": "Lower tier (two-tier)", "ats_platform": "Jobtrain",
             "careers_url": "https://jobs.example.test", "tier": "paid", "paid_basis": "organisation",
             "paid_from": date(2026, 1, 1), "paid_until": date(2026, 12, 31), "hq_street": "1 Town Hall Square",
             "hq_city": "Testby", "hq_county": "Testshire", "hq_postcode": "TB1 1AA", "hq_region": "South East",
             "hq_country": "England", "hq_website": "https://example.test"}
    assert set(every) == set(config.DETAIL_FIELDS)
    writes.update_client(cl, ds, "u1", 9601, "Detail Council", "jobsgopublic", None, details=every)
    got = rows(cl, ds, "client_details", "jobiqo_org_id = 9601").iloc[0]
    assert {f: got[f] for f in config.DETAIL_FIELDS} == every
    log = rows(cl, ds, "change_log", "changed_by = 'u1'")
    assert list(log["table_name"]) == ["client_details"]            # the client_list row didn't change: no entry

    writes.update_client(cl, ds, "u2", 9601, "Detail District Council", "jobsgopublic", None,
                         details={**every, "hq_city": "Newby", "ats_platform": None,
                                  "government_code": "URN: 146368; CHC: 1128267"})
    got = rows(cl, ds, "client_details", "jobiqo_org_id = 9601")
    assert len(got) == 1 and got.iloc[0]["hq_city"] == "Newby" and pd.isna(got.iloc[0]["ats_platform"])
    assert got.iloc[0]["government_code"] == "URN: 146368; CHC: 1128267"       # a register ID passes the check
    assert sorted(rows(cl, ds, "change_log", "changed_by = 'u2'")["table_name"]) == ["client_details", "client_list"]
    writes.update_client(cl, ds, "u3", 9601, "Detail District Council", "jobsgopublic", None,
                         details={**every, "hq_city": "Newby", "ats_platform": None,
                                  "government_code": "URN: 146368; CHC: 1128267"})
    assert rows(cl, ds, "change_log", "changed_by = 'u3'").empty      # nothing changed: nothing logged


@pytest.mark.parametrize("bad, message", [
    ({"client_type": "Not a type"}, "client type from the list"),
    ({"ats_platform": "Not an ATS"}, "ATS platform from the list"),
    ({"council_tier": "Abolished"}, "council tier from the list"),
    ({"hq_region": "Narnia"}, "HQ region from the list"),
    ({"hq_country": "UK"}, "HQ country from the list"),
    ({"tier": "gold"}, "paid or organic"),
    ({"paid_basis": "per job"}, "paid basis from the list"),
    ({"government_code": "E0700001"}, "government code"),
    ({"government_code": "CHARITY: 123"}, "government code"),
    ({"careers_url": "www.example.test"}, "web address"),
    ({"paid_from": date(2026, 2, 1), "paid_until": date(2026, 1, 1)}, "Paid from is after paid until"),
])
def test_detail_values_are_checked_and_a_refused_save_writes_nothing(bqds, bad, message):
    cl, ds = bqds
    if rows(cl, ds, "client_list", "jobiqo_org_id = 9602").empty:      # one client for every case
        writes.add_client(cl, ds, "t", 9602, "Checked Council", "jobsgopublic", None)
    before = bq.count(cl, ds, "change_log")
    with pytest.raises(RuleError, match=message):
        writes.update_client(cl, ds, "t", 9602, "Checked Council Renamed", "jobsgopublic", None, details=bad)
    assert rows(cl, ds, "client_list", "jobiqo_org_id = 9602").iloc[0]["jobiqo_org_name"] == "Checked Council"
    assert bq.count(cl, ds, "change_log") == before


def test_an_old_value_off_the_list_is_kept_while_other_fields_change(bqds):
    cl, ds = bqds
    writes.add_client(cl, ds, "t", 9603, "Legacy Council", "jobsgopublic", None)
    writes.set_hq_addresses(cl, ds, "t", {9603: {"hq_country": "UK"}})     # an old value, as loaded before the lists
    writes.update_client(cl, ds, "t", 9603, "Legacy Council", "jobsgopublic", None,
                         details={"hq_country": "UK", "hq_city": "Oldtown"})
    assert rows(cl, ds, "client_details", "jobiqo_org_id = 9603").iloc[0]["hq_city"] == "Oldtown"


def test_set_details_changes_many_clients_and_checks_the_fields(bqds):
    cl, ds = bqds
    for i in (9611, 9612):
        writes.add_client(cl, ds, "t", i, f"Tidy Body {i}", "jobsgopublic", None)
    writes.set_details(cl, ds, "tidy", {9611: {"hq_country": "Scotland"}, 9612: {"hq_country": "Wales"}},
                       action="tidy")
    got = rows(cl, ds, "client_details", "jobiqo_org_id IN (9611, 9612)").set_index("jobiqo_org_id")
    assert got["hq_country"].to_dict() == {9611: "Scotland", 9612: "Wales"}
    assert set(rows(cl, ds, "change_log", "changed_by = 'tidy' AND action = 'tidy'")["row_key"]) == {"9611", "9612"}
    with pytest.raises(ValueError):
        writes.set_details(cl, ds, "tidy", {9611: {"hq_country": "Scotland"}, 9612: {"hq_city": "Cardiff"}})
    with pytest.raises(ValueError):
        writes.set_details(cl, ds, "tidy", {9611: {"nation": "Scotland"}})


def test_merged_client_records_its_successors_and_its_rows_move(bqds):
    cl, ds = bqds
    writes.add_client(cl, ds, "t", 9621, "Old County Council", "jobsgopublic", None,
                      mapping=NewMapping("96201", "Old County Council", "ATS"))
    writes.add_mapping(cl, ds, "t", "96202", "Old County Schools", "ATS", 9621)
    for i, name in ((9622, "North Unitary"), (9623, "West Unitary")):
        writes.add_client(cl, ds, "t", i, name, "jobsgopublic", None)

    with pytest.raises(RuleError, match="its own successor"):
        writes.set_client_status(cl, ds, "t", 9621, "merged", successors=[9621])
    with pytest.raises(RuleError, match="must be in the client list"):
        writes.set_client_status(cl, ds, "t", 9621, "merged", successors=[1])
    writes.set_client_status(cl, ds, "t", 9621, "merged", successors=[9623, 9622],   # a split: two successors
                             effective_date=date(2021, 4, 1), note="Split into two unitaries")
    succ = rows(cl, ds, "client_successors", "jobiqo_org_id = 9621")
    assert sorted(succ["successor_id"]) == [9622, 9623] and set(succ["change_type"]) == {"merged"}
    assert len(rows(cl, ds, "change_log", "row_key = '9621' AND action = 'successors'")) == 1

    writes.set_client_status(cl, ds, "t", 9621, "merged", successors=[9622])     # change what it became
    assert list(rows(cl, ds, "client_successors", "jobiqo_org_id = 9621")["successor_id"]) == [9622]
    writes.set_client_status(cl, ds, "t", 9621, "merged", successors=[9622])     # same again: nothing logged
    assert len(rows(cl, ds, "change_log", "row_key = '9621' AND action = 'successors'")) == 2
    assert len(rows(cl, ds, "change_log", "row_key = '9621' AND action = 'status'")) == 1

    with pytest.raises(RuleError, match="merged or dissolved"):
        writes.move_active_mappings(cl, ds, "t", 9622, 9621)                      # not onto a merged client
    writes.move_active_mappings(cl, ds, "t", 9621, 9622)
    moved = rows(cl, ds, "client_mapping", "client_id IN ('96201', '96202')")
    assert set(moved["jobiqo_org_id"]) == {9622}
    assert len(rows(cl, ds, "change_log", "action = 'move' AND changed_by = 't'")) == 2
    with pytest.raises(RuleError, match="no active mapping rows"):
        writes.move_active_mappings(cl, ds, "t", 9621, 9622)

    writes.set_client_status(cl, ds, "t", 9621, "dormant")                        # no longer merged: links go
    assert rows(cl, ds, "client_successors", "jobiqo_org_id = 9621").empty


def test_retire_all_rows_of_a_dissolved_client(bqds):
    cl, ds = bqds
    writes.add_client(cl, ds, "t", 9631, "Closed Trust", "jobsgopublic", None,
                      mapping=NewMapping("96301", "Closed Trust", "ATS"))
    writes.set_client_status(cl, ds, "t", 9631, "dissolved")
    writes.retire_active_mappings(cl, ds, "t", 9631)
    assert set(rows(cl, ds, "client_mapping", "client_id = '96301'")["status"]) == {"retired"}


def test_change_jobiqo_id_moves_everything_and_refuses_an_id_in_use(bqds):
    cl, ds = bqds
    writes.add_client(cl, ds, "t", 9641, "Wrong ID Council", "jobsgopublic", None,
                      mapping=NewMapping("96401", "Wrong ID Council", "ATS"))
    writes.add_client(cl, ds, "t", 9642, "Neighbour Council", "jobsgopublic", None)
    writes.add_client(cl, ds, "t", 9643, "Gone Council", "jobsgopublic", None)
    writes.set_hq_addresses(cl, ds, "t", {9641: {"hq_city": "Rightby"}})
    writes.mark_not_duplicate(cl, ds, "t", 9641, 9642)
    writes.set_client_status(cl, ds, "t", 9643, "merged", successors=[9641])

    with pytest.raises(RuleError, match="already in the client list"):
        writes.change_jobiqo_id(cl, ds, "t", 9641, 9642)
    writes.change_jobiqo_id(cl, ds, "t", 9641, 9649)
    assert rows(cl, ds, "client_list", "jobiqo_org_id = 9641").empty
    assert rows(cl, ds, "client_list", "jobiqo_org_id = 9649").iloc[0]["jobiqo_org_name"] == "Wrong ID Council"
    assert rows(cl, ds, "client_details", "jobiqo_org_id = 9649").iloc[0]["hq_city"] == "Rightby"
    assert rows(cl, ds, "client_mapping", "client_id = '96401'").iloc[0]["jobiqo_org_id"] == 9649
    pair = rows(cl, ds, "not_duplicates", "jobiqo_org_id_b = 9649 OR jobiqo_org_id_a = 9649").iloc[0]
    assert (pair["jobiqo_org_id_a"], pair["jobiqo_org_id_b"]) == (9642, 9649)      # still smaller first
    assert rows(cl, ds, "client_successors", "jobiqo_org_id = 9643").iloc[0]["successor_id"] == 9649
    assert len(rows(cl, ds, "change_log", "action = 'change id' AND row_key IN ('9641', '9649')")) == 2


def test_list_values_can_be_added_once(bqds):
    cl, ds = bqds
    writes.add_list_value(cl, ds, "t", "ats_platform", "Test  ATS")
    with pytest.raises(RuleError, match="already on the list"):
        writes.add_list_value(cl, ds, "t", "ats_platform", "test ats")
    writes.add_list_value(cl, ds, "t", "client_type", "Test ATS")                  # another list: fine
    with pytest.raises(ValueError):
        writes.add_list_value(cl, ds, "t", "nation", "Wales")


def test_rename_capture_method_moves_every_row_and_logs_it(bqds):
    cl, ds = bqds
    writes.add_capture_method(cl, ds, "t", "Old Way", "optional")
    writes.add_client(cl, ds, "t", 9701, "Renamed Route Council", "jobsgopublic", None)
    with_id = writes.add_mapping(cl, ds, "t", "R9701", "Renamed Route Council", "Old Way", 9701)
    without = writes.add_mapping(cl, ds, "t", None, "Renamed Route Scrape", "Old Way", 9701)
    with pytest.raises(RuleError, match="have no Client_ID"):
        writes.rename_capture_method(cl, ds, "t", "Old Way", "New Way", key_type="id")
    with pytest.raises(RuleError, match="already on the list"):
        writes.rename_capture_method(cl, ds, "t", "Old Way", "ats")
    with pytest.raises(RuleError, match="not on the list"):
        writes.rename_capture_method(cl, ds, "t", "No Such Way", "New Way")
    assert rows(cl, ds, "change_log", "changed_by = 'r' OR action LIKE 'rename%'").empty   # refused: nothing written

    writes.rename_capture_method(cl, ds, "r", "Old Way", " New  Way ")
    methods = rows(cl, ds, "capture_methods", "capture_method IN ('Old Way', 'New Way')")
    assert methods[["capture_method", "key_type"]].values.tolist() == [["New Way", "optional"]]
    moved = rows(cl, ds, "client_mapping", f"mapping_id IN ('{with_id}', '{without}')")
    assert set(moved["capture_method"]) == {"New Way"} and set(moved["updated_by"]) == {"r"}
    log = rows(cl, ds, "change_log", "changed_by = 'r'")
    assert sorted(log["action"]) == ["rename", "rename method", "rename method"]

    writes.retire_mapping(cl, ds, "r2", without)
    writes.rename_capture_method(cl, ds, "r3", "New Way", "Newer Way", key_type="id")   # only live rows need an ID
    assert rows(cl, ds, "capture_methods", "capture_method = 'Newer Way'").iloc[0]["key_type"] == "id"
    writes.rename_capture_method(cl, ds, "r4", "Newer Way", "Newer Way", key_type="optional")   # key type only
    assert rows(cl, ds, "change_log", "changed_by = 'r4'")["action"].tolist() == ["rename"]


def test_remove_capture_method_only_when_no_row_ever_used_it(bqds):
    cl, ds = bqds
    writes.add_capture_method(cl, ds, "t", "Unused Way", "optional")
    writes.add_capture_method(cl, ds, "t", "Used Way", "optional")
    writes.add_client(cl, ds, "t", 9702, "Removal Council", "jobsgopublic", None)
    used = writes.add_mapping(cl, ds, "t", None, "Removal Council", "Used Way", 9702)
    writes.retire_mapping(cl, ds, "t", used)
    with pytest.raises(RuleError, match="Mapping rows use"):          # a retired row still counts
        writes.remove_capture_method(cl, ds, "t", "Used Way")
    with pytest.raises(RuleError, match="not on the list"):
        writes.remove_capture_method(cl, ds, "t", "No Such Way")
    writes.remove_capture_method(cl, ds, "x", "Unused Way")
    assert rows(cl, ds, "capture_methods", "capture_method = 'Unused Way'").empty
    assert rows(cl, ds, "change_log", "changed_by = 'x'")["action"].tolist() == ["remove"]


def test_rerunning_setup_leaves_lists_that_have_values_alone(bqds):
    import create_dataset
    cl, ds = bqds
    writes.rename_capture_method(cl, ds, "t", "ATS", "Old Name For ATS")
    before = sorted(rows(cl, ds, "capture_methods")["capture_method"])
    create_dataset.build(cl, ds)
    assert sorted(rows(cl, ds, "capture_methods")["capture_method"]) == before     # "ATS" is not added back
    assert "ATS" not in before
