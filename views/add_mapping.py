"""Add mapping: another way in for an existing client, or a new employer that isn't on Jobiqo yet."""
from __future__ import annotations

import streamlit as st

from registry import writes
from registry.checks import Finding, check_mapping
from views import data, form_parts

FORM = "add_mapping_"


def page() -> None:
    st.title("Add mapping")
    st.caption("Another way a client's jobs reach us, for example a Civil Service code for an ATS client.")
    clients, mapping = data.table("client_list"), data.table("client_mapping")
    k = data.form_key(FORM)

    not_yet = st.checkbox("Not set up on Jobiqo yet (save as a pending employer)", key=k + "pending")
    jobiqo_org_id = None
    if not not_yet:
        jobiqo_org_id = form_parts.client_picker("Client", clients, k + "client")
        if jobiqo_org_id is not None:
            rows = mapping[(mapping["jobiqo_org_id"] == jobiqo_org_id) & (mapping["status"] != "retired")]
            st.caption(f"Its mapping rows now: {len(rows)}")
            if len(rows):
                st.dataframe(rows[["client_id", "client_org_name", "capture_method", "status"]], hide_index=True,
                             column_config={c: data.LABELS.get(c, c) for c in rows.columns})

    a, b, c = st.columns(3)
    with a:
        name = st.text_input("Name the source uses", key=k + "name").strip()
    with b:
        method = st.selectbox("Capture method", sorted(data.methods(), key=str.lower), index=None,
                              placeholder="Choose", key=k + "method")
    with c:
        client_id = form_parts.client_id_field(method, k + "client_id")

    st.divider()
    if not name and method is None:
        st.caption("Fill in the mapping to check and save.")
        st.button("Save", type="primary", disabled=True)
        return
    findings = check_mapping(client_id, name, method, mapping, data.methods())
    if not not_yet and jobiqo_org_id is None:
        findings.append(Finding("block", "Choose the client, or tick 'Not set up on Jobiqo yet'."))
    if not not_yet and (gone := form_parts.gone_client(clients, jobiqo_org_id)):
        findings.append(gone)
    if st.button("Save", type="primary", disabled=not form_parts.show_findings(findings, k + "confirm")):
        where = "as a pending employer" if not_yet else f"to {jobiqo_org_id}"
        data.save(lambda: writes.add_mapping(data.client(), data.dataset(), data.user(), client_id, name,
                                             method, jobiqo_org_id),
                  f"Added {name} ({method}) {where}", form=FORM)
