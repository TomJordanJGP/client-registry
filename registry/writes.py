"""Every change to the registry tables goes through here.

Each function runs ONE BigQuery transaction: update the lock row (so saves run one at a time), check the
rules, write, log the change. A failed check raises inside the transaction, BigQuery rolls the whole
transaction back, and the caller gets a RuleError with a message fit to show the user.
"""
from __future__ import annotations

import re
import uuid
from dataclasses import dataclass

from google.api_core.exceptions import GoogleAPICallError
from google.cloud import bigquery

from . import config
from .bq import A, I, IA, S, render, run
from .names import name_key


class RuleError(Exception):
    """A save was refused; str(error) is the reason in plain English."""


@dataclass(frozen=True)
class NewMapping:
    client_id: str | None      # blank for name-matched capture methods
    client_org_name: str
    capture_method: str


def _fail(condition: str, message: str) -> str:
    assert "'" not in message, "keep rule messages free of apostrophes (they sit in a SQL string)"
    return f"IF {condition} THEN RAISE USING MESSAGE = 'RULE: {message}'; END IF;\n"


def _exists(table: str, where: str, message: str) -> str:
    return _fail(f"NOT EXISTS (SELECT 1 FROM `{{ds}}.{table}` WHERE {where})", message)


CLIENT_CHECKS = (
    _fail("IFNULL(@c_job_boards, '') NOT IN UNNEST(@job_board_values)",
          "Choose jobsgopublic, lgjobs or both.")
    + _fail("@c_output_feed IS NOT NULL AND NOT EXISTS (SELECT 1 FROM `{ds}.output_feeds`"
            " WHERE output_feed = @c_output_feed)", "Choose an output feed from the list.")
    + _fail("EXISTS (SELECT 1 FROM `{ds}.client_list` "
            "WHERE name_key = @c_name_key AND jobiqo_org_id != @c_jobiqo_org_id)",
            "Another client already has this name.")
)

KEY_TYPE = "(SELECT key_type FROM `{ds}.capture_methods` WHERE capture_method = @m_capture_method)"

MAPPING_CHECKS = (
    _fail(f"{KEY_TYPE} IS NULL", "Choose a capture method from the list.")
    + _fail(f"@m_client_id IS NULL AND {KEY_TYPE} = 'id'", "This capture method needs a Client_ID.")
    + _fail(f"@m_client_id IS NOT NULL AND {KEY_TYPE} = 'name'",
            "For this capture method leave the Client_ID blank: the source is matched on its name.")
    + _fail("@m_client_key IS NOT NULL AND EXISTS (SELECT 1 FROM `{ds}.client_mapping`"
            " WHERE status != 'retired' AND client_key = @m_client_key AND mapping_id != @m_mapping_id)",
            "This Client_ID is already in the mapping.")
    + _fail(f"{KEY_TYPE} = 'name' AND EXISTS (SELECT 1 FROM `{{ds}}.client_mapping` AS o"
            " JOIN `{ds}.capture_methods` AS c ON c.capture_method = o.capture_method"
            " WHERE c.key_type = 'name' AND o.status != 'retired' AND o.name_key = @m_name_key"
            " AND o.mapping_id != @m_mapping_id)",
            "This name is already in the mapping for a source that matches on names.")
    + _fail("@m_jobiqo_org_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM `{ds}.client_list`"
            " WHERE jobiqo_org_id = @m_jobiqo_org_id)", "That client is not in the client list.")
    # A row may not be added to, or moved to, a merged or dissolved client. A row already pointing to one
    # can still be edited (Problems lists it until it is moved or retired).
    + _fail("@m_jobiqo_org_id IS NOT NULL AND EXISTS (SELECT 1 FROM `{ds}.client_list`"
            " WHERE jobiqo_org_id = @m_jobiqo_org_id AND status IN UNNEST(@gone_statuses))"
            " AND NOT EXISTS (SELECT 1 FROM `{ds}.client_mapping`"
            " WHERE mapping_id = @m_mapping_id AND jobiqo_org_id = @m_jobiqo_org_id)",
            "That client is merged or dissolved: map the source to the client that now has its jobs.")
)

LOG = "INSERT INTO `{ds}.change_log` (changed_at, changed_by, table_name, row_key, action, before, after)\n"


def _common(user: str) -> list:
    return [S("user", user), A("job_board_values", config.JOB_BOARD_VALUES),
            A("gone_statuses", config.GONE_STATUSES)]


