"""Bring capture methods, output feeds, ATS clients' tier and statuses in line with the sources sheet.

Inputs (internal: they name real clients):
- --sources: the "sources" tab (every client with live jobs) as CSV. Columns: Organisation, Jobiqo ID, Source,
  Feed file, Jobs, ATS feed account.
- --organic: the Jobiqo Organisations "Organisation list" tab as CSV. Columns: Organization ID, ATS_organic.
  A client is Organic when any of its rows says "Organic".

What it does, in this order, every change through registry/writes.py:
1. Renames the capture methods to Tom's names (RENAMES).
2. Gives every sheet row an active mapping row for its source: it relabels the client's row that carries the
   sheet's ATS account, converts a legacy ATS row (to Individual scrape, keeping its Client_ID, or to Tribepad
   feed, name-matched), gives a blank-method row its method, or adds a row. Anything else is reported.
3. Output feed: a client on the sheet with one feed file gets that feed's output feed; one with several is left
   for Tom. A client not on the sheet whose routes are all ATS goes to JGP ATS Organic Feed if Organic, else
   JGP ATS; a dormant one with no output feed keeps none until it posts again.
4. Tier of clients whose routes are all ATS: paid stays; organic stays if the client is Organic or on the
   organic ATS feed; otherwise the tier is cleared (not set).
5. A dormant client with jobs on the sheet becomes active.
6. ATS (via n8n) needs a Client_ID once every row of it has one.

Usage: venv/bin/python scripts/apply_sources.py --sources <csv> --organic <csv> [--live] [--apply]
Without --apply it only reports. Either way it writes a report to internal/sources_check/.
"""
from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import pandas as pd  # noqa: E402
from rapidfuzz import fuzz  # noqa: E402

from registry import bq, config, writes  # noqa: E402
from registry.names import name_key  # noqa: E402

WHO = "sources sheet"
RENAMES = (("Ats client", "ATS"), ("API into ats", "ATS (via API)"), ("Feed into ats", "ATS (via feed)"),
           ("N8N", "ATS (via n8n)"), ("All tribepad feed", "Tribepad feed"))
N8N = "ATS (via n8n)"
ATS_METHODS = {"ATS", "ATS (via API)", "ATS (via feed)", N8N}
SCRAPE, TRIBEPAD = "Individual scrape", "Tribepad feed"
# The sheet's Source -> the capture method it means (an ATS feed may come by any ATS method).
SOURCE_METHOD = {"ATS feed": "ATS", "Individual scrape": SCRAPE, "Civil Service Jobs": "Civil service scrape",
                 "MyJobScotland": "MyJobsScotland", "Tribepad feed (organic)": TRIBEPAD,
                 "Tribepad feed (paid)": TRIBEPAD, "Tribepad feed": TRIBEPAD}
# The sheet's Feed file -> the registry's output feed.
OUTPUT_FEED = {"jgp_ats_feed": "JGP ATS", "jgp_ats_organic_feed": "JGP ATS Organic Feed",
               "jgp_myjobscotland_feed": "JGP Scrape | My Jobs Scotland",
               "jgp_backfill_feed_v1": "JGP scrape | JGP Backfill", "jgp_backfill_feed_v2": "JGP scrape | JGP London",
               "jgp_backfill_feed_v3": "JGP Scrape | JGP Backfill (v3)",
               "civil_service_jobs_uk": "JGP scrape | Civil Service Jobs UK", "jgp_scraping_feed": "JGP Scrape",
               "jgp_tribepad_feed": "JGP External ATS | Tribepad",
               "jgp_falkland_islands_government_feed": "JGP | Falkland Island"}
ORGANIC_FEED, ATS_FEED = "JGP ATS Organic Feed", "JGP ATS"
ORDER = {"ATS feed": 0, "Individual scrape": 1}     # ATS rows claim their accounts first; Tribepad and the rest last


def _clean(value) -> str | None:
    if value is None or (not isinstance(value, str) and pd.isna(value)):
        return None
    return str(value).strip() or None


