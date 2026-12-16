"""Thin BigQuery helpers. All SQL takes user values as query parameters only."""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import date
from pathlib import Path

import pandas as pd
from google.cloud import bigquery
from google.oauth2 import service_account

from . import config

SQL_DIR = Path(__file__).resolve().parent.parent / "sql"


def client(info: Mapping | None = None) -> bigquery.Client:
    """A client from a service-account dict (the app), or default credentials (scripts, tests)."""
    creds = service_account.Credentials.from_service_account_info(dict(info)) if info else None
    return bigquery.Client(project=config.PROJECT, location=config.LOCATION, credentials=creds)


def render(sql: str, dataset: str, **lists: Iterable[str]) -> str:
    """Put the dataset, and any fixed lists from config, into a SQL template."""
    sql = sql.replace("{ds}", config.ds(dataset))
    for name, values in lists.items():
        quoted = ", ".join("'" + v.replace("'", "\\'") + "'" for v in values)
        sql = sql.replace("{" + name + "}", quoted)
    return sql


def run(cl: bigquery.Client, sql: str, params: Iterable = ()) -> None:
    cl.query(sql, job_config=bigquery.QueryJobConfig(query_parameters=list(params))).result()


def read(cl: bigquery.Client, sql: str, params: Iterable = ()) -> pd.DataFrame:
    job = cl.query(sql, job_config=bigquery.QueryJobConfig(query_parameters=list(params)))
    return job.to_dataframe()


def S(name: str, value: str | None) -> bigquery.ScalarQueryParameter:
    return bigquery.ScalarQueryParameter(name, "STRING", value)


def I(name: str, value: int | None) -> bigquery.ScalarQueryParameter:  # noqa: E743
    return bigquery.ScalarQueryParameter(name, "INT64", value)


def D(name: str, value: date | None) -> bigquery.ScalarQueryParameter:
    return bigquery.ScalarQueryParameter(name, "DATE", value)


def A(name: str, values: Iterable[str]) -> bigquery.ArrayQueryParameter:
    return bigquery.ArrayQueryParameter(name, "STRING", list(values))


def IA(name: str, values: Iterable[int]) -> bigquery.ArrayQueryParameter:
    return bigquery.ArrayQueryParameter(name, "INT64", [int(v) for v in values])


def load_frame(cl: bigquery.Client, dataset: str, table: str, df: pd.DataFrame, replace: bool) -> None:
    """Load a DataFrame into an existing table, using the table's own schema."""
    ref = f"{config.ds(dataset)}.{table}"
    schema = cl.get_table(ref).schema
    job = cl.load_table_from_dataframe(
        df[[f.name for f in schema]], ref,
        job_config=bigquery.LoadJobConfig(
            schema=schema, write_disposition="WRITE_TRUNCATE" if replace else "WRITE_APPEND"))
    job.result()


def count(cl: bigquery.Client, dataset: str, table: str) -> int:
    return int(read(cl, f"SELECT COUNT(*) AS n FROM `{config.ds(dataset)}.{table}`")["n"][0])
