"""Edit: rename a client, change its job boards, output feed or status; change, move or retire a mapping row."""
from __future__ import annotations

import pandas as pd
import streamlit as st

from registry import config, writes
from registry.checks import Finding, check_mapping
from registry.names import name_key
from views import data, form_parts

FORM = "edit_"


def page() -> None:
    st.title("Edit")
    what = st.radio("Edit a", ["Client", "Mapping row"], horizontal=True, key=FORM + "what")
    if what == "Client":
        edit_client()
    else:
        edit_mapping()


def edit_client() -> None:
    clients, mapping = data.table("client_list"), data.table("client_mapping")
    k = data.form_key(FORM + "client_")
    ordered = clients.sort_values("jobiqo_org_name", key=lambda s: s.str.lower())
    labels = {int(i): f"{n} ({i})" + (f" [{data.status_label(s)}]" if s in config.GONE_STATUSES else "")
              for i, n, s in zip(ordered["jobiqo_org_id"], ordered["jobiqo_org_name"], ordered["status"])}
    jobiqo_org_id = st.selectbox("Client", list(labels), index=None, format_func=labels.get,
                                 placeholder="Type to search", key=k + "pick")
    if jobiqo_org_id is None:
        return
    row = clients[clients["jobiqo_org_id"] == jobiqo_org_id].iloc[0]
    form_parts.jobiqo_link(jobiqo_org_id)
    k = f"{k}{jobiqo_org_id}_"

    name = st.text_input("Name on Jobiqo", value=row["jobiqo_org_name"], key=k + "name").strip()
    current_boards = [b for b in config.JOB_BOARDS if b in str(row["job_boards"] or "").split(",")]
    boards = st.multiselect("Job boards", config.JOB_BOARDS, default=current_boards, key=k + "boards")
    feeds = sorted(data.table("output_feeds")["output_feed"], key=str.lower)
    feed_now = row["output_feed"] if pd.notna(row["output_feed"]) else None
    output_feed = st.selectbox("Output feed", feeds, index=feeds.index(feed_now) if feed_now in feeds else None,
                               placeholder="None", key=k + "feed")

    job_boards = ",".join(b for b in config.JOB_BOARDS if b in boards)
    changed = form_parts.changes(
        {"name": row["jobiqo_org_name"], "job boards": row["job_boards"], "output feed": feed_now},
        {"name": name, "job boards": job_boards, "output feed": output_feed})
    findings = []
    if not name:
        findings.append(Finding("block", "Enter the organisation's name as it is on Jobiqo."))
    same = clients[(clients["name_key"] == name_key(name)) & (clients["jobiqo_org_id"] != jobiqo_org_id)]
    if len(same):
        findings.append(Finding("block", f"'{same.iloc[0]['jobiqo_org_name']}' (ID "
                                         f"{same.iloc[0]['jobiqo_org_id']}) already has this name."))
    if not boards:
        findings.append(Finding("block", "Choose jobsgopublic, lgjobs or both."))
    if changed:
        st.caption("Changes: " + "; ".join(changed))
    ok = form_parts.show_findings(findings, k + "confirm")

    if st.button("Save changes", type="primary", disabled=not (ok and changed)):
        data.save(lambda: writes.update_client(data.client(), data.dataset(), data.user(), jobiqo_org_id, name,
                                               job_boards, output_feed),
                  f"Saved {name} ({jobiqo_org_id}): " + "; ".join(changed), form=FORM + "client_")
    status_section(row, mapping, k)
    form_parts.show_history("client_list", jobiqo_org_id)


def status_section(row: pd.Series, mapping: pd.DataFrame, k: str) -> None:
    """The client's status, saved on its own (a status change is not an edit of its details)."""
    jobiqo_org_id = int(row["jobiqo_org_id"])
    st.subheader("Status")
    since = row["status_since"] if pd.notna(row.get("status_since")) else row["created_at"]
    st.caption(f"{data.status_label(row['status'])} since {pd.Timestamp(since):%-d %b %Y}")
    statuses = list(config.CLIENT_STATUSES)
    left, right = st.columns([2, 3])
    status = left.selectbox("Status", statuses, index=statuses.index(row["status"]) if row["status"] in statuses
                            else None, format_func=data.status_label, key=k + "status",
                            label_visibility="collapsed")
    active_rows = int(((mapping["jobiqo_org_id"] == jobiqo_org_id) & (mapping["status"] == "active")).sum())
    if status in config.GONE_STATUSES and active_rows:
        right.warning(f"{active_rows} active mapping row(s) point to this client. They will be listed on Problems "
                      "until they are moved to the client that now has the jobs, or retired.")
    if left.button("Save status", disabled=status in (None, row["status"])):
        data.save(lambda: writes.set_client_status(data.client(), data.dataset(), data.user(), jobiqo_org_id,
                                                   status),
                  f"{row['jobiqo_org_name']} ({jobiqo_org_id}) is now {data.status_label(status)}",
                  form=FORM + "client_")


