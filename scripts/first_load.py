"""Load the registry from the old workbook.

Dev (default): replaces the dev tables, then prints counts and the Problems view.
Live (--live): only into EMPTY live tables, after Tom has approved the dev report.
Run scripts/create_dataset.py for the dataset first.

Usage:
  venv/bin/python scripts/first_load.py --workbook PATH [--hq PATH_TO_HQ_CSV] [--live]
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pandas as pd  # noqa: E402

from registry import bq, config, firstload  # noqa: E402
from registry.bq import I, S  # noqa: E402

WHO = "first load"
OUT = Path(__file__).resolve().parent.parent / "internal" / "first_load"


def stamp(df: pd.DataFrame, created: bool) -> pd.DataFrame:
    now = pd.Timestamp.now(tz="UTC")
    out = df.assign(updated_at=now, updated_by=WHO)
    return out.assign(created_at=now, created_by=WHO) if created else out


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--workbook", required=True)
    parser.add_argument("--hq", help="the HQ address sheet downloaded as CSV")
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args()
    dataset = config.LIVE_DATASET if args.live else config.DEV_DATASET

    book = pd.read_excel(args.workbook, sheet_name=list(firstload.SHEETS), dtype=str)
    hq = pd.read_csv(args.hq, dtype=str) if args.hq else None
    load = firstload.build(book, hq)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "report.txt").write_text("\n".join(load.report) + "\n")
    print("\n".join(load.report[:4]), f"\nFull report: {OUT / 'report.txt'}")

    cl = bq.client()
    clients = stamp(load.clients, True)
    tables = {"client_list": clients.assign(status_since=clients["created_at"]),
              "client_mapping": stamp(load.mapping, True),
              "client_details": stamp(load.details, False)}
    if args.live and any(bq.count(cl, dataset, t) for t in tables):
        sys.exit("Live tables are not empty: refusing to load.")
    for table, df in tables.items():
        bq.load_frame(cl, dataset, table, df, replace=not args.live)
        bq.run(cl, bq.render(
            "INSERT INTO `{ds}.change_log` (changed_at, changed_by, table_name, row_key, action, after) "
            "VALUES (CURRENT_TIMESTAMP(), @who, @t, 'all', 'first load', "
            "TO_JSON(STRUCT(@row_count AS row_count)))", dataset),
            [S("who", WHO), S("t", table), I("row_count", len(df))])

    for table in tables:
        print(f"{table}: {bq.count(cl, dataset, table)} rows in {config.ds(dataset)}")
    problems = bq.read(cl, f"SELECT * FROM `{config.ds(dataset)}.problems` ORDER BY rule, problem")
    print(f"Problems: {len(problems)}")
    if len(problems):
        print(problems.groupby(["rule", "problem"]).size().to_string())
        problems.to_csv(OUT / "problems.csv", index=False)


if __name__ == "__main__":
    main()