def _client_params(jobiqo_org_id: int, name: str, job_boards: str | None,
                   output_feed: str | None) -> list:
    return [I("c_jobiqo_org_id", jobiqo_org_id), S("c_name", name.strip()),
            S("c_name_key", name_key(name)), S("c_job_boards", job_boards or None),
            S("c_output_feed", output_feed or None)]


def _mapping_params(mapping_id: str, client_id: str | None, name: str, capture_method: str,
                    jobiqo_org_id: int | None) -> list:
    client_id = (client_id or "").strip() or None
    return [S("m_mapping_id", mapping_id), S("m_client_id", client_id),
            S("m_client_key", name_key(client_id) or None), S("m_name", name.strip()),
            S("m_name_key", name_key(name)), S("m_capture_method", capture_method),
            I("m_jobiqo_org_id", jobiqo_org_id),
            S("m_status", "active" if jobiqo_org_id is not None else "pending")]


INSERT_MAPPING = MAPPING_CHECKS + """
INSERT INTO `{ds}.client_mapping` (mapping_id, client_id, client_key, client_org_name, name_key,
  capture_method, jobiqo_org_id, status, created_at, created_by, updated_at, updated_by)
VALUES (@m_mapping_id, @m_client_id, @m_client_key, @m_name, @m_name_key, @m_capture_method,
  @m_jobiqo_org_id, @m_status, CURRENT_TIMESTAMP(), @user, CURRENT_TIMESTAMP(), @user);
""" + LOG + """VALUES (CURRENT_TIMESTAMP(), @user, 'client_mapping', @m_mapping_id, 'add', NULL,
  TO_JSON(STRUCT(@m_client_id AS client_id, @m_name AS client_org_name, @m_capture_method AS capture_method,
                 @m_jobiqo_org_id AS jobiqo_org_id, @m_status AS status)));
"""

ACTIVATE = (
    _exists("client_mapping", "mapping_id = @p_mapping_id AND status = 'pending'",
            "That row is no longer pending.")
    + _exists("client_list", "jobiqo_org_id = @p_jobiqo_org_id AND status NOT IN UNNEST(@gone_statuses)",
              "That client is not in the client list, or is merged or dissolved.")
    + LOG + """SELECT CURRENT_TIMESTAMP(), @user, 'client_mapping', mapping_id, 'activate', TO_JSON(t),
  TO_JSON(STRUCT(@p_jobiqo_org_id AS jobiqo_org_id, 'active' AS status))
FROM `{ds}.client_mapping` AS t WHERE mapping_id = @p_mapping_id;
UPDATE `{ds}.client_mapping`
SET jobiqo_org_id = @p_jobiqo_org_id, status = 'active', updated_at = CURRENT_TIMESTAMP(), updated_by = @user
WHERE mapping_id = @p_mapping_id;
""")


def _save(cl: bigquery.Client, dataset: str, body: str, params: list) -> None:
    sql = render("BEGIN TRANSACTION;\n"
                 "UPDATE `{ds}.write_lock` SET locked_at = CURRENT_TIMESTAMP(), locked_by = @user"
                 " WHERE lock_id = 1;\n" + body + "COMMIT TRANSACTION;\n", dataset)
    used = [p for p in params if re.search(rf"@{p.name}\b", sql)]   # send only parameters the SQL uses
    try:
        run(cl, sql, used)
    except GoogleAPICallError as error:
        message = str(error)
        if "RULE: " in message:
            reason = re.split(r" at \[|\n", message.split("RULE: ", 1)[1])[0]
            raise RuleError(reason.strip()) from error
        if "concurrent" in message.lower():
            raise RuleError("Someone else saved a change at the same moment. Please save again.") from error
        raise


