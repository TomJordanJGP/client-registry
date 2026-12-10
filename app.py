import streamlit as st

from registry import access
from views import browse, data, my_table

st.set_page_config(page_title="Client Registry", layout="wide")
st.session_state["role"] = access.require_access()

if message := st.session_state.pop("flash", None):
    st.success(message)

pages = [st.Page(browse.client_list, title="Client list", default=True),
         st.Page(browse.client_mapping, title="Client mapping", url_path="mapping"),
         st.Page(my_table.page, title="Build your own table", url_path="my-table")]
if data.is_editor():
    pass  # editor pages are added in Tasks 13-15
st.navigation(pages).run()
st.sidebar.caption(f"Dataset: {data.dataset()} · {data.user()} ({st.session_state['role']})")
