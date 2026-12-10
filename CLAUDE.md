# Client Registry — Project Instructions

Inherits from `../CLAUDE.md`.

## What this is

The single source of truth for JGP's clients (Jobiqo organisations) and for how each source's employers
(ATS accounts, Civil Service codes, Myjobscotland/Tribepad names, scrapes) map to them. It replaces the
"Jobiqo Organisations" Google Sheet workbook.

- Design: `internal/plans/2026-12-10-client-registry-design.md`
- Build plan: `internal/plans/2026-12-10-client-registry-plan.md`
- Checklist: `tasks/todo.md` (tick tasks off as they are done)
- **Status (2026-12-10):** Tasks 1–9 built and committed; Task 10 dev dry run loaded into
  `client_registry_dev` and approved by Tom; app (Tasks 11–16) approved by Tom; possible duplicates
  added to Problems at his request (Task 16b). Next: Task 17.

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
- Dev first. Only `scripts/first_load.py --live` (into empty tables) and the deployed app touch live.
- The registry never calls Jobiqo. Jobiqo links open in the user's own browser.
- Design this project on its own terms: don't plan around other projects until Tom raises them.
