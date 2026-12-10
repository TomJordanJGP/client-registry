"""Possible duplicate clients: pairs of clients that look like one organisation entered twice. Merged and
dissolved clients are included (with their status), since a copy may have been the one marked gone.

A pair is flagged when the names are near-identical (a typo, or only 'The' / 'Ltd' between them), or when
both clients have the same HQ website and HQ postcode. Exact name repeats are rule 2 on the Problems page,
so they are not repeated here. Pairs an editor has marked as different organisations are left out.
"""
from __future__ import annotations

import re
from itertools import combinations

import numpy as np
import pandas as pd
from rapidfuzz import fuzz, process

from . import config

COLUMNS = ["jobiqo_org_id_a", "name_a", "status_a", "jobiqo_org_id_b", "name_b", "status_b", "reason"]
_FILLER = re.compile(r"\b(" + "|".join(config.DUPLICATE_FILLER_WORDS) + r")\b")


def core_name(key: str) -> str:
    """A name key without the words that do not tell organisations apart."""
    return " ".join(_FILLER.sub(" ", key).split())


def website_host(url) -> str:
    """'https://www.Example.org.uk/jobs' -> 'example.org.uk'; blank for no website."""
    if not isinstance(url, str):
        return ""
    host = re.sub(r"^[a-z][a-z0-9+.-]*://", "", url.strip().lower())
    host = re.split(r"[/?#:]", host, maxsplit=1)[0]
    return host.removeprefix("www.")


def postcode_key(value) -> str:
    return re.sub(r"\s+", "", value).upper() if isinstance(value, str) else ""


def find(clients: pd.DataFrame, details: pd.DataFrame, marked: pd.DataFrame) -> pd.DataFrame:
    """Possible duplicate pairs (smaller Jobiqo ID first) with the reason they were flagged.

    clients: client_list rows; details: client_details rows; marked: not_duplicates rows."""
    listed = clients.reset_index(drop=True)
    names = dict(zip(listed["jobiqo_org_id"].astype(int), listed["jobiqo_org_name"]))
    statuses = dict(zip(listed["jobiqo_org_id"].astype(int), listed["status"]))
    reasons: dict[tuple[int, int], list[str]] = {}

    def flag(x: int, y: int, reason: str) -> None:
        reasons.setdefault((min(x, y), max(x, y)), []).append(reason)

    ids = listed["jobiqo_org_id"].astype(int).tolist()
    keys = listed["name_key"].tolist()
    cores = [core_name(k) for k in keys]
    if len(cores) > 1:
        scores = process.cdist(cores, cores, scorer=fuzz.token_sort_ratio,
                               score_cutoff=config.DUPLICATE_NAME_SCORE, workers=-1)
        for i, j in zip(*np.nonzero(np.triu(scores, k=1))):
            if keys[i] == keys[j] or not cores[i]:
                continue                                    # exact repeats are already rule 2
            flag(ids[i], ids[j], "Same name apart from The, Ltd, Limited or plc" if cores[i] == cores[j]
                 else f"Names {int(scores[i, j])}% alike")

    place = details.merge(listed[["jobiqo_org_id"]], on="jobiqo_org_id")
    place = place.assign(host=place["hq_website"].map(website_host),
                         postcode=place["hq_postcode"].map(postcode_key))
    place = place[(place["host"] != "") & (place["postcode"] != "")
                  & ~place["host"].isin(config.SHARED_WEBSITES)]
    for (host, _), group in place.groupby(["host", "postcode"]):
        shown = group["hq_postcode"].iloc[0].strip().upper()
        for x, y in combinations(sorted(group["jobiqo_org_id"].astype(int).unique()), 2):
            flag(x, y, f"Same HQ website and postcode ({host}, {shown})")

    done = set(zip(marked["jobiqo_org_id_a"].astype(int), marked["jobiqo_org_id_b"].astype(int)))
    rows = [(a, names[a], statuses[a], b, names[b], statuses[b], "; ".join(why))
            for (a, b), why in reasons.items() if (a, b) not in done]
    return pd.DataFrame(rows, columns=COLUMNS).sort_values(["name_a", "name_b"], ignore_index=True)
