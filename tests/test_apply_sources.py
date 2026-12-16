"""The sources-sheet plan, worked out offline from small made-up tables."""
import pandas as pd

import apply_sources as a

METHODS = pd.DataFrame({"capture_method": ["Ats client", "N8N", "Individual scrape", "All tribepad feed",
                                           "Civil service scrape", "MyJobsScotland"],
                        "key_type": ["id", "optional", "optional", "name", "id", "name"]})


def clients(*rows):
    return pd.DataFrame(rows, columns=["jobiqo_org_id", "jobiqo_org_name", "job_boards", "output_feed", "status",
                                       "tier"])


def mapping(*rows):
    return pd.DataFrame([(f"m{i}", *r, "active") for i, r in enumerate(rows)],
                        columns=["mapping_id", "client_id", "client_org_name", "capture_method", "jobiqo_org_id",
                                 "status"])


def sheet(*rows):
    return pd.DataFrame(rows, columns=["Organisation", "Jobiqo ID", "Source", "Feed file", "ATS feed account"])


def by_id(updates):
    return {u["mapping_id"]: (u["method"], u["client_id"], u["name"]) for u in updates}


def test_methods_follow_the_sheet():
    c = clients((1, "Eastmoor Council", None, "JGP ATS", "active", "organic"),
                (2, "Westmoor Council", None, "JGP ATS", "active", "organic"),
                (3, "Northmoor Council", None, "JGP ATS", "active", "paid"),
                (4, "Southmoor Council", None, "JGP ATS", "active", "paid"),
                (5, "Moor Trust", None, None, "active", "organic"),
                (6, "Moor Police", None, "JGP ATS", "active", "organic"))
    m = mapping(("11", "Eastmoor Council", "Ats client", 1),           # scraped now: becomes a scrape, keeps 11
                ("12", "Westmoor Council", "Individual scrape", 2),    # sheet: ATS feed with account 12
                ("13", "Northmoor Council", "Ats client", 3),          # Tribepad now: converted, name-matched
                ("14", "Southmoor Council", "N8N", 4),                 # ATS feed via n8n: renamed only
                (None, "Moor Trust", None, 5),                         # no method yet: Tribepad
                ("16", "Moor Police", "Ats client", 6))                # ATS and Tribepad: keeps ATS, adds Tribepad
    s = sheet(("Eastmoor Council", "1", "Individual scrape", "jgp_scraping_feed", None),
              ("Westmoor Council", "2", "ATS feed", "jgp_ats_feed", "12"),
              ("Northmoor District", "3", "Tribepad feed (organic)", "jgp_backfill_feed_v1", None),
              ("Southmoor Council", "4", "ATS feed", "jgp_ats_feed", "14"),
              ("Moor Trust", "5", "Tribepad feed (paid)", "jgp_tribepad_feed", None),
              ("Moor Police", "6", "ATS feed", "jgp_ats_feed", "16"),
              ("Moor Police Jobs", "6", "Tribepad feed (organic)", "jgp_ats_feed", None))
    p = a.plan(s, set(), c, m, METHODS)
    assert [new for _, new in p.renames] == ["ATS", "ATS (via n8n)", "Tribepad feed"]
    assert by_id(p.updates) == {"m0": ("Individual scrape", "11", "Eastmoor Council"),
                                "m1": ("ATS", "12", "Westmoor Council"),
                                "m2": ("Tribepad feed", None, "Northmoor District"),
                                "m4": ("Tribepad feed", None, "Moor Trust")}
    assert [(x["jid"], x["method"], x["name"]) for x in p.adds] == [(6, "Tribepad feed", "Moor Police Jobs")]
    assert p.left == [] and p.n8n_key        # every ATS (via n8n) row has an ATS account


def test_a_name_already_matched_elsewhere_is_reported_not_saved():
    c = clients((1, "Eastmoor Council", None, None, "active", None), (2, "Westmoor Council", None, None, "active", None))
    m = mapping((None, "Moor Jobs", "All tribepad feed", 1))
    s = sheet(("Moor Jobs", "2", "Tribepad feed (organic)", "jgp_backfill_feed_v1", None),
              ("Ghost Council", "9", "ATS feed", "jgp_ats_feed", "99"))
    p = a.plan(s, set(), c, m, METHODS)
    assert not p.adds and len(p.left) == 2
    assert any("already used" in x for x in p.left) and any("not in the registry" in x for x in p.left)


def test_output_feeds_tiers_and_statuses():
    c = clients((1, "Sheet One Feed", None, "JGP ATS", "dormant", "organic"),
                (2, "Sheet Two Feeds", None, "JGP ATS", "active", "organic"),
                (3, "Organic Listed", None, "JGP ATS", "active", "organic"),
                (4, "Plain ATS", None, "JGP Scrape", "dormant", "organic"),
                (5, "Dormant No Feed", None, None, "dormant", "organic"),
                (6, "Active No Feed", None, None, "active", "paid"),
                (7, "Mixed Routes", None, "JGP Scrape", "active", "organic"),
                (8, "Gone", None, None, "dissolved", "organic"))
    m = mapping(("1", "Sheet One Feed", "Ats client", 1), ("2", "Sheet Two Feeds", "Ats client", 2),
                ("3", "Organic Listed", "Ats client", 3), ("4", "Plain ATS", "Ats client", 4),
                ("5", "Dormant No Feed", "Ats client", 5), ("6", "Active No Feed", "Ats client", 6),
                ("7", "Mixed Routes", "Ats client", 7), (None, "Mixed Routes", "Individual scrape", 7),
                ("8", "Gone", "Ats client", 8))
    s = sheet(("Sheet One Feed", "1", "ATS feed", "jgp_ats_organic_feed", "1"),
              ("Sheet Two Feeds", "2", "ATS feed", "jgp_ats_feed", "2"),
              ("Sheet Two Feeds", "2", "ATS feed", "jgp_backfill_feed_v1", "2"))
    p = a.plan(s, {3}, c, m, METHODS)
    assert {j: new for j, (_, new, _) in p.feeds.items()} == {
        1: "JGP ATS Organic Feed",      # the sheet's one feed file
        3: "JGP ATS Organic Feed",      # not on the sheet, Organic on the Organisation list
        4: "JGP ATS",                   # not on the sheet: the normal ATS feed
        6: "JGP ATS"}                   # active with no feed: filled; dormant with none (5) stays blank
    assert [x.split(":")[0] for x in p.several_feeds] == ["2 Sheet Two Feeds"]
    # Kept: 1 on the organic feed, 3 Organic, 6 paid, 7 not ATS-only, 8 gone. Cleared: the rest.
    assert p.tiers == {2: "organic", 4: "organic", 5: "organic"}
    assert p.statuses == {1: "dormant"}


def test_organic_ids_reads_the_flag_whatever_the_case():
    org = pd.DataFrame({"Organization ID": ["1", "2", "3", "3"], "ATS_organic": ["Organic", None, " organic ", None]})
    assert a.organic_ids(org) == {1, 3}
