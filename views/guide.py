"""How it works: a short guide to the registry for everyone who uses it, editors' part shown to editors."""
from __future__ import annotations

import streamlit as st

from views import data

WHAT_IT_IS = """
The Client Registry is the one place that records **who our clients are** and **how each client's jobs
reach us**. It replaces the "Jobiqo Organisations" workbook: please don't keep a copy of that up to date.

It holds two lists:

- **Client list**: one row per organisation on Jobiqo, with its Jobiqo ID, its name as it is on Jobiqo, the
  job boards it appears on (jobsgopublic, lgjobs or both) and its output feed.
- **Client mapping**: one row for each way a client's jobs come in. A council might post through an ATS
  (one row, with its ATS account number) and also appear in the Civil Service scrape (another row, with its
  Civil Service code). Each row has the name the source uses, a capture method and, for most methods, a
  Client_ID.
"""

CLIENT_ID = """
What goes in **Client_ID** depends on the capture method:

| Capture method matches on | Client_ID | Examples |
|---|---|---|
| The source's own ID | **Required**: the ATS account or Civil Service code | API into ats, Feed into ats, Ats client, Civil service scrape |
| The employer's name | **Blank**: the source only sends a name, so the name must be unique among these rows | MyJobsScotland, Tribepad |
| Either | **Optional**: the scraper sets the Jobiqo ID itself, or an ATS account if it posts through one | Individual scrape, N8N |

The forms show the right box for the method you choose, so you don't need to remember this.
"""

STATUSES = """
Every **client** has a status. It tells the feed health monitor whether a client with no jobs is a problem:

| Status | Meaning | No jobs is... |
|---|---|---|
| **New** | Just added (every new client starts here). Its jobs may not have started yet | expected at first |
| **Active** | Working with us | a problem |
| **Dormant** | Still exists, but not working with us now. It may come back | expected |
| **Merged** | Taken over by another organisation, for example an abolished council | expected |
| **Dissolved** | No longer exists | expected |
| **Dissolved – still posting** | Closed on its register, but its jobs still arrive | expected when they stop |

A client still New after 90 days is listed on Problems, so someone sets it to Active or Dormant.

**Mapping rows** are active, **pending** (an employer a source sends us that isn't set up on Jobiqo yet: it
waits on the Pending page until an editor attaches it to a client) or **retired** (no longer used). Nothing
is ever deleted, so a retired row keeps its history.
"""

FINDING_THINGS = """
- **Client list** and **Client mapping**: search for any name, ID or value, and download what you
  see as a CSV. Jobiqo IDs link to the
  organisation on Jobiqo (it opens in your own browser).
- **Build your own table**: tick the fields you want (client details, HQ address, mapping) and download
  the result.
- **Problems**: rows that break a rule (for example a Client_ID used twice, or a missing capture method),
  and **possible duplicates**: pairs of clients with near-identical names, or the same HQ website and
  postcode. The number next to Problems in the menu is how many there are.
"""

EDITING = """
**Adding a client.** Create the organisation on Jobiqo first, then use **New client**: paste its Jobiqo
link (or type the ID), its name and job boards, and how its jobs reach us (or *No mapping* if its jobs are posted by hand on Jobiqo). While you type the name, the
**similar names** table shows what is already in the registry. Rows from the client list are at the top
and highlighted; read them before saving, so the same organisation isn't added twice. If you type a
school's full name, every school of that name is listed.

**Another way in for an existing client.** Use **Add mapping**: choose the client, then the name the
source uses, the capture method and the Client_ID. Tick *Not set up on Jobiqo yet* to save it as a pending
employer instead.

**Pending employers.** On **Pending**, choose one and attach it to a client (the closest client names are
offered first). If its organisation isn't on Jobiqo yet, create it there, then use New client and choose
*Set up a pending employer*.

**Changing things.** **Edit** renames a client or changes its job boards, output feed or status, and
changes, moves or retires a mapping row. Each row shows its last changes and who made them.

**When a client merges or dissolves**, set its status on Edit. Its mapping rows stay where they are, but
Problems lists them until you move them to the client that now has the jobs (or retire them). New mapping
rows can't point to a merged or dissolved client.

**Possible duplicates.** On Problems, if a pair really are two organisations, press **Not a duplicate**.
It drops off the list; **Undo** (under *Marked as not duplicates*) puts it back.

**Lists.** The capture methods and output feeds the forms offer. New values can be added there.
"""

CHECKS = """
Every save is checked twice: on the form as you type, and again when it is written.

- A **red** message blocks the save, for example a Client_ID that another row already uses. It says what
  to fix.
- A **yellow** message asks you to confirm, for example a name very close to an existing client. Tick the
  box if you are sure they are different.
- If someone else saves at the same moment, you'll be asked to save again. Nothing is half-saved.

Every change is recorded with who made it and when.
"""


def page() -> None:
    st.title("How it works")
    st.markdown(WHAT_IT_IS)
    st.subheader("Client_ID")
    st.markdown(CLIENT_ID)
    st.subheader("Status")
    st.markdown(STATUSES)
    st.subheader("Finding things")
    st.markdown(FINDING_THINGS)
    if data.is_editor():
        st.subheader("Editing")
        st.markdown(EDITING)
        st.subheader("Checks")
        st.markdown(CHECKS)
    else:
        st.caption("Only editors can change the registry. If something is wrong, tell an editor or check "
                   "whether it is already on the Problems page.")
