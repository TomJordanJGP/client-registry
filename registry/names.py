"""The tidied form of an organisation name, used for duplicate checks and name-matching."""
from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence

from rapidfuzz import fuzz, process

_QUOTES = str.maketrans({"’": "'", "‘": "'", "`": "'", "´": "'"})


def name_key(name: str | None) -> str:
    """Lower case, '&' read as 'and', apostrophes dropped, other punctuation and extra spaces ignored."""
    text = name if isinstance(name, str) else ""          # None or a pandas NaN count as blank
    text = unicodedata.normalize("NFKC", text).translate(_QUOTES).lower()
    text = text.replace("'", "").replace("&", " and ")
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return " ".join(text.split())


def similar(key: str, keys: Sequence[str], cutoff: int, limit: int | None = 8,
            scorer=fuzz.token_sort_ratio) -> list[tuple[int, int]]:
    """(position in keys, score 0-100) for keys that look like `key`, best first.

    token_sort_ratio (the default) compares whole names; token_set_ratio also scores a name highly when it
    contains every word of `key`, so a search for part of a name ('Wirral') finds the full one."""
    if not key:
        return []
    hits = process.extract(key, keys, scorer=scorer, score_cutoff=cutoff, limit=limit)
    return [(index, round(score)) for _, score, index in hits]