@dataclass
class Plan:
    renames: list[tuple[str, str]] = field(default_factory=list)
    updates: list[dict] = field(default_factory=list)   # mapping_id, jid, client_id, name, method, was, why
    adds: list[dict] = field(default_factory=list)      # jid, client_id, name, method, why
    feeds: dict[int, tuple[str | None, str, str]] = field(default_factory=dict)   # jid -> (was, new, why)
    tiers: dict[int, str] = field(default_factory=dict)  # jid -> tier being cleared
    statuses: dict[int, str] = field(default_factory=dict)   # jid -> status being changed to active
    n8n_key: bool = False
    left: list[str] = field(default_factory=list)       # sheet rows not placed, with the reason
    several_feeds: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def organic_ids(organisation_list: pd.DataFrame) -> set[int]:
    flagged = organisation_list[organisation_list["ATS_organic"].fillna("").str.strip().str.lower() == "organic"]
    return {int(float(i)) for i in flagged["Organization ID"] if _clean(i)}


def plan(sheet: pd.DataFrame, organic: set[int], clients: pd.DataFrame, mapping: pd.DataFrame,
         methods: pd.DataFrame) -> Plan:
    """clients: jobiqo_org_id, jobiqo_org_name, output_feed, status, tier. mapping: the non-retired rows with
    mapping_id, client_id, client_org_name, capture_method, jobiqo_org_id, status. methods: capture_method,
    key_type."""
    p = Plan()
    rename = dict(RENAMES)
    on_list = set(methods["capture_method"])
    p.renames = [(old, new) for old, new in RENAMES if old in on_list]
    key_type = {rename.get(m, m): k for m, k in zip(methods["capture_method"], methods["key_type"])}
    name_methods = {m for m, k in key_type.items() if k == "name"}

    rows = [{**r, "capture_method": rename.get(r["capture_method"], r["capture_method"])}
            for r in mapping.to_dict("records")]
    for r in rows:
        r["client_id"], r["capture_method"] = _clean(r["client_id"]), _clean(r["capture_method"])
    active: dict[int, list[dict]] = {}
    for r in rows:
        if r["status"] == "active" and pd.notna(r["jobiqo_org_id"]):
            active.setdefault(int(r["jobiqo_org_id"]), []).append(r)
    taken_names = {name_key(r["client_org_name"]): r["mapping_id"] for r in rows
                   if r["capture_method"] in name_methods}
    c = clients.set_index("jobiqo_org_id")

    def change(r: dict, why: str, method: str, client_id: str | None, name: str | None = None) -> None:
        new = {"mapping_id": r["mapping_id"], "jid": int(r["jobiqo_org_id"]), "client_id": client_id,
               "name": name or r["client_org_name"], "method": method, "why": why,
               "was": f"{r['capture_method'] or '(none)'}, {r['client_id'] or 'no Client_ID'}, {r['client_org_name']}"}
        p.updates.append(new)
        r.update({"capture_method": method, "client_id": client_id, "client_org_name": new["name"]})

    def name_free(name: str, mapping_id: str | None) -> bool:
        owner = taken_names.get(name_key(name))
        return owner is None or owner == mapping_id

    sheet = sheet.assign(_order=sheet["Source"].map(ORDER).fillna(2)).sort_values(["_order"], kind="stable")
    claimed: set[str] = set()
    for s in sheet.to_dict("records"):
        jid, source, account = int(s["Jobiqo ID"]), s["Source"], _clean(s["ATS feed account"])
        name, label = _clean(s["Organisation"]), f"{s['Jobiqo ID']} {s['Organisation']} ({s['Source']})"
        if jid not in c.index:
            p.left.append(f"{label}: not in the registry")
            continue
        mine = active.get(jid, [])
        free = [r for r in mine if r["mapping_id"] not in claimed]
        by_account = next((r for r in mine if account and r["client_id"] == account), None)
        if source == "ATS feed":
            r = by_account or next((r for r in free if r["capture_method"] in ATS_METHODS), None)
            if r is None:
                p.left.append(f"{label}: no row for ATS account {account}")
                continue
            claimed.add(r["mapping_id"])
            if r["capture_method"] not in ATS_METHODS:
                change(r, f"sheet: ATS feed, account {account}", "ATS", r["client_id"])
        elif source == "Individual scrape":
            r = by_account if by_account is not None and by_account["mapping_id"] not in claimed else None
            r = r or next((r for r in free if r["capture_method"] == SCRAPE), None)
            if r is None:
                legacy = [r for r in free if r["capture_method"] in ATS_METHODS]
                if len(legacy) > 1:
                    p.left.append(f"{label}: several old ATS rows, none with this account")
                    continue
                r = legacy[0] if legacy else None
            if r is None:
                p.adds.append({"jid": jid, "client_id": None, "name": name, "method": SCRAPE,
                               "why": "sheet: Individual scrape, no row to convert"})
                continue
            claimed.add(r["mapping_id"])
            if r["capture_method"] != SCRAPE:
                change(r, "sheet: Individual scrape (old ATS account kept)", SCRAPE, r["client_id"])
        elif SOURCE_METHOD.get(source) == TRIBEPAD:
            r = next((r for r in free if r["capture_method"] == TRIBEPAD), None)
            if r is not None:
                claimed.add(r["mapping_id"])
                continue
            blank = next((r for r in free if r["capture_method"] is None), None)
            legacy = sorted((r for r in free if r["capture_method"] in ATS_METHODS | {SCRAPE}),
                            key=lambda r: -fuzz.token_sort_ratio(name_key(r["client_org_name"]), name_key(name)))
            r = blank or (legacy[0] if legacy else None)
            new_name = r["client_org_name"] if r is blank and blank is not None else name
            if not name_free(new_name, r["mapping_id"] if r else None):
                p.left.append(f"{label}: the name {new_name} is already used by another name-matched row")
                continue
            taken_names[name_key(new_name)] = r["mapping_id"] if r else f"new {jid}"
            if r is None:
                p.adds.append({"jid": jid, "client_id": None, "name": name, "method": TRIBEPAD,
                               "why": f"sheet: {source}, no row to convert"})
                continue
            claimed.add(r["mapping_id"])
            kept = "" if r is blank else " (old row converted" + ("; Client_ID in the log)" if r["client_id"] else ")")
            change(r, f"sheet: {source}{kept}", TRIBEPAD, None, new_name)
            for other in legacy[1:] if r is not blank else legacy:
                p.notes.append(f"{jid} {c.at[jid, 'jobiqo_org_name']}: also has the old row "
                               f"{other['capture_method']} {other['client_id']} {other['client_org_name']} (left as is)")
        else:
            method = SOURCE_METHOD[source]
            r = next((r for r in free if r["capture_method"] == method), None)
            if r is None:
                p.left.append(f"{label}: no {method} row (not added: it needs its code or name from the source)")
            else:
                claimed.add(r["mapping_id"])

    # Methods each client will have once the plan is applied (added rows included).
    after: dict[int, set] = {jid: {r["capture_method"] for r in rs} for jid, rs in active.items()}
    for a in p.adds:
        after.setdefault(a["jid"], set()).add(a["method"])
    ats_only = {jid for jid, ms in after.items() if ms and ms <= ATS_METHODS}
    feeds_of = sheet.groupby(sheet["Jobiqo ID"].astype(int))["Feed file"].agg(lambda f: sorted(set(f)))
    gone = set(config.GONE_STATUSES)

    for jid, row in c.iterrows():
        jid = int(jid)                         # plain ints: numpy ints can't be sent as query parameters
        current = _clean(row["output_feed"])
        if jid in feeds_of.index:
            files = feeds_of[jid]
            if len(files) > 1:
                p.several_feeds.append(f"{jid} {row['jobiqo_org_name']}: {', '.join(files)} (output feed now "
                                       f"{current or 'none'})")
                continue
            want, why = OUTPUT_FEED[files[0]], f"sheet: {files[0]}"
            if jid in organic and files[0] == "jgp_ats_feed":
                p.notes.append(f"{jid} {row['jobiqo_org_name']}: Organic on the Organisation list, but the sheet "
                               "has it on jgp_ats_feed (the sheet wins)")
        elif jid in ats_only and row["status"] not in gone and (current or row["status"] in ("active", "new")):
            want, why = (ORGANIC_FEED, "ATS client, Organic") if jid in organic else (ATS_FEED, "ATS client")
        else:
            continue
        if current != want:
            p.feeds[jid] = (current, want, why)

    on_organic_feed = {jid for jid, files in feeds_of.items() if "jgp_ats_organic_feed" in files}
    for jid in sorted(ats_only):
        row = c.loc[jid]
        tier = _clean(row["tier"])
        if row["status"] in gone or tier in (None, "paid"):
            continue
        if tier == "organic" and (jid in organic or jid in on_organic_feed):
            continue
        p.tiers[jid] = tier

    for jid in map(int, feeds_of.index):
        if jid in c.index and c.at[jid, "status"] == "dormant":
            p.statuses[jid] = "dormant"
        elif jid in c.index and c.at[jid, "status"] in gone:
            p.notes.append(f"{jid} {c.at[jid, 'jobiqo_org_name']}: has jobs on the sheet but is {c.at[jid, 'status']}")
    for jid, files in feeds_of.items():
        if "jgp_tribepad_feed" in files and jid in c.index and _clean(c.at[jid, "tier"]) != "paid":
            p.notes.append(f"{jid} {c.at[jid, 'jobiqo_org_name']}: on the paid Tribepad feed, but its tier is "
                           f"{_clean(c.at[jid, 'tier']) or 'not set'}")

    n8n_rows = [r for r in rows if r["capture_method"] == N8N]
    p.n8n_key = key_type.get(N8N) != "id" and all(r["client_id"] for r in n8n_rows)
    return p


