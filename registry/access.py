"""Who may use the app: Google sign-in, then the editors and viewers named in the app's secrets."""
from __future__ import annotations

from collections.abc import Mapping

import streamlit as st


def role(email: str | None, access: Mapping) -> str | None:
    """'editor', 'viewer' or None for an email, given the [access] secrets section."""
    email = (email or "").strip().lower()
    if not email:
        return None
    for name in ("editor", "viewer"):
        if email in {e.strip().lower() for e in access.get(name + "s", [])}:
            return name
    return None


def require_access() -> str:
    """Stop the page unless the user is signed in and named in the secrets; return their role."""
    if not st.user.is_logged_in:
        st.title("Client Registry")
        if st.button("Sign in with Google"):
            st.login()
        st.stop()
    found = role(st.user.email, st.secrets["access"])
    if found is None:
        st.error("This account doesn't have access to the Client Registry. Ask the registry's owner.")
        if st.button("Sign out"):
            st.logout()
        st.stop()
    return found
