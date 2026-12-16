# Client Registry — Project Instructions

Inherits from `../CLAUDE.md`.

## What this is

The single source of truth for JGP's clients (Jobiqo organisations) and for how each source's employers
(ATS accounts, Civil Service codes, Myjobscotland/Tribepad names, scrapes) map to them. It replaces the
"Jobiqo Organisations" Google Sheet workbook.

- Design: `internal/plans/2026-12-10-client-registry-design.md`
- Build plan: `internal/plans/2026-12-10-client-registry-plan.md`
- Checklist: `tasks/todo.md` (tick tasks off as they are done)
- **Status (2026-12-10): LIVE** at https://jgp-client-registry.streamlit.app (Streamlit Community Cloud,
  public repo TomJordanJGP/client-registry). Live `client_registry` loaded from the workbook on 10 Dec:
  2,683 clients, 3,264 mapping rows (282 pending), 83 rule problems; identical to the approved dev load.
  Left for Tom: sign-in checks, spot-check clients, archive the workbook (Task 18 steps 4-5).
- **Client statuses LIVE (10 Dec):** new / active / dormant / merged / dissolved / dissolved_posting +
  status_since, loaded by `scripts/load_statuses.py` from Tom's reviewed list (1,054 active, 1,516 dormant,
  49 merged, 58 dissolved, 6 still posting; live = dev row for row). People set statuses; the registry holds
  no job data. Parked: a daily refresh from JPD, the feed monitor reading statuses, bulk upload.
- **HQ addresses (14 Dec):** `scripts/load_hq.py` filled 47 from the HQ sheet, then 111 found by web research
  (internal/hq/research/): 1,180 clients with an address, 1,052 of 1,056 active. Still missing: 4106, 5694, 5707
  (name too ambiguous) and 4612 (city only, no postcode).
- **Paid fields (14 Dec; LIVE 16 Dec):** Stevie's tier (paid/organic), paid_basis (organisation/advert), paid_from,
  paid_until replace the never-filled paid_feed. `scripts/load_paid.py` loads the full list of paying clients
  (internal/paid/: HubSpot closed-won deals Dec 2025-Dec 2026, dates estimated from deal names); everyone else
  is organic. Problems rule 10 flags paid clients whose contract has ended. Dev: 98 paid, 2,585 organic.

- **Every field editable (LIVE 16 Dec):** Edit → Client is one form for every client and detail field, plus
  status with what a merged client became (`client_successors`), Move all / Retire all, and Change Jobiqo ID. ATS
  platforms and client types are lists Tom grows on Lists (`list_values`); council tier, HQ region and HQ country are
  fixed in config. `nation` dropped: `hq_country` holds the UK nation. Problems rules 11-13. `tidy_details.py`
  applied on dev and live (1,314 changes each, live = dev). Live problems after: 241 (49 merged clients with no
  successor, 109 ATS rows on merged/dissolved clients, 80 no capture method, 2 no job boards, 1 missing code).
  Paid load LIVE 16 Dec (`internal/paid/paid_load_2026-12-14.csv`): 98 paid, 2,586 organic, live = dev.

- **Non-council government codes (16 Dec, DEV only):** `government_code` now takes a council's ONS code or a
  register ID ("URN: 146368", "CHC: 1128267"; prefixes in `config.GOV_ID_SCHEMES`). The first load had read only
  the 544 council codes; `scripts/load_gov_ids.py` loads the 2,012 from the workbook's Government IDs sheet (= the
  "Client Government IDs (non-council)" file). Dev: 2,556 clients with a code, rule 13 = 0. Live waits for Tom's
  review of `internal/gov_ids/gov_ids_client_registry_2026-12-16_090853.md`, then create_dataset, load, push.

## Where it lives

- GCP project `site-monitoring-421401`, location EU.
- `client_registry` = live. `client_registry_dev` = building and dry runs. Tests make and delete their own
  `client_registry_test_<random>` datasets.
- Hosted on Streamlit Community Cloud from a **public** GitHub repo.

## Rules

- **The repo is public.** No email addresses, Google Sheet/Drive links or IDs, Jobiqo addresses, keys or
  real client data in code, tests or commit messages. Internal documents, reports and downloads go in
  `internal/` (gitignored), the checklist in `tasks/` (gitignored). Run `scripts/leak_scan.py` before every
  push and push only when it is clean.
- Who may sign in lives in the app's secrets, not code: editors by name, viewers as a Google group
  (members checked through Cloud Identity with the app's own account, which must be in the group).
  The Jobiqo back-end address is in the secrets too.
- Every change to the registry tables goes through `registry/writes.py` (one checked, logged transaction).
  No hand edits in the console, no other scripts writing to them.
- User values reach SQL only as query parameters. Table names come from code.
- Dev first. Only `scripts/first_load.py --live` (into empty tables), `scripts/load_statuses.py --live` (a
  status list Tom reviewed, after he approved the same load on dev), `scripts/load_hq.py --live` (HQ addresses
  from the HQ sheet saved as CSV; fills clients with no address only), `scripts/load_paid.py --live` (a paid
  list Tom approved on dev), `scripts/tidy_details.py --live` (the details tidy, after Tom approved its report),
  `scripts/load_gov_ids.py --live` (non-council government IDs, after Tom approved its report; fills clients with
  no code only),
  `scripts/create_dataset.py --dataset client_registry` (schema and views; safe to rerun) and the deployed app
  touch live.
- The registry never calls Jobiqo. Jobiqo links open in the user's own browser.
- Design this project on its own terms: don't plan around other projects until Tom raises them.
