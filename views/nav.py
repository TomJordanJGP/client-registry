"""Every page of the app in one place, so pages can link to each other."""
from __future__ import annotations

import streamlit as st

from views import add_mapping, browse, edit, guide, lists, my_table, new_client, pending, problems

CLIENT_LIST = st.Page(browse.client_list, title="Client list", default=True)
CLIENT_MAPPING = st.Page(browse.client_mapping, title="Client mapping", url_path="mapping")
MY_TABLE = st.Page(my_table.page, title="Build your own table", url_path="my-table")
NEW_CLIENT = st.Page(new_client.page, title="New client", url_path="new-client")
ADD_MAPPING = st.Page(add_mapping.page, title="Add mapping", url_path="add-mapping")
PENDING = st.Page(pending.page, title="Pending", url_path="pending")
EDIT = st.Page(edit.page, title="Edit", url_path="edit")
LISTS = st.Page(lists.page, title="Lists", url_path="lists")
GUIDE = st.Page(guide.page, title="How it works", url_path="how-it-works", icon=":material/help:")


def pages(editor: bool):
    """Everyone sees the registry, its problems and the guide; only editors get the pages that change it."""
    found = problems.count()
    problems_page = st.Page(problems.page, title=f"Problems ({found:,})" if found else "Problems",
                            url_path="problems")
    registry = [CLIENT_LIST, CLIENT_MAPPING, MY_TABLE, problems_page, GUIDE]
    if not editor:
        return registry
    return {"Registry": registry, "Editor": [NEW_CLIENT, ADD_MAPPING, PENDING, EDIT, LISTS]}
