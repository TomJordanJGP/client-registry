"""Turn the old workbook into the registry's three tables, plus a report of everything Tom should check."""
from __future__ import annotations

import uuid
from collections import Counter
from dataclasses import dataclass, field

import pandas as pd
from rapidfuzz import fuzz

from . import config
from .names import name_key, similar

SHEETS = ("Master_Client_List", "Master_Client_Mapping", "MyJobScotland", "GovJobsMapping")
NOT_FOUND = {"not found"}

# Old Main_Output_Feed values -> the new output feeds. None = no output feed. Tom confirms these in the
# dry-run report; any old value not listed here is reported and left blank.
OLD_OUTPUT_FEEDS = {
    "ATS": "JGP ATS",
    "ATS organic": "JGP ATS Organic Feed",
    "Scraping": "JGP Scrape",
    "Civil Service": "JGP scrape | Civil Service Jobs UK",
    "Myjobscotland": "JGP Scrape | My Jobs Scotland",
    "JGP London backfill": "JGP scrape | JGP London",
    "Backfill v1": "JGP scrape | JGP Backfill",
    "Organic-1 backfill": "JGP Scrape | JGP Backfill (v3)",
    "Manual": None,
}
# Capture methods whose rows are matched on the employer's name (None: method not known yet, also by name).
NAME_MATCHED = {m for m, t in config.STARTING_CAPTURE_METHODS.items() if t == "name"} | {None}
ATS_DEFAULT = "Ats client"   # the old workbook can't say which ATS route a row uses; Tom refines in the app


@dataclass
class FirstLoad:
    clients: pd.DataFrame
    mapping: pd.DataFrame
    details: pd.DataFrame
    report: list[str] = field(default_factory=list)


def _clean(value) -> str | None:
    if value is None or (not isinstance(value, str) and pd.isna(value)):
        return None
    text = str(value).strip()
    return text or None


def _found(value) -> str | None:
    text = _clean(value)
    return None if text is None or text.lower() in NOT_FOUND else text


def _int(value) -> int | None:
    text = _clean(value)
    return int(float(text)) if text else None


def _values(column: pd.Series, fn=_clean) -> list:
    """Cleaned cells as a plain list. (Series.map would turn None back into NaN on pandas 3.)"""
    return [fn(v) for v in column]


def job_boards(value) -> str | None:
    parts = {p.strip().lower() for p in (_clean(value) or "").split(",") if p.strip()}
    known = [b for b in config.JOB_BOARDS if b in parts]
    unknown = sorted(parts - set(config.JOB_BOARDS))
    return ",".join(known + unknown) or None          # unknown values kept so Problems shows them


def scrape_method(old_method: str | None) -> str | None:
    """The new capture method for a client the old list marks as scraped, else None."""
    old = (old_method or "").lower()
    if "n8n" in old:
        return "N8N"
    if "scrape" in old:
        return "Individual scrape"
    return None


def _mapping_row(client_id, name, method, jobiqo_org_id, status) -> dict:
    return {"mapping_id": str(uuid.uuid4()), "client_id": client_id, "client_key": name_key(client_id) or None,
            "client_org_name": name, "name_key": name_key(name), "capture_method": method,
            "jobiqo_org_id": jobiqo_org_id, "status": status}


def _counts(title: str, pairs: Counter) -> list[str]:
    return [title] + [f"  {old} -> {new or '(blank)'}: {n}" for (old, new), n in pairs.most_common()]


