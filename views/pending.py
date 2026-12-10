"""Pending: employers we know about but haven't set up on Jobiqo. Attach one to a client."""
from __future__ import annotations

import streamlit as st

from registry import writes
from views import data, form_parts

FORM = "pending_"


def page() -> None:
    from views import nav   # imported here: nav imports this module

    st.title("Pending employers")
    clients, mapping = data.table("client_list"), data.table("client_mapping")
    pending = mapping[mapping["status"] == "pending"].sort_values("client_org_name", key=lambda s: s.str.lower())
    st.caption(f"{len(pending):,} employers waiting. Attach one to an existing client here. If its organisation "
               "isn't on Jobiqo yet, create it there, then use New client and choose 'Set up a pending employer'.")
    st.page_link(nav.NEW_CLIENT, label="New client", icon=":material/add:")
    st.dataframe(pending[["client_org_name", "capture_method", "created_at"]], hide_index=True,
                 width="stretch", height=300,
                 column_config={"client_org_name": "Name the source uses", "capture_method": "Capture method",
                                "created_at": st.column_config.DatetimeColumn("Added on", format="D MMM YYYY")})

    k = data.form_key(FORM)
    labels = dict(zip(pending["mapping_id"], [f"{n} ({m})" for n, m in
                                               zip(pending["client_org_name"], pending["capture_method"])]))
    mapping_id = st.selectbox("Pending employer", list(labels), index=None, format_func=labels.get,
                              placeholder="Type to search", key=k + "row")
    if mapping_id is None:
        return
    row = pending[pending["mapping_id"] == mapping_id].iloc[0]
    similar = form_parts.similar_table(row["client_org_name"], clients, mapping, clients_only=True)
    jobiqo_org_id = form_parts.client_picker("Attach to client", clients, f"{k}{mapping_id}_client",
                                             first=[int(i) for i in similar["jobiqo_org_id"]])
    gone = form_parts.gone_client(clients, jobiqo_org_id)
    if gone:
        st.error(gone.message)
    if st.button("Attach", type="primary", disabled=jobiqo_org_id is None or gone is not None):
        data.save(lambda: writes.activate_mapping(data.client(), data.dataset(), data.user(), mapping_id,
                                                  jobiqo_org_id),
                  f"{row['client_org_name']} is now active on {jobiqo_org_id}", form=FORM)
