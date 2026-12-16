"""Load which clients pay (tier, paid basis, paid from, paid until), in one logged transaction.

The file lists every paying client, one row per client (internal: it names real clients). Columns:
Jobiqo ID, Paid basis, Paid from, Paid until (dates as YYYY-MM-DD; blank when not known). Extra columns are ignored.

A listed client is paid until its paid until date has passed, then organic (its dates are kept). A blank paid
until counts as still paid. A client NOT in the file that was paid becomes organic, keeping its earlier paid basis
and dates; any other client not in the file keeps its tier (organic, or blank: not set).

Usage: venv/bin/python scripts/load_paid.py --file internal/paid/<file>.csv [--live] [--apply]
Without --apply it only reports what would change.
"""
from __future__ import annotations

import argparse
import sys
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pandas as pd  # noqa: E402

from registry import bq, config, writes  # noqa: E402

COLUMNS = ("Jobiqo ID", "Paid basis", "Paid from", "Paid until")
WHO = "paid load"


def _date(value) -> date | None:
    return None if pd.isna(value) or not str(value).strip() else date.fromisoformat(str(value).strip())


def plan(sheet: pd.DataFrame, today: date) -> dict[int, dict]:
    """The paid fields for each listed client. Raises ValueError on a repeated ID or a value that isn't valid."""
    ids = sheet["Jobiqo ID"].astype(int)
    repeated = sorted(set(ids[ids.duplicated()]))
    if repeated:
        raise ValueError(f"Jobiqo IDs listed more than once: {repeated}")
    paid = {}
    for jid, r in zip(ids, sheet.itertuples(index=False)):
        row = dict(zip(sheet.columns, r))
        basis = None if pd.isna(row["Paid basis"]) else str(row["Paid basis"]).strip().lower() or None
        until = _date(row["Paid until"])
        paid[int(jid)] = {"tier": "organic" if until and until < today else "paid", "paid_basis": basis,
                          "paid_from": _date(row["Paid from"]), "paid_until": until}
    return paid


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--file", required=True)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    dataset = config.LIVE_DATASET if args.live else config.DEV_DATASET

    sheet = pd.read_csv(args.file, dtype=str)
    missing = sorted(set(COLUMNS) - set(sheet.columns))
    if missing:
        sys.exit(f"The file has no {missing} column. Nothing changed.")
    paid = plan(sheet, datetime.now(ZoneInfo("Europe/London")).date())
    cl = bq.client()
    current = bq.read(cl, f"""SELECT l.jobiqo_org_id, l.jobiqo_org_name, l.status, IFNULL(d.tier, '(not set)') AS tier
FROM `{config.ds(dataset)}.client_list` AS l
LEFT JOIN `{config.ds(dataset)}.client_details` AS d USING (jobiqo_org_id)""").set_index("jobiqo_org_id")

    unknown = sorted(set(paid) - set(current.index))
    new_tier = current["tier"].replace("paid", "organic")          # not listed: a paid client's contract has ended
    new_tier.loc[[i for i in paid if i in current.index]] = [paid[i]["tier"] for i in paid if i in current.index]
    turns = current[current["tier"] != new_tier]
    print(f"{dataset}: {len(paid):,} clients listed, {len(current):,} in the registry")
    print(f"Tier after the load: {new_tier.value_counts().to_dict()}")
    print(f"Clients whose tier changes: {len(turns):,} "
          f"({(new_tier[turns.index] == 'paid').sum():,} to paid, {(new_tier[turns.index] == 'organic').sum():,}"
          " to organic)")
    for title, items in (
            ("Listed, contract already ended (organic, dates kept)",
             [f"{i} {current.at[i, 'jobiqo_org_name']}: until {p['paid_until']}"
              for i, p in paid.items() if p["tier"] == "organic" and i in current.index]),
            ("Listed with no dates (paid)",
             [f"{i} {current.at[i, 'jobiqo_org_name']}" for i, p in paid.items()
              if p["tier"] == "paid" and not p["paid_until"] and i in current.index]),
            ("Paid but not active in the registry",
             [f"{i} {current.at[i, 'jobiqo_org_name']} ({current.at[i, 'status']})" for i, p in paid.items()
              if p["tier"] == "paid" and i in current.index and current.at[i, "status"] != "active"]),
            ("Not in the registry", [str(i) for i in unknown])):
        print(f"\n{title}: {len(items)}")
        for item in items:
            print(f"  {item}")
    if unknown:
        sys.exit("\nSome Jobiqo IDs are not in the registry: fix the file. Nothing changed.")
    if not args.apply:
        print("\nNothing changed: rerun with --apply to save.")
        return
    writes.set_paid(cl, dataset, WHO, paid)
    counts = bq.read(cl, f"SELECT tier, COUNT(*) AS n FROM `{config.ds(dataset)}.master_client_list` GROUP BY tier")
    tiers = {t: int(n) for t, n in zip(counts["tier"], counts["n"])}
    print(f"\nSaved. Tiers in {dataset}: {tiers}")


if __name__ == "__main__":
    main()
