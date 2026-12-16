"""Edit: every field of a client (Jobiqo record, organisation, paid, HQ address), its status and what a merged
client became, its Jobiqo ID; and a mapping row (change, move or retire)."""
from __future__ import annotations

import pandas as pd
import streamlit as st

from registry import config, writes
from registry.checks import Finding, check_details, check_mapping, parse_jobiqo_id
from registry.names import name_key
from views import data, form_parts

FORM = "edit_"
CLIENT_HISTORY = ("client_list", "client_details", "client_successors")
DETAIL_LABELS = {f: data.LABELS[f] for f in config.DETAIL_FIELDS}


def page() -> None:
    st.title("Edit")
    what = st.radio("Edit a", ["Client", "Mapping row"], horizontal=True, key=FORM + "what")
    if what == "Client":
        edit_client()
    else:
        edit_mapping()


def _value(row: dict | pd.Series, field: str):
    """A stored value as the form uses it: None for blank, a date for the paid dates."""
    value = row.get(field) if row is not None else None
    if value is None or (not isinstance(value, str) and pd.isna(value)):
        return None
    return pd.Timestamp(value).date() if field in config.DATE_FIELDS else value


def edit_client() -> None:
    clients, mapping = data.table("client_list"), data.table("client_mapping")
    k = data.form_key(FORM + "client_")
    labels = {int(i): f"{n} ({i})" + (f" [{data.status_label(s)}]" if s in config.GONE_STATUSES else "")
              for i, n, s in zip(clients["jobiqo_org_id"], clients["jobiqo_org_name"], clients["status"])}
    labels = dict(sorted(labels.items(), key=lambda kv: kv[1].lower()))
    jobiqo_org_id = st.selectbox("Client", list(labels), index=None, format_func=labels.get,
                                 placeholder="Type to search", key=k + "pick")
    if jobiqo_org_id is None:
        return
    row = clients[clients["jobiqo_org_id"] == jobiqo_org_id].iloc[0]
    found = data.table("client_details")
    found = found[found["jobiqo_org_id"] == jobiqo_org_id]
    stored = found.iloc[0] if len(found) else None
    form_parts.jobiqo_link(jobiqo_org_id)
    k = f"{k}{jobiqo_org_id}_"

    st.subheader("Client")
    name = st.text_input("Name on Jobiqo", value=row["jobiqo_org_name"], key=k + "name").strip()
    left, right = st.columns(2)
    current_boards = [b for b in config.JOB_BOARDS if b in str(row["job_boards"] or "").split(",")]
    boards = left.multiselect("Job boards", config.JOB_BOARDS, default=current_boards, key=k + "boards")
    feeds = sorted(data.table("output_feeds")["output_feed"], key=str.lower)
    feed_now = row["output_feed"] if pd.notna(row["output_feed"]) else None
    with right:
        output_feed = form_parts.list_choice("Output feed", feeds, feed_now, k + "feed",
                                             help="Where this client's vacancies are meant to go.")

    before = {f: _value(stored, f) for f in config.DETAIL_FIELDS}
    before["tier"] = before["tier"] or "organic"            # no tier means organic (as the views show it)
    after = details_form(before, k)

    job_boards = ",".join(b for b in config.JOB_BOARDS if b in boards)
    changed = form_parts.changes(
        {"name": row["jobiqo_org_name"], "job boards": row["job_boards"], "output feed": feed_now}
        | {DETAIL_LABELS[f]: v for f, v in before.items()},
        {"name": name, "job boards": job_boards, "output feed": output_feed}
        | {DETAIL_LABELS[f]: v for f, v in after.items()})
    findings = []
    if not name:
        findings.append(Finding("block", "Enter the organisation's name as it is on Jobiqo."))
    same = clients[(clients["name_key"] == name_key(name)) & (clients["jobiqo_org_id"] != jobiqo_org_id)]
    if len(same):
        findings.append(Finding("block", f"'{same.iloc[0]['jobiqo_org_name']}' (ID "
                                         f"{same.iloc[0]['jobiqo_org_id']}) already has this name."))
    if not boards:
        findings.append(Finding("block", "Choose jobsgopublic, lgjobs or both."))
    findings += check_details(before, after, {f: data.list_values(f) for f in config.EDITABLE_LISTS})
    if changed:
        st.caption("Changes: " + "; ".join(changed))
    ok = form_parts.show_findings(findings, k + "confirm")

    if st.button("Save changes", type="primary", disabled=not (ok and changed)):
        details = after if after != before else None        # no empty details row for a client that has none
        data.save(lambda: writes.update_client(data.client(), data.dataset(), data.user(), jobiqo_org_id, name,
                                               job_boards, output_feed, details=details),
                  f"Saved {name} ({jobiqo_org_id}): " + "; ".join(changed), form=FORM + "client_")
    st.divider()
    status_section(row, clients, mapping, k)
    st.divider()
    change_id_section(row, clients, k)
    form_parts.show_history(CLIENT_HISTORY, jobiqo_org_id)


