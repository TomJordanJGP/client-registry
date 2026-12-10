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
    mid = writes.add_mapping(cl, ds, "t", "Waiting Employer", "Waiting Employer", "MyJobsScotland", None)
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
    writes.add_mapping(cl, ds, "t", "Keys & District Council", "Keys & District Council", "MyJobsScotland", 9007)
    with pytest.raises(RuleError, match="already in the mapping"):          # '&' and 'and' are one key
        writes.add_mapping(cl, ds, "t", "Keys and District Council", "Keys and District Council",
                           "All tribepad feed", 9007)
    with pytest.raises(RuleError, match="is the name the source uses"):
        writes.add_mapping(cl, ds, "t", "KDC", "Keys District", "MyJobsScotland", 9007)
    with pytest.raises(RuleError, match="capture method from the list"):
        writes.add_mapping(cl, ds, "t", "90071", "Keys Council", "Carrier pigeon", 9007)
    writes.add_mapping(cl, ds, "t", None, "Keys Council careers page", "Individual scrape", 9007)  # no key
