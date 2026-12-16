"""Create (or bring up to date) a registry dataset: tables, lock row, starting lists (a new dataset only),
views. Safe to rerun.

Usage: venv/bin/python scripts/create_dataset.py [--dataset client_registry_dev]
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from google.cloud import bigquery  # noqa: E402

from registry import bq, config  # noqa: E402


def build(cl: bigquery.Client, dataset: str) -> None:
    ds = bigquery.Dataset(config.ds(dataset))
    ds.location = config.LOCATION
    cl.create_dataset(ds, exists_ok=True)
    bq.run(cl, bq.render((bq.SQL_DIR / "tables.sql").read_text(), dataset))
    bq.run(cl, bq.render(
        "INSERT INTO `{ds}.write_lock` (lock_id) SELECT 1 FROM UNNEST([1]) "
        "WHERE NOT EXISTS (SELECT 1 FROM `{ds}.write_lock`)", dataset))
    methods = config.STARTING_CAPTURE_METHODS
    bq.run(cl, bq.render((bq.SQL_DIR / "seed_lists.sql").read_text(), dataset),
           [bq.A("methods", methods.keys()), bq.A("key_types", methods.values()),
            bq.A("feeds", config.STARTING_OUTPUT_FEEDS)])
    views = bq.SQL_DIR / "views.sql"
    if views.exists():
        sql = (views.read_text().replace("{new_review_days}", str(int(config.NEW_REVIEW_DAYS)))
               .replace("{gov_code_pattern}", config.GOV_CODE_PATTERN))
        bq.run(cl, bq.render(sql, dataset, job_board_values=config.JOB_BOARD_VALUES,
                             gone_statuses=config.GONE_STATUSES, client_statuses=config.CLIENT_STATUSES,
                             tiers=config.TIERS, paid_bases=config.PAID_BASES,
                             council_tiers=config.COUNCIL_TIERS, hq_regions=config.HQ_REGIONS,
                             hq_countries=config.HQ_COUNTRIES))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset", default=config.DEV_DATASET)
    args = parser.parse_args()
    build(bq.client(), args.dataset)
    print(f"{config.ds(args.dataset)} is ready")
