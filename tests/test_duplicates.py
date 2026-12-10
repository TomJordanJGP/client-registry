import pandas as pd

from registry import duplicates
from registry.names import name_key


def clients(*rows):
    """(id, name) or (id, name, status) -> client_list rows."""
    return pd.DataFrame([{"jobiqo_org_id": r[0], "jobiqo_org_name": r[1], "name_key": name_key(r[1]),
                          "status": r[2] if len(r) > 2 else "active"} for r in rows],
                        columns=["jobiqo_org_id", "jobiqo_org_name", "name_key", "status"])


def details(*rows):
    return pd.DataFrame(rows, columns=["jobiqo_org_id", "hq_website", "hq_postcode"])


NO_DETAILS = details()
NONE_MARKED = pd.DataFrame(columns=["jobiqo_org_id_a", "jobiqo_org_id_b"])


def pairs(found):
    return {(a, b): why for a, b, why in found[["jobiqo_org_id_a", "jobiqo_org_id_b", "reason"]].values}


def test_typos_and_filler_words_are_flagged_with_the_smaller_id_first():
    found = duplicates.find(clients((9105, "Riverside Heritage Commmission"), (9104, "Riverside Heritage Commission"),
                                    (9101, "The Elmfield School"), (9102, "Elmfield School Ltd")),
                            NO_DETAILS, NONE_MARKED)
    assert pairs(found) == {(9104, 9105): "Names 98% alike",
                            (9101, 9102): "Same name apart from The, Ltd, Limited or plc"}
    assert found.loc[found["jobiqo_org_id_a"] == 9104, "name_b"].item() == "Riverside Heritage Commmission"


def test_different_organisations_with_similar_names_are_not_flagged():
    found = duplicates.find(clients((1, "Brackley Borough Council"), (2, "Brackleyham Borough Council"),
                                    (3, "North Wexmoor District Council"), (4, "South Wexmoor District Council"),
                                    (5, "Harrowby Council"), (6, "Harlowby Council")), NO_DETAILS, NONE_MARKED)
    assert found.empty


def test_exact_name_repeats_are_left_to_rule_2():
    found = duplicates.find(clients((1, "Same Name"), (2, "Same  Name.")), NO_DETAILS, NONE_MARKED)
    assert found.empty


def test_merged_clients_are_included_with_their_status():
    found = duplicates.find(clients((3, "Riverside Heritage Commission"),
                                    (4, "Riverside Heritage Commmission", "merged")), NO_DETAILS, NONE_MARKED)
    assert found[["jobiqo_org_id_a", "status_a", "jobiqo_org_id_b", "status_b"]].values.tolist() == \
        [[3, "active", 4, "merged"]]


def test_same_website_and_postcode_is_flagged_but_gov_uk_and_one_match_alone_are_not():
    found = duplicates.find(
        clients((9201, "RCAS"), (9202, "Regional Court Advice Service"),
                (9203, "Treasury Unit"), (9204, "Audit Unit"),
                (9205, "Hillside Infant School"), (9206, "Hillside Junior School"),
                (9207, "Westbury Council"), (9208, "Westbury Schools")),
        details((9201, "https://www.rcas.example.org/", "ZZ1 1AA"), (9202, "rcas.example.org/about", "zz11aa"),
                (9203, "https://www.gov.uk/treasury-unit", "ZZ2 2BB"), (9204, "gov.uk", "ZZ2 2BB"),
                (9205, "hillside.example.org", "ZZ3 3CC"), (9206, "hillside.example.org", "ZZ3 3CD"),
                (9207, "westbury.example.org", None), (9208, "westbury.example.org", None)),
        NONE_MARKED)
    assert pairs(found) == {(9201, 9202): "Same HQ website and postcode (rcas.example.org, ZZ1 1AA)"}


def test_both_reasons_are_given_and_marked_pairs_are_left_out():
    cl = clients((9104, "Riverside Heritage Commission"), (9105, "Riverside Heritage Commmission"),
                 (1, "Parkside Trust"), (2, "The Parkside Trust Ltd"))
    dt = details((9104, "riverside.example.org", "ZZ4 4DD"), (9105, "http://riverside.example.org", "ZZ44DD"))
    found = duplicates.find(cl, dt, NONE_MARKED)
    assert pairs(found)[(9104, 9105)] == ("Names 98% alike; "
                                          "Same HQ website and postcode (riverside.example.org, ZZ4 4DD)")
    marked = pd.DataFrame({"jobiqo_org_id_a": [9104], "jobiqo_org_id_b": [9105]})
    assert list(pairs(duplicates.find(cl, dt, marked))) == [(1, 2)]


def test_website_host():
    assert duplicates.website_host("HTTPS://www.Example.org.uk:443/jobs?x=1") == "example.org.uk"
    assert duplicates.website_host(None) == "" and duplicates.website_host("  ") == ""


def test_nothing_to_compare():
    assert duplicates.find(clients(), NO_DETAILS, NONE_MARKED).empty
    assert duplicates.find(clients((1, "Only One")), NO_DETAILS, NONE_MARKED).empty
