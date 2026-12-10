"""Checks shown while the user fills in a form. writes.py enforces the same rules when saving."""
from __future__ import annotations

import re
from dataclasses import dataclass

import pandas as pd
from rapidfuzz import fuzz

from . import config
from .names import name_key, similar


@dataclass(frozen=True)
class Finding:
    level: str    # "block" (can't save), "confirm" (must tick to save) or "info"
    message: str


def parse_jobiqo_id(text: str | None) -> int | None:
    """A Jobiqo organisation ID from a number or a pasted Jobiqo link (.../group/<id>/...)."""
    text = (text or "").strip()
    if text.isdigit():
        return int(text)
    match = re.search(r"/group/(\d+)(?:/|$|\?)", text)
    return int(match.group(1)) if match else None


def similar_names(name: str, clients: pd.DataFrame, mapping: pd.DataFrame,
                  clients_only: bool = False) -> pd.DataFrame:
    """Existing client names (and, unless clients_only, non-retired mapping names) that look like `name`,
    best first: every name that contains all the words typed (score 100), so all the schools of one name
    show up, then the next best until there are config.SIMILAR_LIMIT. `closeness` compares whole names,
    ranks ties and decides when a new client must be confirmed."""
    live = mapping[mapping["status"] != "retired"]
    pool = pd.concat([
        pd.DataFrame({"name": clients["jobiqo_org_name"], "name_key": clients["name_key"],
                      "where": "Client list", "jobiqo_org_id": clients["jobiqo_org_id"],
                      "mapping_id": None}),
        pd.DataFrame({"name": live["client_org_name"], "name_key": live["name_key"],
                      "where": live["status"].map({"pending": "Pending mapping", "active": "Mapping"}),
                      "jobiqo_org_id": live["jobiqo_org_id"], "mapping_id": live["mapping_id"]}),
    ], ignore_index=True)
    if clients_only:
        pool = pool[pool["where"] == "Client list"].reset_index(drop=True)
    key = name_key(name)
    hits = similar(key, pool["name_key"].tolist(), cutoff=config.SIMILAR_SHOW, limit=None,
                   scorer=fuzz.token_set_ratio)
    found = pool.iloc[[i for i, _ in hits]].copy()
    found["score"] = [score for _, score in hits]
    found["closeness"] = [round(fuzz.token_sort_ratio(key, k)) for k in found["name_key"]]
    found = found.sort_values(["score", "closeness"], ascending=False, kind="stable")
    found = found.head(max(config.SIMILAR_LIMIT, int((found["score"] == 100).sum())))
    return found.drop(columns="name_key").reset_index(drop=True)


def check_new_client(jobiqo_org_id: int | None, name: str, clients: pd.DataFrame,
                     mapping: pd.DataFrame) -> list[Finding]:
    if jobiqo_org_id is None:
        return [Finding("block", "Enter the Jobiqo ID, or paste the organisation's Jobiqo link.")]
    if not (name or "").strip():
        return [Finding("block", "Enter the organisation's name as it is on Jobiqo.")]
    out: list[Finding] = []
    same_id = clients[clients["jobiqo_org_id"] == jobiqo_org_id]
    if len(same_id):
        out.append(Finding("block", f"Jobiqo ID {jobiqo_org_id} is already in the client list as "
                                    f"'{same_id.iloc[0]['jobiqo_org_name']}'."))
    key = name_key(name)
    same_name = clients[clients["name_key"] == key]
    if len(same_name):
        out.append(Finding("block", f"'{same_name.iloc[0]['jobiqo_org_name']}' (ID "
                                    f"{same_name.iloc[0]['jobiqo_org_id']}) already has this name."))
    close = similar_names(name, clients, mapping, clients_only=True)
    close = close[(close["closeness"] >= config.SIMILAR_CONFIRM) & (close["name"].map(name_key) != key)]
    if len(close):
        out.append(Finding("confirm", "Very close to: " + "; ".join(
            f"{r.name} (ID {r.jobiqo_org_id})" for r in close.itertuples())))
    return out


def check_mapping(client_id: str | None, name: str, capture_method: str | None, mapping: pd.DataFrame,
                  methods: dict[str, str], exclude_mapping_id: str | None = None) -> list[Finding]:
    """`methods` maps each capture method on the list to its key type (see config.KEY_TYPES)."""
    key_type = methods.get(capture_method or "")
    if key_type is None:
        return [Finding("block", "Choose a capture method from the list.")]
    name = (name or "").strip()
    if not name:
        return [Finding("block", "Enter the name the source uses.")]
    client_id = (client_id or "").strip() or None
    if client_id is None and key_type == "id":
        return [Finding("block", f"{capture_method} rows need a Client_ID.")]
    if client_id is not None and key_type == "name":
        return [Finding("block", f"For {capture_method} leave the Client_ID blank: the source is matched "
                                 "on the name it uses.")]
    others = mapping[(mapping["status"] != "retired") & (mapping["mapping_id"] != exclude_mapping_id)]
    if key_type == "name":                    # the name is what the source is matched on, so it must be unique
        named = others[others["capture_method"].map(methods) == "name"]
        clash = named[named["name_key"] == name_key(name)]
        if len(clash):
            row = clash.iloc[0]
            return [Finding("block", f"'{row['client_org_name']}' is already in the mapping for "
                                     f"{row['capture_method']} ({_owner(row)}).")]
        return []
    if client_id is None:
        return []
    clash = others[others["client_key"] == name_key(client_id)]
    if len(clash):
        row = clash.iloc[0]
        return [Finding("block", f"Client_ID '{row['client_id']}' is already used ({row['client_org_name']}, "
                                 f"{_owner(row)}).")]
    return []


def _owner(row) -> str:
    return "a pending employer" if row["status"] == "pending" else f"Jobiqo ID {row['jobiqo_org_id']}"
