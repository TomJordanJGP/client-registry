"""Who may use the app: Google sign-in, then editors named in the app's secrets and viewers from a Google group.

Secrets, [access] section:
  editors      = ["..."]   the people who may change the registry
  viewer_group = "..."     the Google group whose members may view it

The group is checked with the app's own service account through the Cloud Identity API, so that account
must be a member of the group. Anything missing or failing refuses access rather than guessing.
Answers are cached for 10 minutes (member) or 1 minute (not a member), so adding or removing someone in the
group takes effect within that time, with no change to the app.
"""
from __future__ import annotations

import sys
import time
from collections.abc import Callable, Mapping

import requests
import streamlit as st
from google.auth.transport.requests import AuthorizedSession
from google.oauth2.service_account import Credentials

API = "https://cloudidentity.googleapis.com/v1"
SCOPES = ["https://www.googleapis.com/auth/cloud-identity.groups.readonly"]
YES_SECONDS, NO_SECONDS = 600, 60
TIMEOUT = 10


class AccessCheckError(RuntimeError):
    """Membership couldn't be checked (set-up or API problem): refuse rather than guess."""


def role(email: str | None, access: Mapping, is_viewer: Callable[[str], bool]) -> str | None:
    """'editor', 'viewer' or None for an email, given the [access] secrets and a group-membership check."""
    email = (email or "").strip().lower()
    if not email:
        return None
    if email in {e.strip().lower() for e in access.get("editors", [])}:
        return "editor"
    return "viewer" if is_viewer(email) else None


class Group:
    """Direct members of one Google group, looked up through Cloud Identity (memberships:lookup works on
    every Workspace edition; members of groups inside the group don't count)."""

    def __init__(self, email: str, session, clock: Callable[[], float] = time.monotonic):
        self.email, self._session, self._clock = email, session, clock
        self._name: str | None = None
        self._answers: dict[str, tuple[bool, float]] = {}

    def has_member(self, email: str) -> bool:
        cached = self._answers.get(email)
        if cached and cached[1] > self._clock():
            return cached[0]
        if self._name is None:
            response = self._get("groups:lookup", {"groupKey.id": self.email})
            if response.status_code != 200:
                raise AccessCheckError(f"group lookup: HTTP {response.status_code}")
            self._name = response.json()["name"]
        response = self._get(f"{self._name}/memberships:lookup", {"memberKey.id": email})
        if response.status_code == 200:
            member = True
        elif response.status_code in (403, 404):     # Cloud Identity answers 403 for "no such membership"
            member = False
        else:
            raise AccessCheckError(f"membership lookup: HTTP {response.status_code}")
        self._answers[email] = (member, self._clock() + (YES_SECONDS if member else NO_SECONDS))
        return member

    def _get(self, path: str, params: dict):
        try:
            return self._session.get(f"{API}/{path}", params=params, timeout=TIMEOUT)
        except requests.RequestException as error:
            raise AccessCheckError(f"Cloud Identity request failed: {type(error).__name__}") from None


@st.cache_resource(show_spinner=False)
def _group(email: str) -> Group:
    credentials = Credentials.from_service_account_info(dict(st.secrets["gcp_service_account"]), scopes=SCOPES)
    return Group(email, AuthorizedSession(credentials))


def _refuse(message: str) -> None:
    st.error(message)
    if st.button("Sign out"):
        st.logout()
    st.stop()


def require_access() -> str:
    """Stop the page unless the user is signed in and is an editor or in the viewer group; return the role."""
    if not st.user.is_logged_in:
        st.title("Client Registry")
        if st.button("Sign in with Google"):
            st.login()
        st.stop()
    if st.user.get("email_verified") not in (True, "true"):
        _refuse("Your Google account didn't share a verified email address.")
    access = st.secrets["access"]
    group = access.get("viewer_group")
    try:
        found = role(st.user.email, access, lambda email: bool(group) and _group(group).has_member(email))
    except AccessCheckError as error:
        print(f"access check failed: {error}", file=sys.stderr)    # the app's logs; never shown to users
        _refuse("Your access couldn't be checked just now. Try again in a minute.")
    if found is None:
        _refuse("This account doesn't have access to the Client Registry. Ask the registry's owner.")
    return found
