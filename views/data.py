"""Cached reads for the pages, and what every page needs to know about the user."""
from __future__ import annotations

import pandas as pd
import streamlit as st

from registry import bq, config, duplicates

# Readable column headings, shared by every page that shows registry data.
LABELS = {
    "jobiqo_org_id": "Jobiqo ID",
    "jobiqo_org_name": "Jobiqo name",
    "job_boards": "Job boards",
    "output_feed": "Output feed",
    "status": "Status",
    "status_since": "Status since",
    "government_code": "Government code",
    "client_type": "Client type",
    "council_tier": "Council tier",
    "ats_platform": "ATS platform",
    "careers_url": "Careers URL",
    "tier": "Tier",
    "paid_basis": "Paid basis",
    "paid_from": "Paid from",
    "paid_until": "Paid until",
    "hq_street": "HQ street",
    "hq_city": "HQ city",
    "hq_county": "HQ county",
    "hq_postcode": "HQ postcode",
    "hq_region": "HQ region",
    "hq_country": "HQ country",
    "hq_website": "HQ website",
    "capture_methods": "Capture methods",
    "client_ids": "Client_IDs",
    "mapping_rows": "Mapping rows",
    "successors": "Became",
    "client_id": "Client_ID",
    "client_org_name": "Name the source uses",
    "capture_method": "Capture method",
    "jobiqo": "Jobiqo",
}


def status_label(status) -> str:
    """'dissolved_posting' -> 'Dissolved – still posting'; an unknown value is shown as it is."""
    return config.CLIENT_STATUSES.get(status, status)


def with_status_labels(df: pd.DataFrame, column: str = "status") -> pd.DataFrame:
    return df.assign(**{column: df[column].map(status_label)}) if column in df.columns else df


@st.cache_resource
def client():
    return bq.client(st.secrets["gcp_service_account"])


def dataset() -> str:
    return config.dataset()


@st.cache_data(ttl=300, show_spinner=False)
def table(name: str) -> pd.DataFrame:
    """A view or table from the registry dataset (name from code only). Cleared after every save."""
    return bq.read(client(), f"SELECT * FROM `{config.ds(dataset())}.{name}`")


@st.cache_data(ttl=300, show_spinner=False)
def history(tables: tuple[str, ...], row_key: str, limit: int = 5) -> pd.DataFrame:
    """The latest change_log entries for one row, across the given tables. For a client whose Jobiqo ID was
    changed, the entries logged under its old ID are included. Cleared after every save."""
    return bq.read(client(), f"""
        WITH log AS (SELECT * FROM `{config.ds(dataset())}.change_log` WHERE table_name IN UNNEST(@t)),
        keys AS (
          SELECT @k AS k
          UNION DISTINCT
          SELECT JSON_VALUE(before, '$.jobiqo_org_id') FROM log
          WHERE action = 'change id' AND JSON_VALUE(after, '$.jobiqo_org_id') = @k
        )
        SELECT changed_at, changed_by, action, TO_JSON_STRING(before) AS before, TO_JSON_STRING(after) AS after
        FROM log WHERE row_key IN (SELECT k FROM keys)
        ORDER BY changed_at DESC LIMIT {int(limit)}""", [bq.A("t", tables), bq.S("k", row_key)])


@st.cache_data(ttl=300, show_spinner=False)
def possible_duplicates() -> pd.DataFrame:
    """Pairs of active clients that may be one organisation, less those marked as different."""
    return duplicates.find(table("client_list"), table("client_details"), table("not_duplicates"))


def list_values(list_name: str) -> list[str]:
    """The values of one of config.EDITABLE_LISTS, in alphabetical order."""
    df = table("list_values")
    return sorted(df.loc[df["list_name"] == list_name, "value"], key=str.lower)


def methods() -> dict[str, str]:
    """Capture method -> key type, from the capture_methods table."""
    df = table("capture_methods")
    return dict(zip(df["capture_method"], df["key_type"]))


def user() -> str:
    return str(st.user.email).lower()


def is_editor() -> bool:
    return st.session_state.get("role") == "editor"


def jobiqo_url(jobiqo_org_id: int) -> str:
    """Opens the organisation in Jobiqo's back end, in the user's own browser. The app never calls Jobiqo."""
    return st.secrets["jobiqo"]["org_url"].format(id=int(jobiqo_org_id))


def form_key(form: str) -> str:
    """Widget-key prefix for a form. after_save moves it on, so the next run shows an empty form."""
    return f"{form}{st.session_state.get(form + 'version', 0)}_"


def save(action, message: str, form: str | None = None) -> bool:
    """Run a save from writes.py with a spinner. On success refresh the data, show `message` and empty the
    form; on a refused save show the reason and return False."""
    from registry.writes import RuleError

    try:
        with st.spinner("Saving…"):
            action()
    except RuleError as error:
        st.error(str(error))
        return False
    after_save(message, form)
    return True


def after_save(message: str, form: str | None = None) -> None:
    st.cache_data.clear()
    if form:
        st.session_state[form + "version"] = st.session_state.get(form + "version", 0) + 1
    st.session_state["flash"] = message
    st.rerun()