def report(dataset: str, p: Plan, names: pd.Series) -> str:
    def n(jid: int) -> str:
        return f"{jid} {names.get(jid, '?')}"

    out = [f"# Sources sheet: {dataset}, {datetime.now():%Y-%m-%d %H:%M}", "",
           f"- Capture method renames: {len(p.renames)}", f"- Mapping rows changed: {len(p.updates)}",
           f"- Mapping rows added: {len(p.adds)}", f"- Output feeds changed: {len(p.feeds)}",
           f"- Tiers cleared: {len(p.tiers)}", f"- Dormant clients made active: {len(p.statuses)}",
           f"- ATS (via n8n) to need a Client_ID: {'yes' if p.n8n_key else 'no'}",
           f"- Sheet rows not placed: {len(p.left)}", f"- Clients with several feed files (left for Tom): "
           f"{len(p.several_feeds)}", ""]
    if p.renames:
        out += ["## Renames", ""] + [f"- {a} → {b}" for a, b in p.renames] + [""]
    if p.updates:
        out += ["## Mapping rows changed", "", "| Client | Was | Now | Why |", "|---|---|---|---|"]
        out += [f"| {n(u['jid'])} | {u['was']} | {u['method']}, {u['client_id'] or 'no Client_ID'}, {u['name']} | "
                f"{u['why']} |" for u in sorted(p.updates, key=lambda u: u["jid"])] + [""]
    if p.adds:
        out += ["## Mapping rows added", ""] + [f"- {n(a['jid'])}: {a['method']}, {a['name']} ({a['why']})"
                                                for a in sorted(p.adds, key=lambda a: a["jid"])] + [""]
    if p.feeds:
        out += ["## Output feeds changed", "", "| Client | Was | Now | Why |", "|---|---|---|---|"]
        out += [f"| {n(j)} | {was or '(none)'} | {new} | {why} |" for j, (was, new, why) in sorted(p.feeds.items())]
        out += [""]
    if p.tiers:
        out += ["## Tier cleared (ATS clients, not paid, not Organic)", ""]
        out += [f"- {n(j)}: was {t}" for j, t in sorted(p.tiers.items())] + [""]
    if p.statuses:
        out += ["## Made active (jobs on the sheet)", ""] + [f"- {n(j)}" for j in sorted(p.statuses)] + [""]
    for title, items in (("Sheet rows not placed", p.left), ("Several feed files: output feed left for Tom",
                                                               p.several_feeds), ("Notes", p.notes)):
        if items:
            out += [f"## {title}", ""] + [f"- {i}" for i in items] + [""]
    return "\n".join(out)