def edit_mapping() -> None:
    clients, mapping = data.table("client_list"), data.table("client_mapping")
    k = data.form_key(FORM + "mapping_")
    live = mapping[mapping["status"] != "retired"]
    if st.checkbox("Only rows with no capture method", key=FORM + "no_method"):
        live = live[live["capture_method"].isna()]
    names = dict(zip(clients["jobiqo_org_id"].astype(int), clients["jobiqo_org_name"]))
    live = live.sort_values("client_org_name", key=lambda s: s.str.lower())
    labels = {r.mapping_id: f"{r.client_org_name} · {r.client_id if pd.notna(r.client_id) else 'no Client_ID'}"
                            f" · {r.capture_method if pd.notna(r.capture_method) else 'no capture method'} → "
                            + (f"{names.get(int(r.jobiqo_org_id), '?')} ({int(r.jobiqo_org_id)})"
                               if pd.notna(r.jobiqo_org_id) else "pending")
              for r in live.itertuples()}
    mapping_id = st.selectbox(f"Mapping row ({len(labels):,})", list(labels), index=None, format_func=labels.get,
                              placeholder="Type a Client_ID or name", key=k + "pick")
    if mapping_id is None:
        return
    row = mapping[mapping["mapping_id"] == mapping_id].iloc[0]
    pending = row["status"] == "pending"
    now = {"client_id": row["client_id"] if pd.notna(row["client_id"]) else None,
           "name": row["client_org_name"],
           "method": row["capture_method"] if pd.notna(row["capture_method"]) else None,
           "client": int(row["jobiqo_org_id"]) if pd.notna(row["jobiqo_org_id"]) else None}
    k = f"{k}{mapping_id}_"

    a, b, c = st.columns(3)
    with a:
        name = st.text_input("Name the source uses", value=now["name"], key=k + "name").strip()
    methods = sorted(data.methods(), key=str.lower)
    with b:
        method = st.selectbox("Capture method", methods, placeholder="Choose", key=k + "method",
                              index=methods.index(now["method"]) if now["method"] in methods else None)
    with c:
        client_id = form_parts.client_id_field(method, k + "client_id", current=now["client_id"])
    if pending:
        st.info("This employer is pending. Attach it to a client on the Pending page.")
        jobiqo_org_id = None
    else:
        jobiqo_org_id = form_parts.client_picker("Client (choose another to move this row)", clients,
                                                 k + "client", current=now["client"])

    changed = form_parts.changes(
        {"Client_ID": now["client_id"], "name": now["name"], "capture method": now["method"],
         "client": now["client"]},
        {"Client_ID": client_id, "name": name, "capture method": method, "client": jobiqo_org_id})
    findings = check_mapping(client_id, name, method, mapping, data.methods(), exclude_mapping_id=mapping_id)
    if not pending and jobiqo_org_id is None:
        findings.append(Finding("block", "An active row must point to a client."))
    if gone := form_parts.gone_client(clients, jobiqo_org_id, current=now["client"]):
        findings.append(gone)
    if changed:
        st.caption("Changes: " + "; ".join(changed))
    ok = form_parts.show_findings(findings, k + "confirm")

    left, right = st.columns([1, 4])
    if left.button("Save changes", type="primary", disabled=not (ok and changed)):
        data.save(lambda: writes.update_mapping(data.client(), data.dataset(), data.user(), mapping_id, client_id,
                                                name, method, jobiqo_org_id),
                  f"Saved {name}: " + "; ".join(changed), form=FORM + "mapping_")
    if right.button("Retire row", help="This way in is no longer used. Its Client_ID becomes free again."):
        data.save(lambda: writes.retire_mapping(data.client(), data.dataset(), data.user(), mapping_id),
                  f"Retired the mapping row {now['name']}", form=FORM + "mapping_")
    form_parts.show_history("client_mapping", mapping_id)
