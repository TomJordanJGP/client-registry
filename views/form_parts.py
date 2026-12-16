"""Form pieces shared by the editor pages: findings, the Client_ID field and the similar-names table."""
from __future__ import annotations

import pandas as pd
import streamlit as st

from registry import config
from registry.checks import Finding, similar_names
from views import data

KEY_TYPE_HELP = {
    "id": "Client_ID is the source's own ID (ATS account, Civil Service code).",
    "name": "No Client_ID: the source is matched on the name it uses.",
    "optional": "Client_ID may be blank: the scraper sets the Jobiqo ID itself.",
}


def client_id_field(method: str | None, key: str, current: str | None = None) -> str | None:
    """The Client_ID input for a capture method: typed for id/optional methods, blank for name-matched ones.
    `current` pre-fills it when editing a row."""
    key_type = data.methods().get(method or "")
    if key_type is None:
        return None
    if key_type == "name":
        st.text_input("Client_ID", value="", placeholder="Blank", disabled=True, key=key + "_blank")
        st.caption(KEY_TYPE_HELP[key_type])
        return None
    label = "Client_ID" if key_type == "id" else "Client_ID (optional)"
    client_id = st.text_input(label, value=current or "", key=key).strip() or None
    st.caption(KEY_TYPE_HELP[key_type])
    return client_id


def show_findings(findings: list[Finding], confirm_key: str) -> bool:
    """Show the findings; True when nothing blocks the save and any 'confirm' finding has been ticked."""
    ok = True
    for f in findings:
        if f.level == "block":
            st.error(f.message)
            ok = False
        elif f.level == "info":
            st.info(f.message)
    confirms = [f for f in findings if f.level == "confirm"]
    for f in confirms:
        st.warning(f.message)
    if confirms and not st.checkbox("I've checked: this is a different organisation", key=confirm_key):
        ok = False
    return ok


def similar_table(name: str, clients: pd.DataFrame, mapping: pd.DataFrame, clients_only: bool = False) -> pd.DataFrame:
    """Show names that look like `name` (pending employers included); returns them."""
    found = similar_names(name, clients, mapping, clients_only=clients_only)
    # Names with every word typed first, clients first within them, so the organisation itself is at the
    # top and a weaker client match (Wigan Council for 'Wirral Council') doesn't jump the closer ones.
    order = pd.DataFrame({"weaker": found["score"] < 100, "not_client": found["where"] != "Client list"})
    found = found.loc[order.sort_values(["weaker", "not_client"], kind="stable").index].reset_index(drop=True)
    if found.empty:
        st.caption(f"No similar names (score {config.SIMILAR_SHOW}+).")
        return found
    if len(found) > config.SIMILAR_MAX_SHOWN:
        st.caption(f"Similar names already in the registry: the first {config.SIMILAR_MAX_SHOWN} of "
                   f"{len(found):,}. Type more of the name to narrow them down.")
    else:
        st.caption(f"Similar names already in the registry ({len(found):,})")
    shown = found.head(config.SIMILAR_MAX_SHOWN)[["name", "where", "jobiqo_org_id", "score"]]
    st.dataframe(shown.style.apply(_highlight_clients, axis=1), hide_index=True, width="stretch",
                 column_config={"name": "Name", "where": "Where",
                                "jobiqo_org_id": st.column_config.NumberColumn("Jobiqo ID", format="%d"),
                                "score": st.column_config.ProgressColumn("Score", min_value=0, max_value=100,
                                                                         format="%d")})
    return found


CLIENT_ROW_COLOUR = "background-color: rgba(28, 131, 225, 0.16)"   # a light blue that also reads on dark


def _highlight_clients(row: pd.Series) -> list[str]:
    return [CLIENT_ROW_COLOUR if row["where"] == "Client list" else ""] * len(row)


