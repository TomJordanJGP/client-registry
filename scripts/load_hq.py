"""Fill in clients' HQ addresses from the HQ address sheet, in one logged transaction.

The file is the sheet's 'Client HQ Addresses' tab saved as CSV (internal: it names real clients). Columns:
Organisation ID, Organisation Name, Street, City, County, Postal Code, Region, Country, Website.

A row goes to the client with its Jobiqo ID (a different name is reported, not refused: the sheet was built
from Jobiqo IDs). A row whose ID isn't in the registry goes to the one client with the same name (score
>= NAME_CUTOFF) if that client has no address. Only clients with no address are filled; a different address
already in the registry is reported and left alone.

Usage: venv/bin/python scripts/load_hq.py --file internal/hq/<file>.csv [--live] [--apply]
Without --apply it only reports what would change.
"""
from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pandas as pd  # noqa: E402
from rapidfuzz import fuzz  # noqa: E402

from registry import bq, config, writes  # noqa: E402
from registry.firstload import HQ_COLUMNS  # noqa: E402
from registry.names import name_key  # noqa: E402

WHO = "hq load"
NAME_CUTOFF = 95          # a row with an unknown ID moves to a client only on a near-identical name
NAME_WARNING = 90         # an ID match with a name less alike than this is listed for checking
REGIONS = {"London": "Greater London"}   # the sheet's usual spelling


def _clean(value) -> str | None:
    if value is None or (not isinstance(value, str) and pd.isna(value)):
        return None
    return str(value).strip() or None


@dataclass
class Plan:
    addresses: dict[int, dict[str, str | None]] = field(default_factory=dict)
    by_id_name_differs: list[str] = field(default_factory=list)
    by_name: list[str] = field(default_factory=list)
    already_there: int = 0
    differs_kept: list[str] = field(default_factory=list)
    not_placed: list[str] = field(default_factory=list)


def _address(row: dict) -> dict[str, str | None]:
    address = {column: _clean(row.get(source)) for source, column in HQ_COLUMNS.items()}
    address["hq_region"] = REGIONS.get(address["hq_region"], address["hq_region"])
    return address


def plan(sheet: pd.DataFrame, clients: pd.DataFrame) -> Plan:
    """clients: one row per client with jobiqo_org_id, jobiqo_org_name, name_key and the HQ fields."""
    p = Plan()
    clients = clients.set_index("jobiqo_org_id")
    current = {i: {f: _clean(r[f]) for f in config.HQ_FIELDS} for i, r in clients.iterrows()}
    has_address = {i for i, a in current.items() if any(a.values())}
    rows = [r for r in sheet.to_dict("records") if _clean(r.get("Organisation ID"))]
    ids = {int(float(r["Organisation ID"])) for r in rows}
    targeted: set[int] = set()

    def place(jid: int, row: dict, label: str) -> None:
        address = _address(row)
        if jid in has_address:
            if address == current[jid]:
                p.already_there += 1
            else:
                p.differs_kept.append(label)
        elif jid in targeted:
            p.not_placed.append(f"{label}: another sheet row already fills this client")
        else:
            p.addresses[jid] = address
            targeted.add(jid)

    unplaced = []
    for r in rows:                                   # Jobiqo ID first, so a name match never beats one
        jid, name = int(float(r["Organisation ID"])), _clean(r.get("Organisation Name")) or ""
        if jid not in clients.index:
            unplaced.append(r)
            continue
        score = fuzz.token_sort_ratio(name_key(name), clients.at[jid, "name_key"])
        label = f"{jid} {name} -> {clients.at[jid, 'jobiqo_org_name']}"
        if score < NAME_WARNING and jid not in has_address:
            p.by_id_name_differs.append(label)
        place(jid, r, label)

    keys = clients["name_key"]
    for r in unplaced:
        jid, name = int(float(r["Organisation ID"])), _clean(r.get("Organisation Name")) or ""
        scores = keys.map(lambda k: fuzz.token_sort_ratio(name_key(name), k))
        best = scores[scores >= NAME_CUTOFF]
        if best.empty:
            p.not_placed.append(f"{jid} {name}: ID not in the registry, no client with this name")
            continue
        if (best == best.max()).sum() > 1:
            p.not_placed.append(f"{jid} {name}: ID not in the registry, several clients with this name")
            continue
        target = int(best.idxmax())
        label = f"{jid} {name} -> {target} {clients.at[target, 'jobiqo_org_name']}"
        if target in has_address or target in targeted or target in ids:
            p.not_placed.append(f"{label}: that client has an address or its own sheet row")
            continue
        p.by_name.append(label)
        place(target, r, label)
    return p


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--file", required=True)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    dataset = config.LIVE_DATASET if args.live else config.DEV_DATASET

    sheet = pd.read_csv(args.file, dtype=str)
    missing = sorted((set(HQ_COLUMNS) | {"Organisation ID", "Organisation Name"}) - set(sheet.columns))
    if missing:
        sys.exit(f"The file has no {missing} column. Nothing changed.")
    cl = bq.client()
    clients = bq.read(cl, f"""SELECT l.jobiqo_org_id, l.jobiqo_org_name, l.name_key,
  {", ".join(f"d.{f}" for f in config.HQ_FIELDS)}
FROM `{config.ds(dataset)}.client_list` AS l
LEFT JOIN `{config.ds(dataset)}.client_details` AS d USING (jobiqo_org_id)""")
    p = plan(sheet, clients)

    print(f"{dataset}: {len(sheet):,} sheet rows; {p.already_there:,} addresses already there")
    print(f"Addresses to add: {len(p.addresses):,}")
    for title, items in (("Matched by Jobiqo ID, name differs", p.by_id_name_differs),
                         ("ID not in the registry, matched by name", p.by_name),
                         ("Client already has a different address (not changed)", p.differs_kept),
                         ("Not placed", p.not_placed)):
        print(f"\n{title}: {len(items)}")
        for item in items:
            print(f"  {item}")
    if not args.apply:
        print("\nNothing changed: rerun with --apply to save.")
        return
    writes.set_hq_addresses(cl, dataset, WHO, p.addresses)
    n = bq.read(cl, f"SELECT COUNTIF({' OR '.join(f'{f} IS NOT NULL' for f in config.HQ_FIELDS)}) AS n"
                    f" FROM `{config.ds(dataset)}.client_details`").iloc[0]["n"]
    print(f"\nSaved. Clients with an HQ address in {dataset}: {n:,}")


if __name__ == "__main__":
    main()
