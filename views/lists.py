"""Lists page (editor): capture methods, output feeds, ATS platforms and client types, and forms to add to them."""
from __future__ import annotations

import streamlit as st

from registry import config, writes
from views import data
from views.form_parts import KEY_TYPE_HELP

FORM = "lists_"
KEY_TYPE_WORDS = {
    "id": "Client_ID is the source's ID",
    "name": "No Client_ID: matched on the name the source sends",
    "optional": "Client_ID may be blank (scrapes)",
}
ADDED = {
    "added_by": st.column_config.TextColumn("Added by"),
    "added_at": st.column_config.DatetimeColumn("Added on", format="D MMM YYYY"),
}


def page() -> None:
    st.title("Lists")
    st.caption("The choices the New client, Add mapping and Edit pages offer.")
    capture_methods()
    st.divider()
    output_feeds()
    for list_name, heading in config.EDITABLE_LISTS.items():
        st.divider()
        list_values(list_name, heading)
    st.caption("Lists only grow in this version: a value can be added but not renamed or removed. Council tiers, "
               "HQ regions and HQ countries are fixed lists, shown on How it works.")


def capture_methods() -> None:
    st.subheader("Capture methods")
    table, add = st.columns([3, 2], gap="large")
    df = data.table("capture_methods").sort_values("capture_method", key=lambda s: s.str.lower())
    df["key_type"] = df["key_type"].map(KEY_TYPE_WORDS)
    table.dataframe(df[["capture_method", "key_type", "added_by", "added_at"]], hide_index=True,
                    width="stretch", column_config={
                        "capture_method": st.column_config.TextColumn("Capture method"),
                        "key_type": st.column_config.TextColumn("Client_ID"), **ADDED})

    k = data.form_key(FORM + "method_")
    with add, st.form(k + "form", border=True):
        st.markdown("**Add a capture method**")
        name = st.text_input("Name", key=k + "name")
        key_type = st.radio("What is its Client_ID?", config.KEY_TYPES, index=None, key=k + "key_type",
                            format_func=lambda t: KEY_TYPE_HELP[t])
        if st.form_submit_button("Add capture method", type="primary"):
            if not name.strip() or key_type is None:
                st.error("Enter a name and choose what its Client_ID is.")
            else:
                data.save(lambda: writes.add_capture_method(data.client(), data.dataset(), data.user(), name,
                                                            key_type),
                          f"Added the capture method {' '.join(name.split())}", form=FORM + "method_")


def output_feeds() -> None:
    st.subheader("Output feeds")
    table, add = st.columns([3, 2], gap="large")
    df = data.table("output_feeds").sort_values("output_feed", key=lambda s: s.str.lower())
    table.dataframe(df[["output_feed", "added_by", "added_at"]], hide_index=True, width="stretch",
                    column_config={"output_feed": st.column_config.TextColumn("Output feed"), **ADDED})

    k = data.form_key(FORM + "feed_")
    with add, st.form(k + "form", border=True):
        st.markdown("**Add an output feed**")
        name = st.text_input("Name", key=k + "name")
        if st.form_submit_button("Add output feed", type="primary"):
            if not name.strip():
                st.error("Enter a name.")
            else:
                data.save(lambda: writes.add_output_feed(data.client(), data.dataset(), data.user(), name),
                          f"Added the output feed {' '.join(name.split())}", form=FORM + "feed_")


def list_values(list_name: str, heading: str) -> None:
    """One of config.EDITABLE_LISTS: its values, how many clients use each, and a form to add one."""
    st.subheader(heading)
    table, add = st.columns([3, 2], gap="large")
    df = data.table("list_values")
    df = df[df["list_name"] == list_name].sort_values("value", key=lambda s: s.str.lower())
    used = data.table("client_details")[list_name].value_counts()
    df = df.assign(clients=df["value"].map(used).fillna(0).astype(int))
    table.dataframe(df[["value", "clients", "added_by", "added_at"]], hide_index=True, width="stretch",
                    column_config={"value": st.column_config.TextColumn(heading[:-1]),
                                   "clients": st.column_config.NumberColumn("Clients"), **ADDED})

    k = data.form_key(FORM + list_name + "_")
    with add, st.form(k + "form", border=True):
        st.markdown(f"**Add to {heading.lower()}**")
        value = st.text_input("Name", key=k + "value")
        if st.form_submit_button("Add", type="primary"):
            if not value.strip():
                st.error("Enter a name.")
            else:
                data.save(lambda: writes.add_list_value(data.client(), data.dataset(), data.user(), list_name, value),
                          f"Added {' '.join(value.split())} to {heading.lower()}", form=FORM + list_name + "_")