def details_form(before: dict, k: str) -> dict:
    """The Organisation, Paid and HQ address parts of the client form; returns every detail field's new value."""
    lists = {f: data.list_values(f) for f in config.EDITABLE_LISTS}
    after: dict = {}

    st.subheader("Organisation")
    a, b = st.columns(2)
    with a:
        after["government_code"] = form_parts.text_value(
            "Government code", before["government_code"], k + "gov",
            help="A council's ONS code (E07000123), or a register ID for anyone else, such as URN: 146368 or "
                 "CHC: 1128267 (the prefixes are on How it works). Separate several with '; '. Helps find "
                 "duplicates and check the organisation still exists.")
        after["client_type"] = form_parts.list_choice("Client type", lists["client_type"], before["client_type"],
                                                      k + "type", help="Add types on the Lists page.")
        after["council_tier"] = form_parts.list_choice("Council tier", config.COUNCIL_TIERS,
                                                       before["council_tier"], k + "council_tier")
    with b:
        after["ats_platform"] = form_parts.list_choice("ATS platform", lists["ats_platform"], before["ats_platform"],
                                                       k + "ats", help="Add platforms on the Lists page.")
        after["careers_url"] = form_parts.text_value(
            "Careers URL", before["careers_url"], k + "careers",
            help="The client's own jobs page, however its jobs reach us. Essential for scrapes.")

    st.subheader("Paid")
    a, b, c, d = st.columns(4)
    with a:
        after["tier"] = st.selectbox("Tier", config.TIERS, index=config.TIERS.index(before["tier"] or "organic"),
                                     key=k + "tier", help="Decides the feed post-processing for its jobs.")
    with b:
        after["paid_basis"] = form_parts.list_choice(
            "Paid basis", config.PAID_BASES, before["paid_basis"], k + "basis",
            help="organisation: all its jobs are paid for. advert: it pays per advert.")
    after["paid_from"] = c.date_input("Paid from", value=before["paid_from"], key=k + "from", format="DD/MM/YYYY")
    after["paid_until"] = d.date_input("Paid until", value=before["paid_until"], key=k + "until",
                                       format="DD/MM/YYYY")

    st.subheader("HQ address")
    a, b = st.columns(2)
    with a:
        after["hq_street"] = form_parts.text_value("Street", before["hq_street"], k + "street")
        after["hq_city"] = form_parts.text_value("City", before["hq_city"], k + "city")
        after["hq_county"] = form_parts.text_value("County", before["hq_county"], k + "county")
        after["hq_postcode"] = form_parts.text_value("Postcode", before["hq_postcode"], k + "postcode")
    with b:
        after["hq_region"] = form_parts.list_choice("Region", config.HQ_REGIONS, before["hq_region"], k + "region")
        after["hq_country"] = form_parts.list_choice(
            "Country", config.HQ_COUNTRIES, before["hq_country"], k + "country",
            help="The UK nation for UK clients (England, Scotland, Wales, Northern Ireland).")
        after["hq_website"] = form_parts.text_value("Website", before["hq_website"], k + "website")
    return {f: after[f] for f in config.DETAIL_FIELDS}