def build(book: dict[str, pd.DataFrame], hq: pd.DataFrame | None = None) -> FirstLoad:
    report: list[str] = []
    lst = book["Master_Client_List"].copy()
    lst["_id"] = pd.array(_values(lst["Jobiqo_Org_ID"], _int), dtype="Int64")
    with_id = lst[lst["_id"].notna()]

    old_feeds = _values(with_id["Main_Output_Feed"], _found)
    unknown_feeds = sorted({f for f in old_feeds if f and f not in OLD_OUTPUT_FEEDS})
    clients = pd.DataFrame({
        "jobiqo_org_id": with_id["_id"].astype("int64").tolist(),
        "jobiqo_org_name": _values(with_id["Jobiqo_Org_Name"]),
        "job_boards": _values(with_id["Job_Boards"], job_boards),
        "output_feed": [OLD_OUTPUT_FEEDS.get(f) for f in old_feeds],
        "status": "active",
    })
    clients["name_key"] = [name_key(n) for n in clients["jobiqo_org_name"]]
    feed_moves = Counter((old or "(blank)", OLD_OUTPUT_FEEDS.get(old)) for old in old_feeds)
    old_method = dict(zip(clients["jobiqo_org_id"], _values(with_id["Jobs_Capture_Method"])))
    organic = [flag for flag, feed in zip(_values(with_id["ATS_Organic"]), clients["output_feed"])
               if flag and feed != "JGP ATS Organic Feed"]

    cs_codes = {c for c in _values(book["GovJobsMapping"]["external_id"]) if c}
    mjs = book["MyJobScotland"]
    mjs_names = _values(mjs["organisation_name"])
    mjs_keys = {name_key(n) for n in mjs_names if n}

    rows: list[dict] = []
    ats_moves: Counter = Counter()
    for r in book["Master_Client_Mapping"].to_dict("records"):
        cid, name, jid = _clean(r["Client_ID"]), _clean(r["Client_Org_Name"]), _int(r["Jobiqo_Org_ID"])
        old = old_method.get(jid)
        if cid in cs_codes:
            row = (cid, "Civil service scrape")
        elif cid and cid.isdigit():
            row = (cid, scrape_method(old) or ATS_DEFAULT)
            ats_moves[(old or "(blank)", row[1])] += 1
        elif cid:
            report.append(f"Not loaded, unrecognised Client_ID {cid!r}: {name} -> {jid}")
            continue
        elif name_key(name) in mjs_keys:
            row = (None, "MyJobsScotland")                       # matched on the name: no Client_ID
        elif scrape_method(old):
            row = (None, scrape_method(old))                     # scrapes have no key
        elif "tribepad" in (old or "").lower():
            row = (None, "All tribepad feed")
        elif old == "Civil Service":
            row = (None, "Civil service scrape")
            report.append(f"Civil Service row with no code (Problems: Client_ID missing): {name} -> {jid}")
        else:
            row = (None, None)                                    # matched on the name; method unknown
            report.append(f"No capture method (Problems: capture method missing): {name} -> {jid}")
        rows.append(_mapping_row(row[0], name, row[1], jid, "active"))

    # Rows with no Client_ID and no scrape method are matched on their name, so each name is loaded once.
    named = Counter(r["name_key"] for r in rows if r["client_id"] is None and r["capture_method"] in NAME_MATCHED)
    for name, jid in zip(mjs_names, _values(mjs["jobiqo_id"], _int)):
        if name and jid is not None and not named[name_key(name)]:
            rows.append(_mapping_row(None, name, "MyJobsScotland", jid, "active"))
            named[name_key(name)] += 1
            report.append(f"Added MyJobsScotland name row: {name} -> {jid}")

    client_keys = clients["name_key"].tolist()
    for name in _values(lst.loc[lst["_id"].isna(), "Jobiqo_Org_Name"]):
        if not name:
            continue
        if named[name_key(name)]:
            report.append(f"Pending employer already in the mapping, skipped: {name}")
            continue
        rows.append(_mapping_row(None, name, "MyJobsScotland", None, "pending"))
        named[name_key(name)] += 1
        for i, score in similar(name_key(name), client_keys, cutoff=config.SIMILAR_CONFIRM, limit=1):
            report.append(f"Suggestion: pending '{name}' looks like client "
                          f"'{clients.iloc[i]['jobiqo_org_name']}' ({clients.iloc[i]['jobiqo_org_id']}),"
                          f" score {score}")

    keys = Counter(r["client_key"] for r in rows if r["client_key"])
    for key, n in keys.items():
        if n > 1:
            names = [f"{r['client_org_name']} -> {r['jobiqo_org_id']}" for r in rows if r["client_key"] == key]
            report.append(f"Client_ID used {n} times (Problems: Client_ID appears more than once): "
                          + " | ".join(names))
    for key, n in named.items():
        if n > 1:
            names = [f"{r['client_org_name']} -> {r['jobiqo_org_id']}" for r in rows
                     if r["name_key"] == key and r["client_id"] is None and r["capture_method"] in NAME_MATCHED]
            report.append(f"Name used {n} times by rows matched on name (Problems once they have a "
                          "name-matched capture method): " + " | ".join(names))

    mapping = pd.DataFrame(rows, columns=list(_mapping_row(None, "", "", None, "").keys()))
    mapping["jobiqo_org_id"] = mapping["jobiqo_org_id"].astype("Int64")

    details = pd.DataFrame({
        "jobiqo_org_id": clients["jobiqo_org_id"],
        "government_code": _values(with_id["Government_Code"], _found),
        "client_type": _values(with_id["Client_type"]),
        "nation": _values(with_id["Nation"]),
        "council_tier": _values(with_id["Council_Tier"]),
        "ats_platform": _values(with_id["ATS_Platform"]),
        "careers_url": _values(with_id["Careers/Jobs_URL"]),
    })
    details["paid_feed"] = pd.Series([pd.NA] * len(details), dtype="boolean")
    details = _add_hq(details, clients, hq, report)

    methods = mapping["capture_method"].fillna("(none)").value_counts().to_dict()
    summary = [f"Clients: {len(clients)}",
               f"Mapping rows: {len(mapping)} ({mapping['status'].value_counts().to_dict()})",
               f"By capture method: {methods}",
               f"Details rows: {len(details)}"]
    summary += _counts("Output feed: old value -> loaded as (clients)", feed_moves)
    if unknown_feeds:
        summary.append(f"Old output feeds not translated (left blank): {unknown_feeds}")
    summary.append(f"Clients flagged ATS_Organic whose output feed is not JGP ATS Organic Feed: {len(organic)}")
    summary += _counts("ATS-number rows: client list's old capture method -> loaded as", ats_moves)
    return FirstLoad(clients, mapping, details, summary + report)


HQ_COLUMNS = {"Street": "hq_street", "City": "hq_city", "County": "hq_county", "Postal Code": "hq_postcode",
              "Region": "hq_region", "Country": "hq_country", "Website": "hq_website"}


def _add_hq(details: pd.DataFrame, clients: pd.DataFrame, hq: pd.DataFrame | None,
            report: list[str]) -> pd.DataFrame:
    for column in HQ_COLUMNS.values():
        details[column] = None
    if hq is None:
        report.append("HQ addresses: not supplied")
        return details
    keys = dict(zip(clients["jobiqo_org_id"], clients["name_key"]))
    taken, skipped = set(), 0
    for r in hq.to_dict("records"):
        jid = _int(r.get("Organisation ID"))
        hq_key = name_key(_clean(r.get("Organisation Name")))
        if jid not in keys or fuzz.token_sort_ratio(hq_key, keys[jid]) < 90 or jid in taken:
            skipped += 1
            continue
        taken.add(jid)
        idx = details.index[details["jobiqo_org_id"] == jid]
        for source, column in HQ_COLUMNS.items():
            details.loc[idx, column] = _clean(r.get(source))
    report.append(f"HQ addresses: {len(taken)} matched by ID and name, {skipped} not loaded")
    return details
