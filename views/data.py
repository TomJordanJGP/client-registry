"""Cached reads for the pages, and what every page needs to know about the user."""
from __future__ import annotations

import pandas as pd
import streamlit as st

from registry import bq, config

# Readable column headings, shared by every page that shows registry data.
LABELS = {
    "jobiqo_org_id": "Jobiqo ID",
    "jobiqo_org_name": "Jobiqo name",
    "job_boards": "Job boards",
    "output_feed": "Output feed",
    "status": "Status",
    "government_code": "Government code",
    "client_type": "Client type",
    "nation": "Nation",
    "council_tier": "Council tier",
    "ats_platform": "ATS platform",
    "careers_url": "Careers URL",
    "paid_feed": "Paid feed",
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
    "client_id": "Client_ID",
    "client_org_name": "Name the source uses",
    "capture_method": "Capture method",
    "jobiqo": "Jobiqo",
}


@st.cache_resource
def client():
    return bq.client(st.secrets["gcp_service_account"])


def dataset() -> str:
    return config.dataset()


@st.cache_data(ttl=300, show_spinner=False)
def table(name: str) -> pd.DataFrame:
    """A view or table from the registry dataset (name from code only). Cleared after every save."""
    return bq.read(client(), f"SELECT * FROM `{config.ds(dataset())}.{name}`")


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


def after_save(message: str) -> None:
    st.cache_data.clear()
    st.session_state["flash"] = message
    st.rerun()
