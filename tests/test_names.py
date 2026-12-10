import pytest

from registry.names import name_key, similar


@pytest.mark.parametrize("a, b", [
    ("Police Investigations & Review Commissioner", "Police Investigations and Review Commissioner"),
    ("St Mary’s CE Primary School", "St Mary's CE Primary School"),
    ("St Joseph's Catholic Primary  School", "St Joseph's Catholic Primary School"),
    ("Camden Council.", "Camden Council"),
    ("Basildon-Council", "Basildon Council"),
    ("St. Winefride’s Catholic Primary School", "St Winefride's Catholic Primary School"),
    ("St Josephs School", "St Joseph's School"),
])
def test_variants_share_a_key(a, b):
    assert name_key(a) == name_key(b)


def test_key_shape():
    assert name_key("  Argyll & Bute Council ") == "argyll and bute council"


def test_blank_names():
    assert name_key(None) == "" and name_key("   ") == ""


def test_same_school_in_different_places_stays_different():
    assert (name_key("St Alban's Catholic Primary School, Havering")
            != name_key("St Alban's Catholic Primary School, Cheshire"))


def test_similar_returns_positions_best_first_above_cutoff():
    keys = [name_key(n) for n in ("Calico Housing Association", "Cairn Housing Association", "Fife Council")]
    hits = similar(name_key("Cairn Housing Association"), keys, cutoff=80)
    assert hits[0] == (1, 100)
    assert 2 not in [i for i, _ in hits]
    assert all(score >= 80 for _, score in hits)


def test_similar_with_blank_query_finds_nothing():
    assert similar("", ["fife council"], cutoff=0) == []