def add_client(cl: bigquery.Client, dataset: str, user: str, jobiqo_org_id: int, name: str,
               job_boards: str | None, output_feed: str | None, mapping: NewMapping | None = None,
               pending_mapping_id: str | None = None) -> None:
    """Add a client; optionally add its first mapping row, or take over a pending row (not both)."""
    if mapping and pending_mapping_id:
        raise ValueError("give a new mapping or a pending row, not both")
    body = CLIENT_CHECKS + _fail(
        "EXISTS (SELECT 1 FROM `{ds}.client_list` WHERE jobiqo_org_id = @c_jobiqo_org_id)",
        "This Jobiqo ID is already in the client list.") + """
INSERT INTO `{ds}.client_list` (jobiqo_org_id, jobiqo_org_name, name_key, job_boards, output_feed, status,
  status_since, created_at, created_by, updated_at, updated_by)
VALUES (@c_jobiqo_org_id, @c_name, @c_name_key, @c_job_boards, @c_output_feed, 'new',
  CURRENT_TIMESTAMP(), CURRENT_TIMESTAMP(), @user, CURRENT_TIMESTAMP(), @user);
""" + LOG + """VALUES (CURRENT_TIMESTAMP(), @user, 'client_list', CAST(@c_jobiqo_org_id AS STRING), 'add', NULL,
  TO_JSON(STRUCT(@c_jobiqo_org_id AS jobiqo_org_id, @c_name AS jobiqo_org_name,
                 @c_job_boards AS job_boards, @c_output_feed AS output_feed)));
"""
    params = _common(user) + _client_params(jobiqo_org_id, name, job_boards, output_feed)
    if mapping:
        body += INSERT_MAPPING
        params += _mapping_params(str(uuid.uuid4()), mapping.client_id, mapping.client_org_name,
                                  mapping.capture_method, jobiqo_org_id)
    if pending_mapping_id:
        body += ACTIVATE
        params += [S("p_mapping_id", pending_mapping_id), I("p_jobiqo_org_id", jobiqo_org_id)]
    _save(cl, dataset, body, params)


def add_mapping(cl: bigquery.Client, dataset: str, user: str, client_id: str | None, name: str,
                capture_method: str, jobiqo_org_id: int | None) -> str:
    """Add a mapping row; with no Jobiqo ID it is saved as pending. Returns its mapping_id."""
    mapping_id = str(uuid.uuid4())
    _save(cl, dataset, INSERT_MAPPING,
          _common(user) + _mapping_params(mapping_id, client_id, name, capture_method, jobiqo_org_id))
    return mapping_id


def activate_mapping(cl: bigquery.Client, dataset: str, user: str, mapping_id: str,
                     jobiqo_org_id: int) -> None:
    """Attach a pending row to an existing client."""
    _save(cl, dataset, ACTIVATE,
          _common(user) + [S("p_mapping_id", mapping_id), I("p_jobiqo_org_id", jobiqo_org_id)])


def update_client(cl: bigquery.Client, dataset: str, user: str, jobiqo_org_id: int, name: str,
                  job_boards: str | None, output_feed: str | None) -> None:
    """Change a client's name (after it changed on Jobiqo), job boards or output feed."""
    body = _exists("client_list", "jobiqo_org_id = @c_jobiqo_org_id", "That client no longer exists.") \
        + CLIENT_CHECKS + LOG + """SELECT CURRENT_TIMESTAMP(), @user, 'client_list', CAST(jobiqo_org_id AS STRING),
  'edit', TO_JSON(t), TO_JSON(STRUCT(@c_name AS jobiqo_org_name, @c_job_boards AS job_boards,
                                    @c_output_feed AS output_feed))
FROM `{ds}.client_list` AS t WHERE jobiqo_org_id = @c_jobiqo_org_id;
UPDATE `{ds}.client_list`
SET jobiqo_org_name = @c_name, name_key = @c_name_key, job_boards = @c_job_boards,
    output_feed = @c_output_feed, updated_at = CURRENT_TIMESTAMP(), updated_by = @user
WHERE jobiqo_org_id = @c_jobiqo_org_id;
"""
    _save(cl, dataset, body, _common(user) + _client_params(jobiqo_org_id, name, job_boards, output_feed))


def set_client_status(cl: bigquery.Client, dataset: str, user: str, jobiqo_org_id: int,
                      status: str) -> None:
    """Change a client's status (any status to any other). Mapping rows that point to a client made merged
    or dissolved are not touched: Problems lists them until an editor moves or retires them."""
    if status not in config.CLIENT_STATUSES:
        raise ValueError(status)
    body = _exists("client_list", "jobiqo_org_id = @c_jobiqo_org_id", "That client no longer exists.") \
        + _fail("EXISTS (SELECT 1 FROM `{ds}.client_list` WHERE jobiqo_org_id = @c_jobiqo_org_id"
                " AND status = @status)", "The client already has this status.") \
        + LOG + """SELECT CURRENT_TIMESTAMP(), @user, 'client_list', CAST(jobiqo_org_id AS STRING), 'status',
  TO_JSON(t), TO_JSON(STRUCT(@status AS status))
FROM `{ds}.client_list` AS t WHERE jobiqo_org_id = @c_jobiqo_org_id;
UPDATE `{ds}.client_list` SET status = @status, status_since = CURRENT_TIMESTAMP(),
  updated_at = CURRENT_TIMESTAMP(), updated_by = @user
WHERE jobiqo_org_id = @c_jobiqo_org_id;
"""
    _save(cl, dataset, body, _common(user) + [I("c_jobiqo_org_id", jobiqo_org_id), S("status", status)])