def jobiqo_link(jobiqo_org_id: int | None) -> None:
    if jobiqo_org_id is not None:
        st.link_button(f"Open {jobiqo_org_id} in Jobiqo", data.jobiqo_url(jobiqo_org_id),
                       help="Opens Jobiqo in your own browser, so you can check the ID and name.")


def gone_client(clients: pd.DataFrame, jobiqo_org_id: int | None, current: int | None = None) -> Finding | None:
    """A block when a mapping row would newly point to a merged or dissolved client (writes.py refuses it too).
    The row's own `current` client is fine: an existing row can still be edited where it is."""
    if jobiqo_org_id is None or jobiqo_org_id == current:
        return None
    row = clients[clients["jobiqo_org_id"] == jobiqo_org_id]
    if row.empty or row.iloc[0]["status"] not in config.GONE_STATUSES:
        return None
    return Finding("block", f"{row.iloc[0]['jobiqo_org_name']} is {data.status_label(row.iloc[0]['status'])}: "
                            "map the source to the client that now has its jobs.")


def client_labels(clients: pd.DataFrame) -> dict[int, str]:
    """Jobiqo ID -> 'name (ID) · Status' (the status left off for Active ones), in name order."""
    ordered = clients.sort_values("jobiqo_org_name", key=lambda s: s.str.lower())
    return {int(i): f"{n} ({i})" + ("" if s == "active" else f" · {data.status_label(s)}")
            for i, n, s in zip(ordered["jobiqo_org_id"], ordered["jobiqo_org_name"], ordered["status"])}


def list_choice(label: str, options, current, key: str, **kwargs):
    """A choice from a list, with a blank first option. A current value that isn't on the list is still offered
    (marked), so the form never silently drops it; choosing another value is checked against the list."""
    current = None if current is None or (not isinstance(current, str) and pd.isna(current)) else current
    choices = [None, *options] + ([current] if current is not None and current not in options else [])
    return st.selectbox(label, choices, index=choices.index(current), key=key,
                        format_func=lambda v: "—" if v is None else (f"{v} (not on the list)"
                                                                      if v not in options else str(v)), **kwargs)


def text_value(label: str, current, key: str, **kwargs) -> str | None:
    """A text box pre-filled with `current`; blank (or only spaces) comes back as None."""
    current = "" if current is None or (not isinstance(current, str) and pd.isna(current)) else str(current)
    return " ".join(st.text_input(label, value=current, key=key, **kwargs).split()) or None


def client_picker(label: str, clients: pd.DataFrame, key: str, current: int | None = None,
                  first: list[int] | None = None, **kwargs) -> int | None:
    """A searchable choice of every client as 'name (ID) · Status' (the status left off for Active ones).
    `first` puts those IDs at the top. A merged or dissolved client can be chosen, but gone_client() blocks
    saving a new row to it."""
    labels = client_labels(clients)
    ids = list(labels)
    if first:
        top = [i for i in first if i in labels]
        ids = top + [i for i in ids if i not in top]
    index = ids.index(current) if current in labels else None
    return st.selectbox(label, ids, index=index, format_func=labels.get, placeholder="Type to search",
                        key=key, **kwargs)


def show_history(tables: tuple[str, ...], row_key) -> None:
    """The row's last five changes, across `tables`."""
    log = data.history(tables, str(row_key))
    st.caption("Last changes")
    if log.empty:
        st.caption("None yet.")
    else:
        st.dataframe(log, hide_index=True, width="stretch",
                     column_config={"changed_at": st.column_config.DatetimeColumn("When", format="D MMM YYYY, HH:mm"),
                                    "changed_by": "Who", "action": "Change", "before": "Before", "after": "After"})


def changes(before: dict, after: dict) -> list[str]:
    """'field: old -> new' for each value that differs (blank and None count as the same)."""
    def show(v):
        return "(blank)" if v is None or (not isinstance(v, str) and pd.isna(v)) or v == "" else str(v)
    return [f"{field}: {show(before.get(field))} → {show(value)}" for field, value in after.items()
            if show(before.get(field)) != show(value)]
