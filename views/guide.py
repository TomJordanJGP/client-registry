"""How it works: a short guide to the registry for everyone who uses it, editors' part shown to editors."""
from __future__ import annotations

import streamlit as st

from registry import config
from views import data

WHAT_IT_IS = """
The Client Registry is the one place that records **who our clients are** and **how each client's jobs
reach us**. It replaces the "Jobiqo Organisations" workbook: please don't keep a copy of that up to date.

It holds two lists:

- **Client list**: one row per organisation on Jobiqo: its Jobiqo ID and name, where its jobs go, its status,
  and what we know about it (type, ATS, paid tier and contract, HQ address).
- **Client mapping**: one row for each way a client's jobs come in. A council might post through an ATS
  (one row, with its ATS account number) and also appear in the Civil Service scrape (another row, with its
  Civil Service code). Each row has the name the source uses, a capture method and, for most methods, a
  Client_ID.
"""

FIELDS = """
Every field, what it is for, and where its value comes from. Editors change all of them on **Edit**.

**Client**

| Field | What it is for | Value |
|---|---|---|
| Jobiqo ID | The organisation on Jobiqo that the client's jobs go to | A number. Change it only to correct a wrong ID (Edit → Change Jobiqo ID) |
| Jobiqo name | The organisation's name, as it is on Jobiqo | Text. No two clients share a name |
| Job boards | Where its jobs appear | jobsgopublic, lgjobs or both |
| Output feed | Where its vacancies are meant to go | From the output feeds list (Lists) |
| Status | Whether it is working with us (see Status below) | New, Active, Dormant, Merged, Dissolved, Dissolved – still posting |
| Became | For a merged client: the client or clients it became, why, when, and a note | Chosen with the status |

**Organisation**

| Field | What it is for | Value |
|---|---|---|
| Government code | Its official ID: helps find duplicates and check the organisation still exists | A council's ONS code (E07000123), or a register ID for anyone else (URN: 146368; see Government codes below). Several are separated by "; " |
| Client type | What kind of body it is | From the client types list (Lists) |
| Council tier | Single, upper or lower tier | Fixed list: Single tier, Upper tier (two-tier), Lower tier (two-tier) |
| ATS platform | The recruitment system it uses | From the ATS platforms list (Lists) |
| Careers URL | Its own jobs page, however its jobs reach us. Essential for scrapes | A web address |

**Paid**

| Field | What it is for | Value |
|---|---|---|
| Tier | Decides the feed post-processing for its jobs | paid or organic; blank means not set yet |
| Paid basis | Whether it paid for all its jobs, or per advert | organisation or advert |
| Paid from, Paid until | The contract dates. Problems lists a paid client whose contract has ended | Dates |

**HQ address**

| Field | What it is for | Value |
|---|---|---|
| Street, City, County, Postcode | Where its head office is. The postcode helps find duplicates | Text |
| Region | The region of the head office | Fixed list: the English regions, Scotland, Wales, Northern Ireland, Republic of Ireland, Crown Dependency, Overseas Territory |
| Country | The country of the head office: the UK nation for UK clients | Fixed list: England, Scotland, Wales, Northern Ireland, Ireland, Jersey, Guernsey, Isle of Man, Falkland Islands, Gibraltar |
| Website | Its main website. Helps find duplicates | A web address |

**Client mapping** (one row per way a client's jobs reach us)

| Field | What it is for | Value |
|---|---|---|
| Client_ID | What the source sends to identify the employer: an ATS account or a Civil Service code | See Client_ID below |
| Name the source uses | The employer's name as the source sends it. Name-matched sources route on it | Text |
| Capture method | Where the jobs come from: an ATS (directly, via API, via a feed or via n8n), Civil Service Jobs, a scrape, the Tribepad feed, MyJobsScotland | From the capture methods list (Lists) |
| Client | The client these jobs go to. Blank while the employer is pending | A client |
| Mapping status | Active, pending (not set up yet) or retired (no longer used) | Set by the pages |

A client with two ways in (an ATS and the Civil Service scrape, say) has two mapping rows. The client list
shows all of a client's capture methods together.
"""

GOV_CODES = ("A council has its ONS code, such as E07000123. Anyone else has the ID from the register that covers them, written as the register's prefix, a colon and the number, such as URN: 146368. Where more than one register fits, the first in this list wins.\n\n| Prefix | Who it covers |\n|---|---|\n"
             + "\n".join(f"| {prefix} | {who} |" for prefix, who in config.GOV_ID_SCHEMES.items()))

CLIENT_ID = """
What goes in **Client_ID** depends on the capture method:

| Capture method matches on | Client_ID | Examples |
|---|---|---|
| The source's own ID | **Required**: the ATS account or Civil Service code | ATS, ATS (via API), ATS (via feed), ATS (via n8n), Civil service scrape |
| The employer's name | **Blank**: the source only sends a name, so the name must be unique among these rows | MyJobsScotland, Tribepad |
| Either | **Optional**: the scraper sets the Jobiqo ID itself, or an ATS account if it posts through one | Individual scrape |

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

**Changing things.** **Edit → Client** shows every field of a client on one form (client, organisation,
paid, HQ address) with one **Save changes** button, then its status, then *Change Jobiqo ID*. **Edit → Mapping
row** changes, moves or retires a mapping row. Each shows its last changes and who made them. A value from
before the lists existed is shown as *(not on the list)*: it is kept until you choose another.

**When a client merges**, set its status to Merged on Edit and choose what it became: one client, or more for
a split (Northamptonshire County Council became North and West Northamptonshire), with why (merged, or a
duplicate Jobiqo record), the date and a note. **When it dissolves**, set Dissolved. Either way its mapping rows
stay where they are and Problems lists them: on Edit, **Move all** sends them to the client it became, or
**Retire all** retires them. New mapping rows can't point to a merged or dissolved client.

**Possible duplicates.** On Problems, if a pair really are two organisations, press **Not a duplicate**.
It drops off the list; **Undo** (under *Marked as not duplicates*) puts it back.

**Lists.** The capture methods, output feeds, ATS platforms and client types the forms offer. New values
can be added there.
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
    st.subheader("The fields")
    st.markdown(FIELDS)
    st.subheader("Government codes")
    st.markdown(GOV_CODES)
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