STATUS_UPDATES = "(SELECT i AS jobiqo_org_id, @s_statuses[OFFSET(o)] AS status FROM UNNEST(@s_ids) AS i WITH OFFSET o)"


def set_statuses(cl: bigquery.Client, dataset: str, user: str, statuses: dict[int, str]) -> None:
    """Set many clients' statuses in one transaction (the first status load). Each client whose status changes
    is logged like a single change; one that keeps its status only gets status_since if it had none."""
    bad = sorted({s for s in statuses.values() if s not in config.CLIENT_STATUSES})
    if bad:
        raise ValueError(f"not a client status: {bad}")
    if not statuses:
        return
    body = _fail("EXISTS (SELECT 1 FROM UNNEST(@s_ids) AS i WHERE i NOT IN"
                 " (SELECT jobiqo_org_id FROM `{ds}.client_list`))",
                 "Some of these Jobiqo IDs are not in the client list.") + LOG + f"""SELECT CURRENT_TIMESTAMP(), @user,
  'client_list', CAST(t.jobiqo_org_id AS STRING), 'status', TO_JSON(t), TO_JSON(STRUCT(n.status AS status))
FROM `{{ds}}.client_list` AS t JOIN {STATUS_UPDATES} AS n ON n.jobiqo_org_id = t.jobiqo_org_id
WHERE t.status != n.status;
UPDATE `{{ds}}.client_list` AS t
SET status = n.status, status_since = CURRENT_TIMESTAMP(), updated_at = CURRENT_TIMESTAMP(), updated_by = @user
FROM {STATUS_UPDATES} AS n
WHERE n.jobiqo_org_id = t.jobiqo_org_id AND t.status != n.status;
UPDATE `{{ds}}.client_list` AS t SET status_since = CURRENT_TIMESTAMP()
FROM {STATUS_UPDATES} AS n
WHERE n.jobiqo_org_id = t.jobiqo_org_id AND t.status_since IS NULL;
"""
    ids = list(statuses)
    _save(cl, dataset, body, _common(user) + [IA("s_ids", ids), A("s_statuses", [statuses[i] for i in ids])])


def update_mapping(cl: bigquery.Client, dataset: str, user: str, mapping_id: str, client_id: str | None,
                   name: str, capture_method: str, jobiqo_org_id: int | None) -> None:
    """Change a mapping row, including moving it to another client. Pending rows use activate_mapping."""
    body = _exists("client_mapping", "mapping_id = @m_mapping_id AND status != 'retired'",
                   "That mapping row no longer exists.") \
        + _fail("@m_jobiqo_org_id IS NOT NULL AND EXISTS (SELECT 1 FROM `{ds}.client_mapping`"
                " WHERE mapping_id = @m_mapping_id AND status = 'pending')",
                "Use the Pending page to set up a pending row.") \
        + _fail("@m_jobiqo_org_id IS NULL AND EXISTS (SELECT 1 FROM `{ds}.client_mapping`"
                " WHERE mapping_id = @m_mapping_id AND status = 'active')",
                "An active row must point to a client.") \
        + MAPPING_CHECKS + LOG + """SELECT CURRENT_TIMESTAMP(), @user, 'client_mapping', mapping_id, 'edit', TO_JSON(t),
  TO_JSON(STRUCT(@m_client_id AS client_id, @m_name AS client_org_name, @m_capture_method AS capture_method,
                 @m_jobiqo_org_id AS jobiqo_org_id))
FROM `{ds}.client_mapping` AS t WHERE mapping_id = @m_mapping_id;
UPDATE `{ds}.client_mapping`
SET client_id = @m_client_id, client_key = @m_client_key, client_org_name = @m_name, name_key = @m_name_key,
    capture_method = @m_capture_method, jobiqo_org_id = @m_jobiqo_org_id,
    updated_at = CURRENT_TIMESTAMP(), updated_by = @user
WHERE mapping_id = @m_mapping_id;
"""
    params = _common(user) + _mapping_params(mapping_id, client_id, name, capture_method, jobiqo_org_id)
    _save(cl, dataset, body, params)


