import pandas as pd

from registry.firstload import SHEETS, build

N = None


def book():
    return {
        "Master_Client_List": pd.DataFrame({
            "Jobiqo_Org_ID": ["17", "5805", "4172", "4171", N, "86", N, N],
            "Jobiqo_Org_Name": ["Northvale Borough Council", "Harbour Investigations and Review Commissioner",
                                "Example PCC", "Eastport Council",
                                "Harbour Investigations & Review Commissioner", "Westmoor Schools",
                                "Glen Housing Association", "Northvale Borough Council."],
            "Job_Boards": ["jobsgopublic,lgjobs", "jobsgopublic", "jobsgopublic", "lgjobs", N, N, N, N],
            "Government_Code": ["E07000999", "Not found", N, N, N, N, N, N],
            "Client_type": ["District council", " ", N, N, " ", N, N, N],
            "Nation": ["England", N, N, N, N, N, N, N],
            "Council_Tier": [N] * 8, "ATS_Platform": ["Example ATS", N, N, N, N, N, N, N],
            "Jobs_Capture_Method": ["Team Scrape", "Civil Service", N, "Tribepad - Indeed Feed", "MyJobScotland",
                                    "Team N8N", N, N],
            "Main_Output_Feed": ["Scraping", "Not found", "Manual", "Organic-1 backfill", N, "Carrier pigeon",
                                 N, N],
            "ATS_Organic": ["Organic", N, N, N, N, N, N, N],
            "Careers/Jobs_URL": ["https://example.org/jobs", N, N, N, N, N, N, N],
        }),
        "Master_Client_Mapping": pd.DataFrame({
            "Client_ID": ["5", "302122", N, N, "abc", "77", N, N, N, N],
            "Client_Org_Name": ["Northvale Borough Council", "Some CS Body", "Example PCC", "Eastport Council",
                                "Odd", "Example PCC Recruitment", "Westmoor Scrape", "Example CS Office",
                                "St Mary's School", "St Mary’s School"],
            "Jobiqo_Org_ID": ["17", "5805", "4172", "4171", "17", "4172", "86", "5805", "4172", "4171"],
        }),
        "MyJobScotland": pd.DataFrame({"jobiqo_id": ["5805", N],
                                       "organisation_name": ["Harbour Investigations and Review Commissioner",
                                                             "Harbour Investigations & Review Commissioner"]}),
        "GovJobsMapping": pd.DataFrame({"external_id": ["302122"], "jobiqo_id": ["5805"]}),
    }


def mapping_row(load, name):
    rows = load.mapping[load.mapping["client_org_name"] == name]
    assert len(rows) == 1, (name, rows)
    return rows.iloc[0]


def key(row):
    return (row["capture_method"] if pd.notna(row["capture_method"]) else None,
            row["client_id"] if pd.notna(row["client_id"]) else None)


def test_sheets_named():
    assert set(SHEETS) == set(book())


def test_clients_only_from_rows_with_an_id_and_feeds_translated():
    clients = build(book()).clients.set_index("jobiqo_org_id")
    assert sorted(clients.index) == [17, 86, 4171, 4172, 5805]
    assert clients.loc[17, "output_feed"] == "JGP Scrape"
    assert clients.loc[4171, "output_feed"] == "JGP Scrape | JGP Backfill (v3)"
    assert pd.isna(clients.loc[4172, "output_feed"])           # Manual: no output feed
    assert pd.isna(clients.loc[5805, "output_feed"])           # Not found
    assert pd.isna(clients.loc[86, "output_feed"])             # unknown old value: blank and reported


def test_capture_method_and_client_id_per_row():
    load = build(book())
    assert key(mapping_row(load, "Northvale Borough Council")) == ("Individual scrape", "5")
    assert key(mapping_row(load, "Some CS Body")) == ("Civil service scrape", "302122")
    assert key(mapping_row(load, "Example PCC Recruitment")) == ("Ats client", "77")
    assert key(mapping_row(load, "Eastport Council")) == ("All tribepad feed", None)
    assert key(mapping_row(load, "Westmoor Scrape")) == ("N8N", None)
    assert key(mapping_row(load, "Example CS Office")) == ("Civil service scrape", None)
    assert key(mapping_row(load, "Example PCC")) == (None, None)     # matched on name: no Client_ID
    assert "Odd" not in set(load.mapping["client_org_name"])


def test_myjobscotland_rows_and_pending():
    load = build(book())
    m = load.mapping
    mjs = m[m["capture_method"] == "MyJobsScotland"].set_index("client_org_name")
    assert mjs.loc["Harbour Investigations and Review Commissioner", "status"] == "active"
    assert pd.isna(mjs.loc["Harbour Investigations and Review Commissioner", "client_id"])
    assert mjs["client_id"].isna().all() and mjs["client_key"].isna().all()
    assert mjs.loc["Glen Housing Association", "status"] == "pending"
    assert "Harbour Investigations & Review Commissioner" not in mjs.index   # same key: skipped
    report = "\n".join(load.report)
    assert "already in the mapping, skipped: Harbour Investigations & Review Commissioner" in report
    assert "Suggestion: pending 'Northvale Borough Council.'" in report


def test_repeated_names_and_client_ids_are_loaded_and_reported():
    b = book()
    b["Master_Client_Mapping"].loc[0, "Client_ID"] = "77"          # Northvale now shares account 77
    load = build(b)
    assert (load.mapping["name_key"] == "st marys school").sum() == 2
    assert (load.mapping["client_key"] == "77").sum() == 2
    assert any(line.startswith("Name used 2 times by rows matched on name") for line in load.report)
    assert any(line.startswith("Client_ID used 2 times") for line in load.report)


def test_details_cleaned():
    d = build(book()).details.set_index("jobiqo_org_id")
    assert d.loc[17, "government_code"] == "E07000999"
    assert pd.isna(d.loc[5805, "government_code"]) and pd.isna(d.loc[5805, "client_type"])


def test_report_lists_what_needs_checking():
    report = "\n".join(build(book()).report)
    for text in ("'abc'", "No capture method", "Carrier pigeon", "Manual -> (blank)",
                 "Team Scrape -> Individual scrape", "ATS_Organic whose output feed is not JGP ATS Organic Feed: 1"):
        assert text in report, text
