import pandas as pd

from load_gov_ids import normalise, plan, report

COLUMNS = ["Jobiqo ID", "Client name (Jobiqo)", "Government ID", "Confidence"]


def clients(rows):
    """rows: (id, name, government code or None)."""
    return pd.DataFrame(rows, columns=["jobiqo_org_id", "jobiqo_org_name", "government_code"])


def test_normalise_spaces_ids_the_way_the_registry_stores_them():
    assert normalise(" URN:141276 ;URN :  141224 ") == "URN: 141276; URN: 141224"
    assert normalise("E06000002") == "E06000002"


def test_codes_fill_only_clients_without_one_and_bad_ids_are_refused():
    reg = clients([(1, "Park School", None), (2, "Hope Charity", "CHC: 111"), (3, "Same Charity", "CHC: 222"),
                   (4, "Odd Body", None), (5, "Twin School", None), (6, "Durham", None)])
    sheet = pd.DataFrame([
        ["1", "Park School", "URN: 146368", "High"],
        ["2", "Hope Charity", "CHC: 999", "High"],              # different code already there: kept
        ["3", "Same Charity", "CHC: 222", "High"],              # same code: nothing to do
        ["4", "Odd Body", "CHARITY: 123", "Medium"],            # not a known register: refused
        ["5", "Twin School", "URN: 141276;URN: 141224", "Medium"],
        ["6", "Durham", "E06000047", "High"],                   # an ONS code is fine too
        ["7", "Not A Client", "URN: 100000", "High"],
        ["8", "No Id Yet", None, "Low"],
    ], columns=COLUMNS)
    p = plan(sheet, reg)
    assert p.codes == {1: "URN: 146368", 5: "URN: 141276; URN: 141224", 6: "E06000047"}
    assert p.already_there == 1 and p.no_id == 1
    assert p.differs_kept == ["2 Hope Charity: CHC: 999 (registry has CHC: 111)"]
    assert p.refused == ["4 Odd Body: CHARITY: 123"]
    assert p.not_in_registry == ["7 Not A Client: URN: 100000"]
    text = report("dev", p)
    assert "Codes to add: 3" in text and "'URN': 2" in text and "| 5 | Twin School |" in text
