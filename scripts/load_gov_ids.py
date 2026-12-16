"""Fill in non-council clients' government codes (school URNs, charity numbers, ...) from the Government IDs
sheet, in one checked, logged transaction.

The file is the "Client Government IDs (non-council)" workbook, or the main workbook (both hold the same
"Government IDs" sheet). Columns used: Jobiqo ID, Client name (Jobiqo), Government ID, Confidence. A Government
ID is a register prefix and its number ("URN: 146368") or a council's ONS code; several are separated by ";".

A row goes to the client with its Jobiqo ID. Only clients with no government code are filled: a different code
already in the registry is reported and left alone. An ID the registry would refuse is reported, not saved.

Usage: venv/bin/python scripts/load_gov_ids.py --file <xlsx> [--live] [--apply]
Without --apply it only reports what would change. Either way it writes a report to internal/gov_ids/.
"""
from __future__ import annotations

import argparse
import re
import sys
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import pandas as pd  # noqa: E402

from registry import bq, config, writes  # noqa: E402

WHO = "gov id load"
SHEET = "Government IDs"
COLUMNS = ("Jobiqo ID", "Client name (Jobiqo)", "Government ID", "Confidence")


def _clean(value) -> str | None:
    if value is None or (not isinstance(value, str) and pd.isna(value)):
        return None
    return str(value).strip() or None


def normalise(code: str) -> str:
    """One space after each colon and "; " between IDs, as the registry stores them."""
    parts = [re.sub(r"\s*:\s*", ": ", p.strip()) for p in code.split(";") if p.strip()]
    return "; ".join(parts)


def scheme(code: str) -> str:
    return code.split(":")[0] if ":" in code else "ONS"


@dataclass
class Plan:
    codes: dict[int, str] = field(default_factory=dict)
    added: list[tuple[int, str, str, str]] = field(default_factory=list)   # id, name, code, confidence
    already_there: int = 0
    differs_kept: list[str] = field(default_factory=list)
    refused: list[str] = field(default_factory=list)
    not_in_registry: list[str] = field(default_factory=list)
    no_id: int = 0


def plan(sheet: pd.DataFrame, clients: pd.DataFrame) -> Plan:
    """clients: one row per client with jobiqo_org_id, jobiqo_org_name and government_code."""
    p = Plan()
    clients = clients.set_index("jobiqo_org_id")
    for r in sheet.to_dict("records"):
        jid_text, raw = _clean(r.get("Jobiqo ID")), _clean(r.get("Government ID"))
        if jid_text is None or raw is None:
            p.no_id += 1
            continue
        jid, code = int(float(jid_text)), normalise(raw)
        label = f"{jid} {_clean(r.get('Client name (Jobiqo)')) or ''}: {code}"
        if jid not in clients.index:
            p.not_in_registry.append(label)
        elif not re.fullmatch(config.GOV_CODE_PATTERN, code):
            p.refused.append(label)
        elif (current := _clean(clients.at[jid, "government_code"])) == code:
            p.already_there += 1
        elif current is not None:
            p.differs_kept.append(f"{label} (registry has {current})")
        elif jid in p.codes:
            p.refused.append(f"{label}: the sheet has this client twice")
        else:
            p.codes[jid] = code
            p.added.append((jid, clients.at[jid, "jobiqo_org_name"], code, _clean(r.get("Confidence")) or "?"))
    return p


def report(dataset: str, p: Plan) -> str:
    by_scheme = Counter(s for _, _, code, _ in p.added for s in {scheme(c) for c in code.split("; ")})
    by_confidence = Counter(conf for *_, conf in p.added)
    lines = [f"# Government ID load: {dataset}, {datetime.now():%Y-%m-%d %H:%M}", "",
             f"- Codes to add: {len(p.codes):,} (by confidence: {dict(by_confidence)})",
             f"- By register: {dict(by_scheme.most_common())}",
             f"- Already there: {p.already_there:,}",
             f"- Client already has a different code (not changed): {len(p.differs_kept)}",
             f"- Refused by the code check: {len(p.refused)}",
             f"- Jobiqo ID not in the registry: {len(p.not_in_registry)}",
             f"- Sheet rows with no ID: {p.no_id:,}", ""]
    for title, items in (("Client already has a different code", p.differs_kept), ("Refused", p.refused),
                         ("Not in the registry", p.not_in_registry)):
        if items:
            lines += [f"## {title}", ""] + [f"- {i}" for i in items] + [""]
    medium = [a for a in p.added if a[3] != "High"]
    if medium:
        lines += ["## Not High confidence (added; check these first)", "", "| Jobiqo ID | Client | Code | Confidence |",
                  "|---|---|---|---|"] + [f"| {j} | {n} | {c} | {conf} |" for j, n, c, conf in medium] + [""]
    lines += ["## Every code to add", "", "| Jobiqo ID | Client | Code | Confidence |", "|---|---|---|---|"]
    lines += [f"| {j} | {n} | {c} | {conf} |" for j, n, c, conf in sorted(p.added)]
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--file", required=True)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    dataset = config.LIVE_DATASET if args.live else config.DEV_DATASET

    sheet = pd.read_excel(args.file, sheet_name=SHEET, dtype=str)
    missing = sorted(set(COLUMNS) - set(sheet.columns))
    if missing:
        sys.exit(f"The {SHEET} sheet has no {missing} column. Nothing changed.")
    cl = bq.client()
    clients = bq.read(cl, f"""SELECT l.jobiqo_org_id, l.jobiqo_org_name, d.government_code
FROM `{config.ds(dataset)}.client_list` AS l
LEFT JOIN `{config.ds(dataset)}.client_details` AS d USING (jobiqo_org_id)""")
    p = plan(sheet, clients)

    out = ROOT / "internal" / "gov_ids" / f"gov_ids_{dataset}_{datetime.now():%Y-%m-%d_%H%M%S}.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(report(dataset, p))
    print(f"{dataset}: {len(p.codes):,} codes to add, {p.already_there:,} already there, "
          f"{len(p.differs_kept)} different kept, {len(p.refused)} refused, {len(p.not_in_registry)} not in the "
          f"registry. Report: {out}")
    if not args.apply:
        print("Nothing changed: rerun with --apply to save.")
        return
    writes.set_details(cl, dataset, WHO, {jid: {"government_code": code} for jid, code in p.codes.items()},
                       action="gov ids")
    n = bq.read(cl, f"SELECT COUNTIF(government_code IS NOT NULL) AS n FROM `{config.ds(dataset)}.client_details`")
    print(f"Saved. Clients with a government code in {dataset}: {int(n.iloc[0]['n']):,}")


if __name__ == "__main__":
    main()
