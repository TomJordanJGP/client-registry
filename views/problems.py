"""Problems page (everyone): rows that break a registry rule, from the problems view, grouped by rule."""
from __future__ import annotations

import pandas as pd
import streamlit as st

from views import data

WHERE = {"client_list": "Client list", "client_mapping": "Client mapping", "client_details": "Client details"}
CLIENT_TABLES = ("client_list", "client_details")


def count() -> int:
    return len(data.table("problems"))


def page() -> None:
    df = data.table("problems")
    st.title("Problems")
    if df.empty:
        st.success("No problems: every row follows the registry's rules.")
        return
    st.caption(f"{len(df):,} rows break a registry rule. Editors fix them on the Edit page; "
               "a row leaves this list as soon as it is fixed.")
    st.download_button("Download CSV", df.to_csv(index=False).encode(), "registry_problems.csv", "text/csv")

    groups = df.groupby(["rule", "problem"], sort=True)
    for (rule, problem), rows in groups:
        with st.expander(f"Rule {rule} · {problem} · {len(rows):,}"):
            st.dataframe(_display(rows), hide_index=True, use_container_width=True,
                         height=min(400, 38 + 35 * len(rows)))


def _display(rows: pd.DataFrame) -> pd.DataFrame:
    """What the editor needs to find the row: where it is, the details, and the Jobiqo ID for client rows.
    Mapping rows are found by name on the Edit page, so their internal row ID stays in the CSV only."""
    return pd.DataFrame({
        "Where": rows["table_name"].map(WHERE).fillna(rows["table_name"]),
        "Jobiqo ID": rows["row_key"].where(rows["table_name"].isin(CLIENT_TABLES)),
        "Detail": rows["detail"],
    })
