import pandas as pd
import pytest

from registry import config
from registry.checks import check_mapping, check_new_client, parse_jobiqo_id, similar_names
from registry.names import name_key

METHODS = config.STARTING_CAPTURE_METHODS


def clients():
    names = ["Northvale Council", "Harbour Investigations and Review Commissioner", "Calder Housing Association"]
    return pd.DataFrame({"jobiqo_org_id": [9001, 9002, 9003], "jobiqo_org_name": names,
                         "name_key": [name_key(n) for n in names], "status": ["active"] * 3})


def mapping():
    rows = [("m1", "81205", "Westmoor Children's Charity", "Ats client", 9001, "active"),
            ("m2", None, "Highmoor Council", "MyJobsScotland", 9002, "active"),
            ("m3", None, "Cairn Housing Association", "MyJobsScotland", None, "pending"),
            ("m4", "80999", "Old account", "Ats client", 9003, "retired"),
            ("m5", "5629F8", "Example Agency", "Civil service scrape", 9003, "active")]
    df = pd.DataFrame(rows, columns=["mapping_id", "client_id", "client_org_name", "capture_method",
                                     "jobiqo_org_id", "status"])
    df["client_key"] = df["client_id"].map(name_key).replace("", None)
    df["name_key"] = df["client_org_name"].map(name_key)
    return df


def levels(findings):
    return [f.level for f in findings]


def check(client_id, name, method, **kw):
    return levels(check_mapping(client_id, name, method, mapping(), METHODS, **kw))


def test_parse_jobiqo_id_accepts_number_or_link():
    assert parse_jobiqo_id(" 4193 ") == 4193
    assert parse_jobiqo_id("https://backend.example.com/group/4193/edit") == 4193
    assert parse_jobiqo_id("not an id") is None


def test_new_client_blocks_existing_id_and_name():
    assert "block" in levels(check_new_client(9001, "Somewhere Else", clients(), mapping()))
    assert "block" in levels(check_new_client(1, "Harbour Investigations & Review Commissioner",
                                              clients(), mapping()))


def test_new_client_needs_id_and_name():
    assert levels(check_new_client(None, "X", clients(), mapping())) == ["block"]
    assert levels(check_new_client(1, " ", clients(), mapping())) == ["block"]


def test_new_client_asks_to_confirm_a_very_close_name():
    assert "confirm" in levels(check_new_client(1, "Calder Housing Associations", clients(), mapping()))


def test_new_client_with_a_fresh_name_is_clean():
    assert check_new_client(1, "Brand New Trust", clients(), mapping()) == []


def test_part_of_a_name_finds_the_whole_name_but_needs_no_confirm():
    found = similar_names("Northvale", clients(), mapping())
    assert found.iloc[0]["name"] == "Northvale Council" and found.iloc[0]["score"] == 100
    assert check_new_client(1, "Northvale", clients(), mapping()) == []      # shown, but not 'very close'


def test_whole_names_rank_above_names_that_only_contain_the_words():
    cl = clients()
    cl = pd.concat([cl, pd.DataFrame({"jobiqo_org_id": [9004], "jobiqo_org_name": ["Northvale Council Schools"],
                                      "name_key": ["northvale council schools"], "status": ["active"]})])
    found = similar_names("Northvale Council", cl, mapping())
    assert found["name"].tolist()[:2] == ["Northvale Council", "Northvale Council Schools"]


def test_every_name_with_all_the_words_is_shown_even_past_ten():
    names = [f"St Anne's Primary School, Town {i}" for i in range(12)] + ["St Agnes Primary School"]
    cl = pd.DataFrame({"jobiqo_org_id": range(1, 14), "jobiqo_org_name": names,
                       "name_key": [name_key(n) for n in names], "status": ["active"] * 13})
    found = similar_names("St Anne's Primary School", cl, mapping(), clients_only=True)
    assert (found["score"] == 100).sum() == 12 and len(found) == 12      # all twelve; no filler needed
    few = similar_names("Highmoor Council", clients(), mapping())
    assert len(few) <= 10


def test_clients_only_leaves_mapping_names_out():
    found = similar_names("Highmoor Council", clients(), mapping(), clients_only=True)
    assert set(found["where"]) <= {"Client list"}


def test_similar_names_include_pending_rows():
    found = similar_names("Cairn Housing Association", clients(), mapping())
    assert "Pending mapping" in set(found["where"])
    assert found.iloc[0]["score"] == 100


def test_id_rules():
    assert check("81205", "X", "Ats client") == ["block"]                # Client_ID taken
    assert check("80999", "X", "Ats client") == []                       # retired ID is free again
    assert check("5629f8", "X", "Ats client") == ["block"]               # codes compared tidied
    assert check(None, "X", "Feed into ats") == ["block"]                # ID methods need a Client_ID
    assert check("1", "X", "Carrier pigeon") == ["block"]                # not on the list
    assert check("1", "X", None) == ["block"]


def test_name_rules():
    assert check(None, "Highmoor Council", "All tribepad feed") == ["block"]       # name used
    assert check(None, "Highmoor  Council.", "MyJobsScotland") == ["block"]        # compared tidied
    assert check(None, "Highmoor Council", "MyJobsScotland", exclude_mapping_id="m2") == []
    assert check(None, "Cairn Housing Association", "Tribepad api") == ["block"]   # pending row counts
    assert check("Lowmoor Council", "Lowmoor Council", "MyJobsScotland") == ["block"]   # Client_ID stays blank
    assert check(None, "Lowmoor Council", "MyJobsScotland") == []
    assert check("81299", "Highmoor Council", "Ats client") == []     # an ID row may share a name


def test_scrapes_need_no_key_and_names_may_repeat_by_id():
    assert check(None, "Highmoor Council", "Individual scrape") == []
    assert check("", "Anything", "N8N") == []
    assert check("87777", "Highmoor Council", "Ats client") == []


def test_check_details_only_checks_values_that_change():
    from datetime import date

    from registry.checks import check_details
    lists = {"ats_platform": ["Jobtrain"], "client_type": ["District council"]}
    ok = {"ats_platform": "Jobtrain", "client_type": "District council", "council_tier": "Single tier",
          "hq_country": "England", "government_code": "E07000001; E07000002", "careers_url": "https://x.test/jobs",
          "paid_from": date(2026, 1, 1), "paid_until": date(2026, 2, 1)}
    assert check_details({}, ok, lists) == []
    assert check_details({"hq_country": "UK"}, {"hq_country": "UK"}, lists) == []      # an old value is kept
    for bad in ({"hq_country": "UK"}, {"ats_platform": "Talos"}, {"council_tier": "Abolished"},
                {"government_code": "E070001"}, {"careers_url": "www.x.test"},
                {"paid_from": date(2026, 3, 1), "paid_until": date(2026, 2, 1)}):
        assert [f.level for f in check_details({}, bad, lists)] == ["block"], bad


@pytest.mark.parametrize("code, ok", [
    ("E07000123", True), ("E07000001; E07000002", True), ("URN: 146368", True), ("GIAS UID: 4106", True),
    ("CHC: 1128267; OSCR: SC040457", True), ("ODS: RJ1", True), ("URN: 141276; URN: 141224", True),
    ("E070001", False), ("URN 146368", False), ("urn: 146368", False), ("XYZ: 123", False), ("URN: ", False),
    ("URN: 1463 68", False), ("E07000001;E07000002", False), ("URN: 146368;", False),
])
def test_government_code_takes_ons_codes_and_register_ids(code, ok):
    import re
    assert bool(re.fullmatch(config.GOV_CODE_PATTERN, code)) is ok