def status_section(row: pd.Series, clients: pd.DataFrame, mapping: pd.DataFrame, k: str) -> None:
    """The client's status and, for a merged client, what it became; saved on their own. A merged or dissolved
    client's active mapping rows can be moved to its successor or retired in one go."""
    jobiqo_org_id = int(row["jobiqo_org_id"])
    st.subheader("Status")
    since = row["status_since"] if pd.notna(row.get("status_since")) else row["created_at"]
    st.caption(f"{data.status_label(row['status'])} since {pd.Timestamp(since):%-d %b %Y}")
    statuses = list(config.CLIENT_STATUSES)
    status = st.selectbox("Status", statuses, index=statuses.index(row["status"]) if row["status"] in statuses
                          else None, format_func=data.status_label, key=k + "status",
                          label_visibility="collapsed")

    links = data.table("client_successors")
    links = links[links["jobiqo_org_id"] == jobiqo_org_id]
    now = {"successors": sorted(int(i) for i in links["successor_id"]),
           "change_type": links["change_type"].iloc[0] if len(links) else "merged",
           "effective_date": _value(links.iloc[0], "effective_date") if len(links) else None,
           "note": _value(links.iloc[0], "note") if len(links) else None}
    new = {"successors": [], "change_type": "merged", "effective_date": None, "note": None}
    if status == "merged":
        candidates = clients[(clients["jobiqo_org_id"] != jobiqo_org_id)
                             & ~clients["status"].isin(config.GONE_STATUSES)]
        labels = form_parts.client_labels(candidates)
        a, b = st.columns([3, 2])
        new["successors"] = sorted(a.multiselect(
            "What it became", list(labels), default=[i for i in now["successors"] if i in labels],
            format_func=labels.get, placeholder="Type to search", key=k + "successors",
            help="One client, or more for a split (one council into two)."))
        types = list(config.CHANGE_TYPES)
        new["change_type"] = b.radio("Why", types, index=types.index(now["change_type"]),
                                     format_func=config.CHANGE_TYPES.get, horizontal=True, key=k + "change_type")
        a, b = st.columns([1, 4])
        new["effective_date"] = a.date_input("From", value=now["effective_date"], key=k + "effective",
                                             format="DD/MM/YYYY")
        with b:
            new["note"] = form_parts.text_value("Note", now["note"], k + "note",
                                                placeholder="Why it changed, for example the reorganisation")
    unchanged = status == row["status"] and (status != "merged" or new == now)
    if status == "merged" and not new["successors"]:
        st.error("Choose the client or clients it became.")
    if st.button("Save status", disabled=status is None or unchanged or (status == "merged" and not new["successors"])):
        data.save(lambda: writes.set_client_status(data.client(), data.dataset(), data.user(), jobiqo_org_id,
                                                   status, **new),
                  f"{row['jobiqo_org_name']} ({jobiqo_org_id}) is now {data.status_label(status)}",
                  form=FORM + "client_")

    active = mapping[(mapping["jobiqo_org_id"] == jobiqo_org_id) & (mapping["status"] == "active")]
    if row["status"] in config.GONE_STATUSES and len(active):
        st.warning(f"{len(active)} active mapping row(s) still send jobs to this {data.status_label(row['status'])}"
                   " client. Move them to the client that now has the jobs, or retire them.")
        a, b = st.columns(2)
        if row["status"] == "merged" and len(now["successors"]) == 1:
            to = now["successors"][0]
            to_name = clients.loc[clients["jobiqo_org_id"] == to, "jobiqo_org_name"].iloc[0]
            if a.button(f"Move all to {to_name} ({to})", type="primary"):
                data.save(lambda: writes.move_active_mappings(data.client(), data.dataset(), data.user(),
                                                              jobiqo_org_id, to),
                          f"Moved {len(active)} mapping row(s) to {to_name}", form=FORM + "client_")
        elif row["status"] == "merged":
            a.caption("It became more than one client: move each row on Edit → Mapping row.")
        if b.button("Retire all", help="These ways in are no longer used. Their Client_IDs become free again."):
            data.save(lambda: writes.retire_active_mappings(data.client(), data.dataset(), data.user(),
                                                            jobiqo_org_id),
                      f"Retired {len(active)} mapping row(s) of {row['jobiqo_org_name']}", form=FORM + "client_")


def change_id_section(row: pd.Series, clients: pd.DataFrame, k: str) -> None:
    """Correct a Jobiqo ID typed wrongly. Everything attached to the client moves with it."""
    jobiqo_org_id = int(row["jobiqo_org_id"])
    with st.expander("Change Jobiqo ID"):
        st.warning("Only to correct a wrong ID. The client's details, mapping rows, not-duplicate marks and "
                   "successor links all move to the new ID, so jobs will go to that Jobiqo organisation.")
        new_id = parse_jobiqo_id(st.text_input("New Jobiqo ID (or paste its Jobiqo link)", key=k + "new_id"))
        findings = []
        if new_id is not None:
            form_parts.jobiqo_link(new_id)
            taken = clients[clients["jobiqo_org_id"] == new_id]
            if new_id == jobiqo_org_id:
                findings.append(Finding("block", "That is the client's current ID."))
            elif len(taken):
                findings.append(Finding("block", f"Jobiqo ID {new_id} is already in the client list as "
                                                 f"'{taken.iloc[0]['jobiqo_org_name']}'."))
        ok = form_parts.show_findings(findings, k + "id_confirm")
        sure = st.checkbox("I've opened the new ID on Jobiqo and it is this organisation", key=k + "id_sure")
        if st.button("Change Jobiqo ID", disabled=not (new_id and ok and sure)):
            data.save(lambda: writes.change_jobiqo_id(data.client(), data.dataset(), data.user(), jobiqo_org_id,
                                                      new_id),
                      f"{row['jobiqo_org_name']}: Jobiqo ID {jobiqo_org_id} → {new_id}", form=FORM + "client_")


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
    form_parts.show_history(("client_mapping",), mapping_id)
