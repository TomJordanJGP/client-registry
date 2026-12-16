"""Problems page (everyone): rows that break a registry rule, grouped by rule, then clients that may be
duplicates. Editors can mark a pair as different organisations, and undo that mark."""
from __future__ import annotations

import re

import pandas as pd
import streamlit as st

from registry import writes
from views import data

WHERE = {"client_list": "Client list", "client_mapping": "Client mapping", "client_details": "Client details",
         "client_successors": "What a merged client became"}
CLIENT_TABLES = ("client_list", "client_details", "client_successors")


def count() -> int:
    return len(data.table("problems")) + len(data.possible_duplicates())


def page() -> None:
    st.title("Problems")
    rules, pairs = data.table("problems"), data.possible_duplicates()
    if rules.empty and pairs.empty:
        st.success("No problems: every row follows the registry's rules and no clients look like duplicates.")
    else:
        _rule_problems(rules)
        st.divider()
        _possible_duplicates(pairs)
    if data.is_editor():
        _marked_pairs()


def _rule_problems(df: pd.DataFrame) -> None:
    if df.empty:
        st.success("Every row follows the registry's rules.")
        return
    st.caption(f"{len(df):,} rows break a registry rule. Editors fix them on the Edit page; "
               "a row leaves this list as soon as it is fixed.")
    st.download_button("Download CSV", df.to_csv(index=False).encode(), "registry_problems.csv", "text/csv")
    for (rule, problem), rows in df.groupby(["rule", "problem"], sort=True):
        with st.expander(f"Rule {rule} · {problem} · {len(rows):,}"):
            st.dataframe(_display(rows), hide_index=True, width="stretch",
                         height=min(400, 38 + 35 * len(rows)))


def _display(rows: pd.DataFrame) -> pd.DataFrame:
    """What the editor needs to find the row: where it is, the details, and the Jobiqo ID for client rows.
    Mapping rows are found by name on the Edit page, so their internal row ID stays in the CSV only."""
    return pd.DataFrame({
        "Where": rows["table_name"].map(WHERE).fillna(rows["table_name"]),
        "Jobiqo ID": rows["row_key"].where(rows["table_name"].isin(CLIENT_TABLES)),
        "Detail": rows["detail"],
    })


def _possible_duplicates(pairs: pd.DataFrame) -> None:
    st.subheader(f"Possible duplicates ({len(pairs):,})" if len(pairs) else "Possible duplicates")
    if pairs.empty:
        st.success("No clients look like duplicates.")
        return
    st.caption("Pairs of clients that may be one organisation entered twice: "
               "near-identical names, or the same HQ website and postcode. If they are one organisation, move "
               "the mapping rows to the client to keep and set the other to Merged on the Edit page. If they "
               "are different, an editor marks them Not a duplicate and they leave this list for good.")
    editor = data.is_editor()
    widths = [3, 3, 2.6, 1.6] if editor else [3, 3, 3]
    head = st.columns(widths)
    for col, label in zip(head, ("Client", "Possible duplicate", "Why")):
        col.markdown(f"**{label}**")
    for pair in pairs.itertuples(index=False):
        cols = st.columns(widths, vertical_alignment="center")
        cols[0].markdown(_client(pair.jobiqo_org_id_a, pair.name_a, pair.status_a))
        cols[1].markdown(_client(pair.jobiqo_org_id_b, pair.name_b, pair.status_b))
        cols[2].markdown(_md(pair.reason))
        a, b = int(pair.jobiqo_org_id_a), int(pair.jobiqo_org_id_b)
        if editor and cols[3].button("Not a duplicate", key=f"not_duplicate_{a}_{b}"):
            data.save(lambda: writes.mark_not_duplicate(data.client(), data.dataset(), data.user(), a, b),
                      f"Marked {a} and {b} as different organisations.")


def _marked_pairs() -> None:
    """Pairs editors marked as different organisations, newest first, each with an Undo."""
    marked = data.table("not_duplicates")
    if marked.empty:
        return
    clients = data.table("client_list")
    names = dict(zip(clients["jobiqo_org_id"].astype(int), clients["jobiqo_org_name"]))
    with st.expander(f"Marked as not duplicates ({len(marked):,})"):
        st.caption("Pairs an editor checked and marked as different organisations. Undo puts a pair back "
                   "on the list above, if it still looks like a duplicate.")
        widths = [3, 3, 2.6, 1.6]
        for col, label in zip(st.columns(widths), ("Client", "Other client", "Marked by")):
            col.markdown(f"**{label}**")
        for row in marked.sort_values("marked_at", ascending=False).itertuples(index=False):
            a, b = int(row.jobiqo_org_id_a), int(row.jobiqo_org_id_b)
            cols = st.columns(widths, vertical_alignment="center")
            cols[0].markdown(_client(a, names.get(a, "(not in the client list)")))
            cols[1].markdown(_client(b, names.get(b, "(not in the client list)")))
            cols[2].markdown(f"{_md(row.marked_by)}, {row.marked_at:%-d %b %Y}")
            if cols[3].button("Undo", key=f"undo_not_duplicate_{a}_{b}"):
                data.save(lambda: writes.unmark_not_duplicate(data.client(), data.dataset(), data.user(), a, b),
                          f"Undid the mark on {a} and {b}: they show as possible duplicates again if they "
                          "still look alike.")


def _client(jobiqo_org_id: int, name: str, status: str | None = None) -> str:
    """'1234 · Example Council · *Dormant*', the ID opening the organisation in Jobiqo."""
    shown = f"[{int(jobiqo_org_id)}]({data.jobiqo_url(jobiqo_org_id)}) · {_md(name)}"
    return f"{shown} · *{_md(data.status_label(status))}*" if status else shown


def _md(text: str) -> str:
    """Text shown as itself in markdown (names can hold characters markdown reads as formatting)."""
    return re.sub(r"([\\`*_{}\[\]()#+\-.!|>~$<])", r"\\\1", str(text))