def apply(cl, dataset: str, p: Plan, clients: pd.DataFrame) -> None:
    for old, new in p.renames:
        writes.rename_capture_method(cl, dataset, WHO, old, new)
    for u in p.updates:
        writes.update_mapping(cl, dataset, WHO, u["mapping_id"], u["client_id"], u["name"], u["method"], u["jid"])
    for a in p.adds:
        writes.add_mapping(cl, dataset, WHO, a["client_id"], a["name"], a["method"], a["jid"])
    c = clients.set_index("jobiqo_org_id")
    for jid, (_, new, _) in p.feeds.items():
        writes.update_client(cl, dataset, WHO, jid, c.at[jid, "jobiqo_org_name"], _clean(c.at[jid, "job_boards"]),
                             new)
    if p.tiers:
        writes.set_details(cl, dataset, WHO, {jid: {"tier": None} for jid in p.tiers}, action="sources")
    for jid in p.statuses:
        writes.set_client_status(cl, dataset, WHO, jid, "active")
    if p.n8n_key:
        writes.rename_capture_method(cl, dataset, WHO, N8N, N8N, key_type="id")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--sources", required=True)
    parser.add_argument("--organic", required=True)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    dataset = config.LIVE_DATASET if args.live else config.DEV_DATASET

    sheet = pd.read_csv(args.sources, dtype=str)
    organisation_list = pd.read_csv(args.organic, dtype=str)
    for frame, columns, what in ((sheet, {"Organisation", "Jobiqo ID", "Source", "Feed file", "ATS feed account"},
                                  "sources"), (organisation_list, {"Organization ID", "ATS_organic"}, "organic")):
        if columns - set(frame.columns):
            sys.exit(f"The {what} file has no {sorted(columns - set(frame.columns))} column. Nothing changed.")
    unknown = (set(sheet["Source"]) - set(SOURCE_METHOD)) | (set(sheet["Feed file"]) - set(OUTPUT_FEED))
    if unknown:
        sys.exit(f"Unknown sources or feed files on the sheet: {sorted(unknown)}. Nothing changed.")

    cl = bq.client()
    ds = config.ds(dataset)

    def load():
        clients = bq.read(cl, f"""SELECT l.jobiqo_org_id, l.jobiqo_org_name, l.job_boards, l.output_feed, l.status, d.tier
FROM `{ds}.client_list` AS l LEFT JOIN `{ds}.client_details` AS d USING (jobiqo_org_id)""")
        mapping = bq.read(cl, f"""SELECT mapping_id, client_id, client_org_name, capture_method, jobiqo_org_id, status
FROM `{ds}.client_mapping` WHERE status != 'retired'""")
        methods = bq.read(cl, f"SELECT capture_method, key_type FROM `{ds}.capture_methods`")
        return clients, mapping, methods

    clients, mapping, methods = load()
    p = plan(sheet, organic_ids(organisation_list), clients, mapping, methods)
    out = ROOT / "internal" / "sources_check" / f"apply_{dataset}_{datetime.now():%Y-%m-%d_%H%M%S}.md"
    out.write_text(report(dataset, p, clients.set_index("jobiqo_org_id")["jobiqo_org_name"]))
    print(f"{dataset}: {len(p.renames)} renames, {len(p.updates)} rows changed, {len(p.adds)} added, "
          f"{len(p.feeds)} output feeds, {len(p.tiers)} tiers cleared, {len(p.statuses)} made active, "
          f"{len(p.left)} not placed. Report: {out}")
    if not args.apply:
        print("Nothing changed: rerun with --apply to save.")
        return
    apply(cl, dataset, p, clients)
    print("Saved.")


if __name__ == "__main__":
    main()
