"""Set every client's status from a reviewed spreadsheet (the first status load), in one logged transaction.

The spreadsheet's 'Proposed statuses' tab has a 'Jobiqo ID' and a 'Proposed status' column (the labels shown
in the app, e.g. 'Dormant', 'Dissolved - still posting'). The file is internal: it names real clients.

Usage: venv/bin/python scripts/load_statuses.py --file internal/status_first_load/<file>.xlsx [--live] [--apply]
Without --apply it only reports what would change.
"""
from __future__ import annotations

import argparse
import re
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pandas as pd  # noqa: E402

from registry import bq, config, writes  # noqa: E402

SHEET = "Proposed statuses"
WHO = "status load"


def _plain(label: str) -> str:
    """'Dissolved – still posting', 'dissolved - still posting' -> 'dissolved still posting'."""
    return re.sub(r"[^a-z]+", " ", str(label).lower()).strip()


CODES = {_plain(label): code for code, label in config.CLIENT_STATUSES.items()}


def statuses_from_sheet(df: pd.DataFrame) -> dict[int, str]:
    """{Jobiqo ID: status code}. Refuses blank or repeated IDs and statuses it doesn't know."""
    ids = pd.to_numeric(df["Jobiqo ID"], errors="coerce")
    if ids.isna().any():
        raise ValueError(f"{int(ids.isna().sum())} rows have no Jobiqo ID")
    if ids.duplicated().any():
        raise ValueError(f"Jobiqo IDs repeated: {sorted(ids[ids.duplicated()].astype(int).unique())[:10]}")
    codes = df["Proposed status"].map(lambda s: CODES.get(_plain(s)))
    if codes.isna().any():
        raise ValueError(f"Unknown statuses: {sorted(df['Proposed status'][codes.isna()].astype(str).unique())}")
    return dict(zip(ids.astype(int), codes))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--file", required=True)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    dataset = config.LIVE_DATASET if args.live else config.DEV_DATASET

    wanted = statuses_from_sheet(pd.read_excel(args.file, sheet_name=SHEET))
    cl = bq.client()
    now = bq.read(cl, f"SELECT jobiqo_org_id, status FROM `{config.ds(dataset)}.client_list`")
    current = dict(zip(now["jobiqo_org_id"].astype(int), now["status"]))
    missing = sorted(set(wanted) - set(current))
    if missing:
        sys.exit(f"Not in {dataset}.client_list: {missing[:20]} ({len(missing)} IDs). Nothing changed.")
    left_out = len(set(current) - set(wanted))
    moves = Counter((current[i], s) for i, s in wanted.items() if current[i] != s)
    print(f"{dataset}: {len(wanted):,} clients in the file, {left_out:,} in the registry not in it (unchanged)")
    print("Statuses after the load:", dict(Counter(wanted.values()).most_common()))
    for (old, new), n in sorted(moves.items(), key=lambda kv: -kv[1]):
        print(f"  {old} -> {new}: {n:,}")
    if not args.apply:
        print("Nothing changed: rerun with --apply to save.")
        return
    writes.set_statuses(cl, dataset, WHO, wanted)
    after = bq.read(cl, f"SELECT status, COUNT(*) AS n FROM `{config.ds(dataset)}.client_list` GROUP BY 1")
    print("Saved. client_list now:", dict(zip(after["status"], after["n"])))


if __name__ == "__main__":
    main()
