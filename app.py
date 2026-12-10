import streamlit as st

from registry import access
from views import browse, data, my_table, new_client

st.set_page_config(page_title="Client Registry", layout="wide")
st.session_state["role"] = access.require_access()

if message := st.session_state.pop("flash", None):
    st.success(message)

pages = [st.Page(browse.client_list, title="Client list", default=True),
         st.Page(browse.client_mapping, title="Client mapping", url_path="mapping"),
         st.Page(my_table.page, title="Build your own table", url_path="my-table")]
if data.is_editor():
    editor = [st.Page(new_client.page, title="New client", url_path="new-client")]
    st.navigation({"Registry": pages, "Editor": editor}).run()
else:
    st.navigation(pages).run()
st.sidebar.caption(f"Dataset: {data.dataset()} · {data.user()} ({st.session_state['role']})")