def retire_mapping(cl: bigquery.Client, dataset: str, user: str, mapping_id: str) -> None:
    body = _exists("client_mapping", "mapping_id = @m_mapping_id AND status != 'retired'",
                   "That mapping row no longer exists.") + LOG + """SELECT CURRENT_TIMESTAMP(), @user,
  'client_mapping', mapping_id, 'retire', TO_JSON(t), TO_JSON(STRUCT('retired' AS status))
FROM `{ds}.client_mapping` AS t WHERE mapping_id = @m_mapping_id;
UPDATE `{ds}.client_mapping` SET status = 'retired', updated_at = CURRENT_TIMESTAMP(), updated_by = @user
WHERE mapping_id = @m_mapping_id;
"""
    _save(cl, dataset, body, _common(user) + [S("m_mapping_id", mapping_id)])


def add_capture_method(cl: bigquery.Client, dataset: str, user: str, name: str, key_type: str) -> None:
    """Add a capture method to the list. key_type is one of config.KEY_TYPES."""
    if key_type not in config.KEY_TYPES:
        raise ValueError(key_type)
    body = _fail("@v = ''", "Enter a name.") + _fail(
        "EXISTS (SELECT 1 FROM `{ds}.capture_methods` WHERE LOWER(capture_method) = LOWER(@v))",
        "That capture method is already on the list.") + """
INSERT INTO `{ds}.capture_methods` (capture_method, key_type, added_at, added_by)
VALUES (@v, @key_type, CURRENT_TIMESTAMP(), @user);
""" + LOG + """VALUES (CURRENT_TIMESTAMP(), @user, 'capture_methods', @v, 'add', NULL,
  TO_JSON(STRUCT(@v AS capture_method, @key_type AS key_type)));
"""
    _save(cl, dataset, body, _common(user) + [S("v", " ".join(name.split())), S("key_type", key_type)])


def add_output_feed(cl: bigquery.Client, dataset: str, user: str, name: str) -> None:
    """Add an output feed to the list."""
    body = _fail("@v = ''", "Enter a name.") + _fail(
        "EXISTS (SELECT 1 FROM `{ds}.output_feeds` WHERE LOWER(output_feed) = LOWER(@v))",
        "That output feed is already on the list.") + """
INSERT INTO `{ds}.output_feeds` (output_feed, added_at, added_by) VALUES (@v, CURRENT_TIMESTAMP(), @user);
""" + LOG + """VALUES (CURRENT_TIMESTAMP(), @user, 'output_feeds', @v, 'add', NULL, TO_JSON(STRUCT(@v AS output_feed)));
"""
    _save(cl, dataset, body, _common(user) + [S("v", " ".join(name.split()))])


def mark_not_duplicate(cl: bigquery.Client, dataset: str, user: str, jobiqo_org_id_a: int,
                       jobiqo_org_id_b: int) -> None:
    """Record that two clients are different organisations, so they stop showing as possible duplicates."""
    a, b = sorted((int(jobiqo_org_id_a), int(jobiqo_org_id_b)))
    if a == b:
        raise ValueError("a client cannot be a duplicate of itself")
    body = _fail("(SELECT COUNT(*) FROM `{ds}.client_list` WHERE jobiqo_org_id IN (@a, @b)) < 2",
                 "One of these clients is no longer in the client list.") + _fail(
        "EXISTS (SELECT 1 FROM `{ds}.not_duplicates` WHERE jobiqo_org_id_a = @a AND jobiqo_org_id_b = @b)",
        "These clients are already marked as not duplicates.") + """
INSERT INTO `{ds}.not_duplicates` (jobiqo_org_id_a, jobiqo_org_id_b, marked_at, marked_by)
VALUES (@a, @b, CURRENT_TIMESTAMP(), @user);
""" + LOG + """VALUES (CURRENT_TIMESTAMP(), @user, 'not_duplicates', CONCAT(CAST(@a AS STRING), '-', CAST(@b AS STRING)),
  'add', NULL, TO_JSON(STRUCT(@a AS jobiqo_org_id_a, @b AS jobiqo_org_id_b)));
"""
    _save(cl, dataset, body, _common(user) + [I("a", a), I("b", b)])


