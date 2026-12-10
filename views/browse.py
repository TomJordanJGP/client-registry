"""The read-only Client list and Client mapping pages, and the table tools other pages reuse."""
from __future__ import annotations

import pandas as pd
import streamlit as st

from registry import config
from views import data


def search_rows(df: pd.DataFrame, text: str) -> pd.DataFrame:
    """Rows where any column contains `text`, ignoring case. Plain text, never a pattern."""
    text = (text or "").strip()
    if not text or df.empty:
        return df
    joined = df.astype("string").fillna("").agg(" | ".join, axis=1)
    return df[joined.str.contains(text, case=False, regex=False)]


def with_jobiqo_link(df: pd.DataFrame) -> pd.DataFrame:
    """Add a 'jobiqo' column linking each row's organisation in Jobiqo's back end (blank when pending)."""
    out = df.copy()
    links = [data.jobiqo_url(i) if pd.notna(i) else None for i in out["jobiqo_org_id"]]
    after = "jobiqo_org_name" if "jobiqo_org_name" in out.columns else "jobiqo_org_id"
    out.insert(out.columns.get_loc(after) + 1, "jobiqo", links)
    return out


def column_config(columns, labels: dict | None = None) -> dict:
    """Readable headings, links shown as links, and IDs shown without thousands separators."""
    labels = labels or data.LABELS
    out = {c: labels.get(c, c) for c in columns}
    out["jobiqo"] = st.column_config.LinkColumn(labels["jobiqo"], display_text="Open")
    for c in ("careers_url", "hq_website"):
        out[c] = st.column_config.LinkColumn(labels[c])
    for c in ("jobiqo_org_id", "mapping_rows"):
        out[c] = st.column_config.NumberColumn(labels[c], format="%d")
    out["status_since"] = st.column_config.DatetimeColumn(labels["status_since"], format="D MMM YYYY")
    return {c: v for c, v in out.items() if c in columns}


def show(df: pd.DataFrame, key: str, file_name: str, labels: dict | None = None) -> None:
    """Search box, row count, the table, and a CSV download of the rows shown."""
    found = search_rows(df, st.text_input("Search", key=f"{key}_search", placeholder="Any name, ID or value"))
    st.caption(f"{len(found):,} of {len(df):,} rows")
    shown = with_jobiqo_link(found) if "jobiqo_org_id" in found.columns else found
    st.dataframe(shown, hide_index=True, width="stretch", height=600,
                 column_config=column_config(shown.columns, labels))
    st.download_button("Download CSV", found.to_csv(index=False).encode("utf-8"), file_name=file_name,
                       mime="text/csv", key=f"{key}_download")


def client_list() -> None:
    st.title("Client list")
    df = data.table("master_client_list").sort_values("jobiqo_org_name", key=lambda s: s.str.lower())
    statuses = st.multiselect("Status", list(config.CLIENT_STATUSES), format_func=data.status_label,
                              placeholder="All statuses", key="clients_status")
    if statuses:
        df = df[df["status"].isin(statuses)]
    show(data.with_status_labels(df), "clients", "client_list.csv")


def client_mapping() -> None:
    st.title("Client mapping")
    df = data.table("master_client_mapping").sort_values("client_org_name", key=lambda s: s.str.lower())
    df["capture_method"] = df["capture_method"].fillna("(none)")
    left, right = st.columns(2)
    methods = left.multiselect("Capture method", sorted(df["capture_method"].unique(), key=str.lower),
                               placeholder="All capture methods", key="mapping_methods")
    statuses = right.multiselect("Status", ["active", "pending", "retired"], default=["active", "pending"],
                                 key="mapping_status")
    if methods:
        df = df[df["capture_method"].isin(methods)]
    if statuses:
        df = df[df["status"].isin(statuses)]
    show(data.with_status_labels(df.drop(columns="mapping_id"), "client_status"), "mapping", "client_mapping.csv",
         labels={**data.LABELS, "status": "Mapping status", "client_status": "Client status"})
