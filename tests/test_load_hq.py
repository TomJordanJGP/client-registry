import pandas as pd

from load_hq import plan
from registry import config
from registry.names import name_key

COLUMNS = ["Organisation ID", "Organisation Name", "Street", "City", "County", "Postal Code", "Region",
           "Country", "Website"]


def sheet(rows):
    return pd.DataFrame(rows, columns=COLUMNS)


def clients(rows):
    """rows: (id, name, postcode or None)."""
    out = []
    for jid, name, postcode in rows:
        row = {"jobiqo_org_id": jid, "jobiqo_org_name": name, "name_key": name_key(name)}
        row.update({f: None for f in config.HQ_FIELDS})
        row["hq_postcode"] = postcode
        out.append(row)
    return pd.DataFrame(out)


def row(jid, name, postcode, region="South East"):
    return [jid, name, "1 Street", "Town", "County", postcode, region, "UK", None]


def test_id_matches_fill_empty_clients_and_keep_existing_addresses():
    reg = clients([(1, "Alpha Council", None), (2, "Beta Council", "BB1 1BB"), (3, "Gamma Council", "CC1 1CC"),
                   (4, "St Mary's Primary School, Havering", None)])
    p = plan(sheet([row(1, "Alpha Council", "AA1 1AA", "London"), row(2, "Beta Council", "BB9 9BB"),
                    row(4, "St Mary's Primary School", "DD1 1DD"), [None] * 9]), reg)
    assert set(p.addresses) == {1, 4}
    assert p.addresses[1]["hq_postcode"] == "AA1 1AA" and p.addresses[1]["hq_region"] == "Greater London"
    assert p.addresses[1]["hq_website"] is None
    assert p.differs_kept == ["2 Beta Council -> Beta Council"]          # reported, not overwritten
    assert p.by_id_name_differs == ["4 St Mary's Primary School -> St Mary's Primary School, Havering"]


def test_unknown_ids_move_only_to_one_same_named_client_without_an_address():
    reg = clients([(10, "Epping Forest District Council", None), (11, "Hyndburn Borough Council", "HB1 1AA"),
                   (12, "Park Primary School", None), (13, "Park Primary School", None),
                   (14, "Regulator of Social Housing", None)])
    p = plan(sheet([row(90, "Epping-Forest-District-Council", "EF1 1AA"),
                    row(91, "Hyndburn Borough Council", "HB2 2AA"),
                    row(92, "Park Primary School", "PP1 1AA"),
                    row(93, "Regulator of Social Housing", "RS1 1AA"),
                    row(14, "Regulator for Social Housing", "RS2 2AA"),
                    row(94, "Apple Inc.", "AP1 1AA")]), reg)
    assert p.addresses[10]["hq_postcode"] == "EF1 1AA"
    assert p.addresses[14]["hq_postcode"] == "RS2 2AA"                  # its own ID row wins over a name match
    assert set(p.addresses) == {10, 14}
    assert p.by_name == ["90 Epping-Forest-District-Council -> 10 Epping Forest District Council"]
    assert len(p.not_placed) == 4                                       # 91 has address, 92 two names, 93, 94
