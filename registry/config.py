"""Names and fixed settings for the client registry."""
from __future__ import annotations

import os

PROJECT = "site-monitoring-421401"
LOCATION = "EU"
LIVE_DATASET = "client_registry"
DEV_DATASET = "client_registry_dev"

JOB_BOARDS = ("jobsgopublic", "lgjobs")
JOB_BOARD_VALUES = ("jobsgopublic", "lgjobs", "jobsgopublic,lgjobs")

# What a capture method's Client_ID holds:
#   id       the source's own ID (ATS account, Civil Service code). Required.
#   name     none: the source is matched on the employer's name as it sends it, so Client_ID stays blank
#            and the name must be unique across name-matched rows.
#   optional may be blank: the scraper sets the Jobiqo ID itself (or an ATS account if it posts through one).
KEY_TYPES = ("id", "name", "optional")

# The lists a new dataset starts with. They live in the capture_methods and output_feeds tables, and the
# editor adds to them on the Lists page; changing these only affects datasets created afterwards.
STARTING_CAPTURE_METHODS = {
    "API into ats": "id",
    "Feed into ats": "id",
    "Ats client": "id",
    "Civil service scrape": "id",
    "Tribepad api": "name",
    "All tribepad feed": "name",
    "MyJobsScotland": "name",
    "Individual scrape": "optional",
    "N8N": "optional",
}
STARTING_OUTPUT_FEEDS = (
    "JGP ATS",
    "JGP Scrape",
    "JGP | Falkland Island",
    "JGP Scrape | JGP Backfill (v3)",
    "JGP Scrape | My Jobs Scotland",
    "JGP scrape | Civil Service Jobs UK",
    "JGP scrape | JGP London",
    "JGP ATS Organic Feed",
    "JGP scrape | JGP Backfill",
    "JGP External ATS | Tribepad",
)

# A client's status. The registry holds no job data: people set the status (a new client starts as 'new'),
# and the feed health monitor reads it to know whether a client with no jobs is a problem.
CLIENT_STATUSES = {
    "new": "New",                          # just added: its jobs may not have started yet
    "active": "Active",                    # working with us
    "dormant": "Dormant",                  # still exists, not working with us now; may come back
    "merged": "Merged",                    # taken over by another organisation (an abolished council)
    "dissolved": "Dissolved",              # no longer exists
    "dissolved_posting": "Dissolved – still posting",   # closed on its register, but its jobs still arrive
}
GONE_STATUSES = ("merged", "dissolved")    # no jobs expected: no new mapping rows, left out of duplicates
NEW_REVIEW_DAYS = 90                       # a client still 'new' after this long is listed on Problems

SIMILAR_SHOW = 80     # similar names at or above this score are shown (part of a name counts: 'Wirral')
SIMILAR_LIMIT = 10    # at least this many are shown, more when more names contain every word typed
SIMILAR_MAX_SHOWN = 100  # a very short search ('Primary School') is cut here, with a note to type more
SIMILAR_CONFIRM = 92  # at or above this the user must confirm it is a different organisation

# Possible duplicates on the Problems page. Measured on the first load (10 Dec 2026): below 95 nearly
# every pair is two different organisations (a town and a longer town name, North / South of a county).
DUPLICATE_NAME_SCORE = 95
DUPLICATE_FILLER_WORDS = ("the", "ltd", "limited", "plc")
# Websites many different organisations share, so a shared one says nothing on its own.
SHARED_WEBSITES = ("gov.uk",)


def dataset() -> str:
    """The dataset this process works on. The live app sets REGISTRY_DATASET=client_registry."""
    return os.environ.get("REGISTRY_DATASET", DEV_DATASET)

# Whether a client pays (Stevie's fields, held in client_details): its tier, what the payment covers, and the
# contract dates. A client with no tier is organic.
TIERS = ("paid", "organic")
PAID_BASES = ("organisation", "advert")   # organisation: all its jobs are paid for; advert: it pays per advert
PAID_FIELDS = ("tier", "paid_basis", "paid_from", "paid_until")

# A client's HQ address, held in client_details.
HQ_FIELDS = ("hq_street", "hq_city", "hq_county", "hq_postcode", "hq_region", "hq_country", "hq_website")


def ds(dataset_name: str) -> str:
    """Fully qualified dataset for SQL: project.dataset."""
    return f"{PROJECT}.{dataset_name}"
