import streamlit as st

from registry import access
from views import data, nav

st.set_page_config(page_title="Client Registry", layout="wide")
st.session_state["role"] = access.require_access()

if message := st.session_state.pop("flash", None):
    st.success(message)

st.navigation(nav.pages(data.is_editor())).run()
st.sidebar.caption(f"Dataset: {data.dataset()} · {data.user()} ({st.session_state['role']})")