def unmark_not_duplicate(cl: bigquery.Client, dataset: str, user: str, jobiqo_org_id_a: int,
                         jobiqo_org_id_b: int) -> None:
    """Undo mark_not_duplicate: the pair shows as a possible duplicate again (if it still looks like one)."""
    a, b = sorted((int(jobiqo_org_id_a), int(jobiqo_org_id_b)))
    body = _exists("not_duplicates", "jobiqo_org_id_a = @a AND jobiqo_org_id_b = @b",
                   "These clients are no longer marked as not duplicates.") + LOG + """SELECT CURRENT_TIMESTAMP(),
  @user, 'not_duplicates', CONCAT(CAST(@a AS STRING), '-', CAST(@b AS STRING)), 'remove', TO_JSON(t), NULL
FROM `{ds}.not_duplicates` AS t WHERE jobiqo_org_id_a = @a AND jobiqo_org_id_b = @b;
DELETE FROM `{ds}.not_duplicates` WHERE jobiqo_org_id_a = @a AND jobiqo_org_id_b = @b;
"""
    _save(cl, dataset, body, _common(user) + [I("a", a), I("b", b)])


# The addresses being saved, one row per client: parallel arrays, blank = NULL (array parameters can't hold NULLs).
HQ_ROWS = ("(SELECT i AS jobiqo_org_id, "
           + ", ".join(f"NULLIF(@h_{f}[OFFSET(o)], '') AS {f}" for f in config.HQ_FIELDS)
           + " FROM UNNEST(@h_ids) AS i WITH OFFSET o)")
_HQ_OF = lambda alias: "TO_JSON_STRING(STRUCT(" + ", ".join(f"{alias}.{f}" for f in config.HQ_FIELDS) + "))"  # noqa: E731


def set_hq_addresses(cl: bigquery.Client, dataset: str, user: str,
                     addresses: dict[int, dict[str, str | None]]) -> None:
    """Set many clients' HQ addresses in one transaction. Each address replaces all seven HQ fields (a field
    left out or blank becomes NULL). Clients with no client_details row get one. Only real changes are logged."""
    unknown = sorted({k for a in addresses.values() for k in a} - set(config.HQ_FIELDS))
    if unknown:
        raise ValueError(f"not an HQ field: {unknown}")
    if not addresses:
        return
    changed = f"(t.jobiqo_org_id IS NULL OR {_HQ_OF('t')} != {_HQ_OF('n')})"
    body = _fail("EXISTS (SELECT 1 FROM UNNEST(@h_ids) AS i WHERE i NOT IN"
                 " (SELECT jobiqo_org_id FROM `{ds}.client_list`))",
                 "Some of these Jobiqo IDs are not in the client list.") + LOG + f"""SELECT CURRENT_TIMESTAMP(), @user,
  'client_details', CAST(n.jobiqo_org_id AS STRING), 'hq', TO_JSON(t),
  TO_JSON(STRUCT({", ".join(f"n.{f} AS {f}" for f in config.HQ_FIELDS)}))
FROM {HQ_ROWS} AS n LEFT JOIN `{{ds}}.client_details` AS t ON t.jobiqo_org_id = n.jobiqo_org_id
WHERE {changed};
UPDATE `{{ds}}.client_details` AS t
SET {", ".join(f"{f} = n.{f}" for f in config.HQ_FIELDS)}, updated_at = CURRENT_TIMESTAMP(), updated_by = @user
FROM {HQ_ROWS} AS n
WHERE n.jobiqo_org_id = t.jobiqo_org_id AND {changed};
INSERT INTO `{{ds}}.client_details` (jobiqo_org_id, {", ".join(config.HQ_FIELDS)}, updated_at, updated_by)
SELECT n.*, CURRENT_TIMESTAMP(), @user FROM {HQ_ROWS} AS n
WHERE n.jobiqo_org_id NOT IN (SELECT jobiqo_org_id FROM `{{ds}}.client_details`);
"""
    ids = list(addresses)
    params = [IA("h_ids", ids)] + [A(f"h_{f}", [(addresses[i].get(f) or "").strip() for i in ids])
                                   for f in config.HQ_FIELDS]
    _save(cl, dataset, body, _common(user) + params)


