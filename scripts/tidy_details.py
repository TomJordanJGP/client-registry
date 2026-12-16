"""Tidy client details so every value is on its list, then seed the lists the editor can add to.

- HQ country: 'UK' becomes the nation, from the HQ region (an English region -> England). A client with no HQ
  country but a nation (the old field, being dropped) gets the nation.
- Client type and council tier: 'Abolished council' / 'Abolished' become the type and tier the council had, from
  its government code (E07 district, E10 county, E06 unitary). Status already says it is gone.
- Client type 'District council; Shared-service account' becomes 'Shared-service account' (it holds two codes).
- ATS platform: the spellings in ATS_MERGES are merged.
- The client types and ATS platforms left after that become the starting lists (list_values).

Every change is saved through writes.set_details (checked, logged as 'tidy'). Reruns change nothing.
Writes a report to internal/tidy/ listing every change, and the values Tom should look at.

Usage: venv/bin/python scripts/tidy_details.py [--live] [--apply]
Without --apply it only reports what would change.
"""
from __future__ import annotations

import argparse
import sys
from datetime import date, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pandas as pd  # noqa: E402

from registry import bq, config, writes  # noqa: E402

WHO = "tidy"
REPORT_DIR = Path(__file__).resolve().parent.parent / "internal" / "tidy"
NATIONS = ("Scotland", "Wales", "Northern Ireland")
ENGLISH_REGIONS = tuple(r for r in config.HQ_REGIONS[:9])
# An abolished council's type and tier, from the first three characters of its government code.
ABOLISHED = {"E07": ("District council", "Lower tier (two-tier)"),
             "E10": ("County council", "Upper tier (two-tier)"),
             "E06": ("Unitary authority", "Single tier")}
TYPE_MERGES = {"District council; Shared-service account": "Shared-service account"}
ATS_MERGES = {"Talos": "Talos360", "No ATS -": "No ATS", "Unknown": None}


def blank(value) -> bool:
    return value is None or (not isinstance(value, str) and pd.isna(value))


def country(row) -> str | None:
    """The HQ country the client should have."""
    now, region = row["hq_country"], row["hq_region"]
    if not blank(now) and now != "UK":
        return now
    if not blank(now):                                    # 'UK': the nation of its region
        if region in ENGLISH_REGIONS:
            return "England"
        return region if region in NATIONS else now      # no usable region: left for Tom
    return None if blank(row["nation"]) else row["nation"]


def type_and_tier(row) -> tuple:
    client_type, tier = (None if blank(row[f]) else row[f] for f in ("client_type", "council_tier"))
    code = None if blank(row["government_code"]) else row["government_code"][:3]
    if client_type == "Abolished council" and code in ABOLISHED:
        client_type = ABOLISHED[code][0]
    if tier == "Abolished" and code in ABOLISHED:
        tier = ABOLISHED[code][1]
    return TYPE_MERGES.get(client_type, client_type), tier


def ats(row):
    value = row["ats_platform"]
    return ATS_MERGES.get(value, value) if not blank(value) else None


def plan(details: pd.DataFrame) -> dict[str, dict[int, dict]]:
    """The changes, as set_details input, per group of fields."""
    groups: dict[str, dict[int, dict]] = {"hq_country": {}, "type_tier": {}, "ats_platform": {}}
    for _, row in details.iterrows():
        jid = int(row["jobiqo_org_id"])
        new_country = country(row)
        if new_country != (None if blank(row["hq_country"]) else row["hq_country"]):
            groups["hq_country"][jid] = {"hq_country": new_country}
        new_type, new_tier = type_and_tier(row)
        if (new_type, new_tier) != tuple(None if blank(row[f]) else row[f] for f in ("client_type", "council_tier")):
            groups["type_tier"][jid] = {"client_type": new_type, "council_tier": new_tier}
        new_ats = ats(row)
        if new_ats != (None if blank(row["ats_platform"]) else row["ats_platform"]):
            groups["ats_platform"][jid] = {"ats_platform": new_ats}
    return groups


def after(details: pd.DataFrame, groups: dict[str, dict[int, dict]]) -> pd.DataFrame:
    out = details.set_index("jobiqo_org_id").copy()
    for changes in groups.values():
        for jid, fields in changes.items():
            for f, v in fields.items():
                out.at[jid, f] = v
    return out.reset_index()


