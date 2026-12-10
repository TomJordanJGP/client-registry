"""New client: the Jobiqo organisation, and in the same save its first mapping row or a pending employer."""
from __future__ import annotations

import pandas as pd
import streamlit as st

from registry import config, writes
from registry.checks import Finding, check_mapping, check_new_client, parse_jobiqo_id
from registry.names import name_key, similar
from views import data, form_parts

FORM = "new_client_"
SAME, PENDING, NONE = "same", "pending", "none"
MAPPING_CHOICES = {SAME: "Add a mapping with the same details",
                   PENDING: "Set up a pending employer",
                   NONE: "No mapping (made on Jobiqo, posted by hand)"}


def pending_by_likeness(mapping: pd.DataFrame, name: str) -> pd.DataFrame:
    """Pending rows, the ones most like `name` first."""
    pending = mapping[mapping["status"] == "pending"].copy()
    if pending.empty:
        return pending.assign(score=pd.Series(dtype=int))
    scores = dict(similar(name_key(name), pending["name_key"].tolist(), cutoff=0, limit=len(pending)))
    pending["score"] = [scores.get(i, 0) for i in range(len(pending))]
    return pending.sort_values(["score", "client_org_name"], ascending=[False, True])


def page() -> None:
    st.title("New client")
    st.caption("Create the organisation on Jobiqo first, then record it here.")
    clients, mapping = data.table("client_list"), data.table("client_mapping")
    k = data.form_key(FORM)

    left, right = st.columns(2)
    with left:
        id_text = st.text_input("Jobiqo ID or link", key=k + "id",
                                help="The organisation's ID, or paste its Jobiqo link.")
        jobiqo_org_id = parse_jobiqo_id(id_text)
        form_parts.jobiqo_link(jobiqo_org_id)
        name = st.text_input("Name on Jobiqo", key=k + "name").strip()
        boards = st.multiselect("Job boards", config.JOB_BOARDS, key=k + "boards")
        feeds = sorted(data.table("output_feeds")["output_feed"], key=str.lower)
        output_feed = st.selectbox("Output feed", feeds, index=None, placeholder="None", key=k + "feed")
    with right:
        if name:
            form_parts.similar_table(name, clients, mapping)

    st.subheader("Mapping")
    choice = st.radio("How this client's jobs reach us", list(MAPPING_CHOICES), format_func=MAPPING_CHOICES.get,
                      key=k + "mapping", label_visibility="collapsed")
    findings: list[Finding] = []
    new_mapping, pending_id = None, None
    if choice == SAME:
        a, b, c = st.columns(3)
        with a:
            source_name = st.text_input("Name the source uses", key=k + "source_name",
                                        placeholder=name or "Same as the name on Jobiqo").strip() or name
        with b:
            method = st.selectbox("Capture method", sorted(data.methods(), key=str.lower), index=None,
                                  placeholder="Choose", key=k + "method")
        with c:
            client_id = form_parts.client_id_field(method, source_name, k + "client_id")
        findings += check_mapping(client_id, source_name, method, mapping, data.methods())
        new_mapping = writes.NewMapping(client_id, source_name, method)
    elif choice == PENDING:
        pending = pending_by_likeness(mapping, name)
        pending_id = st.selectbox(
            "Pending employer", pending["mapping_id"].tolist(), index=None, placeholder="Choose",
            format_func=dict(zip(pending["mapping_id"], [
                f"{r.client_org_name} ({r.capture_method}" + (f", score {r.score})" if name else ")")
                for r in pending.itertuples()])).get,
            key=k + "pending")
        if pending_id is None:
            findings.append(Finding("block", "Choose the pending employer to set up."))

    st.divider()
    if not id_text and not name:
        st.caption("Fill in the Jobiqo ID and name to check and save.")
        st.button("Save", type="primary", disabled=True)
        return
    findings = check_new_client(jobiqo_org_id, name, clients, mapping) + findings
    if not boards:
        findings.append(Finding("block", "Choose jobsgopublic, lgjobs or both."))
    ok = form_parts.show_findings(findings, k + "confirm")
    if st.button("Save", type="primary", disabled=not ok):
        job_boards = ",".join(b for b in config.JOB_BOARDS if b in boards)
        data.save(lambda: writes.add_client(
            data.client(), data.dataset(), data.user(), jobiqo_org_id, name, job_boards, output_feed,
            mapping=new_mapping if choice == SAME else None,
            pending_mapping_id=pending_id if choice == PENDING else None),
            f"Added {name} (ID {jobiqo_org_id})", form=FORM)
