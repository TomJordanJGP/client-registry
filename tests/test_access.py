import pytest
import requests

from registry.access import AccessCheckError, Group, role

ACCESS = {"editors": ["Owner@Example.com"], "viewer_group": "viewers@example.com"}


def test_roles():
    in_group = {"viewer@example.com", "owner@example.com"}.__contains__
    assert role("owner@example.com", ACCESS, in_group) == "editor"       # editor wins when also in the group
    assert role(" VIEWER@example.com", ACCESS, in_group) == "viewer"
    assert role("someone@example.com", ACCESS, in_group) is None
    assert role(None, ACCESS, in_group) is None and role("", ACCESS, in_group) is None
    assert role("viewer@example.com", {}, lambda e: False) is None


class Reply:
    def __init__(self, status: int, body: dict | None = None):
        self.status_code, self._body = status, body or {}

    def json(self):
        return self._body


class Session:
    """Answers like Cloud Identity: the group lookup, then 200 for members and 403 for anyone else."""

    def __init__(self, members=(), group_status=200, member_status=None):
        self.members, self.group_status, self.member_status, self.calls = set(members), group_status, member_status, []

    def get(self, url, params, timeout):
        self.calls.append(url)
        if url.endswith("groups:lookup"):
            return Reply(self.group_status, {"name": "groups/abc"})
        if self.member_status:
            return Reply(self.member_status)
        return Reply(200 if params["memberKey.id"] in self.members else 403)


def test_group_membership_is_looked_up_once_then_cached():
    now = [0.0]
    session = Session(members={"viewer@example.com"})
    group = Group("viewers@example.com", session, clock=lambda: now[0])
    assert group.has_member("viewer@example.com") and not group.has_member("other@example.com")
    assert group.has_member("viewer@example.com")                     # cached: no new call
    assert len(session.calls) == 3                                     # group once, two people once each
    now[0] = 61                                                        # a 'no' is re-checked after a minute
    session.members.add("other@example.com")
    assert group.has_member("other@example.com")


@pytest.mark.parametrize("session", [Session(group_status=403), Session(member_status=500)])
def test_lookup_failures_refuse_rather_than_guess(session):
    with pytest.raises(AccessCheckError):
        Group("viewers@example.com", session).has_member("viewer@example.com")


def test_network_errors_refuse():
    class Down:
        def get(self, *args, **kwargs):
            raise requests.ConnectionError("down")
    with pytest.raises(AccessCheckError):
        Group("viewers@example.com", Down()).has_member("viewer@example.com")
