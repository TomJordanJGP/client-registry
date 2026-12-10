from registry.access import role

ACCESS = {"editors": ["Owner@Example.com"], "viewers": ["viewer@example.com ", "owner@example.com"]}


def test_roles():
    assert role("owner@example.com", ACCESS) == "editor"       # editor wins when on both lists
    assert role(" VIEWER@example.com", ACCESS) == "viewer"
    assert role("someone@example.com", ACCESS) is None
    assert role(None, ACCESS) is None and role("", ACCESS) is None
    assert role("viewer@example.com", {}) is None