_PAID_OF = lambda alias: "TO_JSON_STRING(STRUCT(" + ", ".join(f"{alias}.{f}" for f in config.PAID_FIELDS) + "))"  # noqa: E731


def set_paid(cl: bigquery.Client, dataset: str, user: str, paid: dict[int, dict]) -> None:
    """Load the full list of clients' paid fields in one transaction: each listed client gets its tier, paid basis
    and dates (a blank one becomes NULL); every client NOT listed becomes organic, keeping its last paid basis and
    dates as history. Clients with no client_details row get one. Only real changes are logged."""
    for jid, p in paid.items():
        if set(p) - set(config.PAID_FIELDS) or p.get("tier") not in config.TIERS:
            raise ValueError(f"{jid}: paid fields must be {config.PAID_FIELDS} with tier in {config.TIERS}")
        if p.get("paid_basis") not in (None, *config.PAID_BASES):
            raise ValueError(f"{jid}: paid basis must be one of {config.PAID_BASES}")
        if p.get("paid_from") and p.get("paid_until") and p["paid_from"] > p["paid_until"]:
            raise ValueError(f"{jid}: paid from is after paid until")
    rows = ("(SELECT i AS jobiqo_org_id, @p_tier[OFFSET(o)] AS tier, NULLIF(@p_basis[OFFSET(o)], '') AS paid_basis,"
            " CAST(NULLIF(@p_from[OFFSET(o)], '') AS DATE) AS paid_from,"
            " CAST(NULLIF(@p_until[OFFSET(o)], '') AS DATE) AS paid_until FROM UNNEST(@p_ids) AS i WITH OFFSET o)")
    keep = lambda f: f"IF(p.jobiqo_org_id IS NULL, d.{f}, p.{f}) AS {f}"  # noqa: E731
    changed = f"(t.jobiqo_org_id IS NULL OR {_PAID_OF('t')} != {_PAID_OF('n')})"
    fields = ", ".join(config.PAID_FIELDS)
    body = _fail("EXISTS (SELECT 1 FROM UNNEST(@p_ids) AS i WHERE i NOT IN"
                 " (SELECT jobiqo_org_id FROM `{ds}.client_list`))",
                 "Some of these Jobiqo IDs are not in the client list.") + f"""
CREATE TEMP TABLE paid_new AS
SELECT c.jobiqo_org_id, IFNULL(p.tier, 'organic') AS tier, {keep('paid_basis')}, {keep('paid_from')},
       {keep('paid_until')}
FROM `{{ds}}.client_list` AS c
LEFT JOIN {rows} AS p ON p.jobiqo_org_id = c.jobiqo_org_id
LEFT JOIN `{{ds}}.client_details` AS d ON d.jobiqo_org_id = c.jobiqo_org_id;
""" + LOG + f"""SELECT CURRENT_TIMESTAMP(), @user, 'client_details', CAST(n.jobiqo_org_id AS STRING), 'paid', TO_JSON(t),
  TO_JSON(STRUCT({", ".join(f"n.{f} AS {f}" for f in config.PAID_FIELDS)}))
FROM paid_new AS n LEFT JOIN `{{ds}}.client_details` AS t ON t.jobiqo_org_id = n.jobiqo_org_id
WHERE {changed};
UPDATE `{{ds}}.client_details` AS t
SET {", ".join(f"{f} = n.{f}" for f in config.PAID_FIELDS)}, updated_at = CURRENT_TIMESTAMP(), updated_by = @user
FROM paid_new AS n
WHERE n.jobiqo_org_id = t.jobiqo_org_id AND {changed};
INSERT INTO `{{ds}}.client_details` (jobiqo_org_id, {fields}, updated_at, updated_by)
SELECT n.*, CURRENT_TIMESTAMP(), @user FROM paid_new AS n
WHERE n.jobiqo_org_id NOT IN (SELECT jobiqo_org_id FROM `{{ds}}.client_details`);
DROP TABLE paid_new;
"""
    ids = list(paid)
    text = lambda f: [str(paid[i].get(f) or "") for i in ids]  # noqa: E731
    _save(cl, dataset, body, _common(user) + [IA("p_ids", ids), A("p_tier", text("tier")),
                                              A("p_basis", text("paid_basis")), A("p_from", text("paid_from")),
                                              A("p_until", text("paid_until"))])
