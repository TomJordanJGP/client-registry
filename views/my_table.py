"""Build your own table: tick the fields you want, one row per client or per mapping row."""
from __future__ import annotations

import pandas as pd
import streamlit as st

from registry import config
from views import browse, data

PER = {"client": "Client", "mapping": "Mapping row"}

# The fields offered in each group, in the order they appear in the table. Mapping fields depend on the
# shape: one row per client can only show a client's mapping rows summed up.
GROUPS = {
    "Client fields": {
        shape: ["jobiqo_org_id", "jobiqo_org_name", "job_boards", "output_feed", "status", "status_since"]
        for shape in PER
    },
    "Detail fields": {
        shape: ["government_code", "client_type", "nation", "council_tier", "ats_platform", "careers_url"]
        for shape in PER
    },
    "Paid": {shape: list(config.PAID_FIELDS) for shape in PER},
    "HQ address": {
        shape: ["hq_street", "hq_city", "hq_county", "hq_postcode", "hq_region", "hq_country", "hq_website"]
        for shape in PER
    },
    "Mapping fields": {
        "client": ["capture_methods", "client_ids", "mapping_rows"],
        "mapping": ["client_id", "client_org_name", "capture_method", "mapping_status"],
    },
}
DEFAULT = ["jobiqo_org_id", "jobiqo_org_name", "job_boards", "output_feed", "capture_methods", "capture_method"]
LABELS = {**data.LABELS, "status": "Client status", "mapping_status": "Mapping status"}


def fields(shape: str) -> list[str]:
    return [f for group in GROUPS.values() for f in group[shape]]


def rows(shape: str, include_retired: bool) -> pd.DataFrame:
    """Merged and dissolved clients (one row per client) and retired mapping rows only when asked for."""
    clients = data.table("master_client_list")
    if shape == "client":
        if not include_retired:
            clients = clients[~clients["status"].isin(config.GONE_STATUSES)]
        return data.with_status_labels(clients).sort_values("jobiqo_org_name", key=lambda s: s.str.lower())
    clients = data.with_status_labels(clients)
    mapping = data.table("master_client_mapping")[
        ["mapping_id", "client_id", "client_org_name", "capture_method", "status", "jobiqo_org_id"]
    ].rename(columns={"status": "mapping_status"})
    if not include_retired:
        mapping = mapping[mapping["mapping_status"] != "retired"]
    df = mapping.merge(clients, on="jobiqo_org_id", how="left")
    return df.sort_values("client_org_name", key=lambda s: s.str.lower())


def chosen_at_start() -> list[str]:
    """A bookmarked view (?cols=...) wins, then this session's last choice, then the defaults."""
    if "cols" in st.query_params:
        return [c for c in st.query_params["cols"].split(",") if c]
    return st.session_state.get("my_table_cols", DEFAULT)


def page() -> None:
    st.title("Build your own table")
    start = chosen_at_start()
    per = st.query_params.get("per", st.session_state.get("my_table_per", "client"))
    shape = st.radio("One row per", list(PER), format_func=PER.get, horizontal=True,
                     index=list(PER).index(per) if per in PER else 0, key="my_table_shape")
    include_retired = st.checkbox("Include merged and dissolved clients, and retired mapping rows",
                                  key="my_table_retired")

    ticked = set()
    for column, (group, members) in zip(st.columns(len(GROUPS)), GROUPS.items()):
        column.markdown(f"**{group}**")
        for field in members[shape]:
            if column.checkbox(LABELS[field], value=field in start, key=f"my_table_{shape}_{field}"):
                ticked.add(field)

    # Remember the choice for the session and in the URL, keeping ticks that only exist in the other shape.
    other = [f for f in start if f not in fields(shape)]
    chosen = [f for f in fields(shape) if f in ticked]
    st.session_state["my_table_cols"] = chosen + other
    st.session_state["my_table_per"] = shape
    st.query_params.update({"per": shape, "cols": ",".join(chosen + other)})

    if not chosen:
        st.info("Tick at least one field.")
        return
    browse.show(rows(shape, include_retired)[chosen], "my_table", "my_table.csv", labels=LABELS)