def report(dataset: str, details: pd.DataFrame, groups: dict, tidied: pd.DataFrame) -> str:
    names = details.set_index("jobiqo_org_id")["jobiqo_org_name"]
    old = details.set_index("jobiqo_org_id")
    lines = [f"# Client details tidy: {dataset}, {date.today():%-d %b %Y}", ""]
    for group, changes in groups.items():
        lines += [f"## {group}: {len(changes):,} clients", ""]
        moves = pd.Series([f"{old.at[j, f] if not blank(old.at[j, f]) else '(blank)'} → {v or '(blank)'}"
                           for j, c in changes.items() for f, v in c.items()
                           if (None if blank(old.at[j, f]) else old.at[j, f]) != v])
        for move, n in moves.value_counts().items():
            lines.append(f"- {move}: {n:,}")
        lines.append("")
    lines += ["## Starting lists", ""]
    for f in config.EDITABLE_LISTS:
        values = sorted({v for v in tidied[f] if not blank(v)}, key=str.lower)
        lines.append(f"- **{f}** ({len(values)}): " + "; ".join(values))
    lines += ["", "## For Tom to look at (not changed)", ""]
    for value, meaning in (("JobsGoPublic", "JGP's own ATS"), ("myjobscotland", "the Scottish councils' portal")):
        n = int((tidied["ats_platform"] == value).sum())
        lines.append(f"- ATS platform '{value}' kept as a value, read as {meaning} ({n} clients)")
    lines.append("- ATS platform 'Unknown' is made blank (blank already means not known); 'No ATS' is kept")
    stuck = tidied[tidied["hq_country"] == "UK"]
    lines.append(f"- HQ country still 'UK' (no usable region) ({len(stuck)}): "
                 + "; ".join(f"{j} {names[j]}" for j in stuck["jobiqo_org_id"]))
    lines += ["", "## Every change", "", "| Jobiqo ID | Client | Field | Before | After |", "|---|---|---|---|---|"]
    for changes in groups.values():
        for j, c in sorted(changes.items()):
            for f, v in c.items():
                before = old.at[j, f]
                if (None if blank(before) else before) != v:
                    lines.append(f"| {j} | {names[j]} | {f} | {'' if blank(before) else before} | {v or ''} |")
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    dataset = config.LIVE_DATASET if args.live else config.DEV_DATASET
    cl = bq.client()
    details = bq.read(cl, f"""SELECT d.*, l.jobiqo_org_name FROM `{config.ds(dataset)}.client_details` AS d
JOIN `{config.ds(dataset)}.client_list` AS l USING (jobiqo_org_id)""")
    if "nation" not in details.columns:
        details["nation"] = None                          # already dropped: nothing left to copy
    groups = plan(details)
    tidied = after(details, groups)

    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    path = REPORT_DIR / f"tidy_{dataset}_{datetime.now():%Y-%m-%d_%H%M}.md"
    path.write_text(report(dataset, details, groups, tidied))
    print(f"{dataset}: " + ", ".join(f"{g} {len(c):,}" for g, c in groups.items()) + f". Report: {path}")
    if not args.apply:
        print("Nothing changed: rerun with --apply to save.")
        return

    have = bq.read(cl, f"SELECT list_name, value FROM `{config.ds(dataset)}.list_values`")
    for f in config.EDITABLE_LISTS:
        existing = {v.lower() for v in have.loc[have["list_name"] == f, "value"]}
        for value in sorted({v for v in tidied[f] if not blank(v)}, key=str.lower):
            if value.lower() not in existing:
                writes.add_list_value(cl, dataset, WHO, f, value)
    for group, changes in groups.items():
        writes.set_details(cl, dataset, WHO, changes, action="tidy")
        print(f"Saved {group}: {len(changes):,} clients")
    problems = bq.read(cl, f"SELECT rule, problem, COUNT(*) AS n FROM `{config.ds(dataset)}.problems`"
                           " WHERE rule IN (12, 13) GROUP BY 1, 2")
    print("Problems left under rules 12-13:", problems.to_dict("records") or "none")


if __name__ == "__main__":
    main()
