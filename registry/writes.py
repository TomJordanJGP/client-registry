"""Every change to the registry tables goes through here.

Each function runs ONE BigQuery transaction: update the lock row (so saves run one at a time), check the
rules, write, log the change. A failed check raises inside the transaction, BigQuery rolls the whole
transaction back, and the caller gets a RuleError with a message fit to show the user.
"""
from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from datetime import date

from google.api_core.exceptions import GoogleAPICallError
from google.cloud import bigquery

from . import config
from .bq import A, D, I, IA, S, render, run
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


CLIENT_CHANGED = ("(t.jobiqo_org_name IS DISTINCT FROM @c_name OR t.job_boards IS DISTINCT FROM @c_job_boards"
                  " OR t.output_feed IS DISTINCT FROM @c_output_feed)")


def update_client(cl: bigquery.Client, dataset: str, user: str, jobiqo_org_id: int, name: str,
                  job_boards: str | None, output_feed: str | None, details: dict | None = None) -> None:
    """Change a client's name (after it changed on Jobiqo), job boards and output feed and, when `details` is
    given, its client_details fields (any of config.DETAIL_FIELDS; see set_details), all in one save. Each table
    is changed and logged only where a value really changes."""
    body = _exists("client_list", "jobiqo_org_id = @c_jobiqo_org_id", "That client no longer exists.") \
        + CLIENT_CHECKS + LOG + f"""SELECT CURRENT_TIMESTAMP(), @user, 'client_list', CAST(jobiqo_org_id AS STRING),
  'edit', TO_JSON(t), TO_JSON(STRUCT(@c_name AS jobiqo_org_name, @c_job_boards AS job_boards,
                                    @c_output_feed AS output_feed))
FROM `{{ds}}.client_list` AS t WHERE jobiqo_org_id = @c_jobiqo_org_id AND {CLIENT_CHANGED};
UPDATE `{{ds}}.client_list` AS t
SET jobiqo_org_name = @c_name, name_key = @c_name_key, job_boards = @c_job_boards,
    output_feed = @c_output_feed, updated_at = CURRENT_TIMESTAMP(), updated_by = @user
WHERE jobiqo_org_id = @c_jobiqo_org_id AND {CLIENT_CHANGED};
"""
    params = _common(user) + _client_params(jobiqo_org_id, name, job_boards, output_feed)
    if details:
        fields = _detail_fields({jobiqo_org_id: details})
        body += _details_sql(fields)
        params += _details_params({jobiqo_org_id: details}, fields, "edit")
    _save(cl, dataset, body, params)


# How the save messages name each field that must come from a list.
LIST_WORDS = {"ats_platform": "an ATS platform", "client_type": "a client type", "council_tier": "a council tier",
              "hq_region": "an HQ region", "hq_country": "an HQ country", "tier": "paid or organic",
              "paid_basis": "a paid basis"}


def _detail_fields(details: dict[int, dict]) -> tuple[str, ...]:
    """The fields being saved: every row must give the same ones, all from config.DETAIL_FIELDS."""
    keys = {frozenset(d) for d in details.values()}
    if len(keys) != 1:
        raise ValueError("every client must give the same detail fields")
    unknown = sorted(next(iter(keys)) - set(config.DETAIL_FIELDS))
    if unknown:
        raise ValueError(f"not a detail field: {unknown}")
    return tuple(f for f in config.DETAIL_FIELDS if f in next(iter(keys)))


def _detail_checks(fields: tuple[str, ...]) -> str:
    """Rules for the values being saved (in the temp table details_new). A value that is not changing is never
    refused, so a client keeping an old value off the list can still have its other fields edited; Problems
    lists the old value."""
    def bad(f: str, condition: str, message: str) -> str:
        return _fail("EXISTS (SELECT 1 FROM details_new AS n LEFT JOIN `{ds}.client_details` AS t"
                     " ON t.jobiqo_org_id = n.jobiqo_org_id"
                     f" WHERE n.{f} IS NOT NULL AND n.{f} IS DISTINCT FROM t.{f} AND {condition})", message)
    out = ""
    for f in fields:
        if f in config.EDITABLE_LISTS:
            out += bad(f, f"n.{f} NOT IN (SELECT value FROM `{{ds}}.list_values` WHERE list_name = '{f}')",
                       f"Choose {LIST_WORDS[f]} from the list.")
        elif f in config.FIXED_LISTS:
            out += bad(f, f"n.{f} NOT IN UNNEST(@list_{f})", f"Choose {LIST_WORDS[f]} from the list.")
        elif f == "government_code":
            out += bad(f, "NOT REGEXP_CONTAINS(n.government_code, @gov_code_pattern)",
                       "A government code is an ONS code (E07000123) or a register ID (URN: 146368); separate several with a semicolon.")
        elif f in config.URL_FIELDS:
            out += bad(f, f"NOT REGEXP_CONTAINS(LOWER(n.{f}), r'^https?://[^ ]+$')",
                       "A web address starts with http:// or https:// and has no spaces.")
    if set(config.DATE_FIELDS) <= set(fields):
        out += _fail("EXISTS (SELECT 1 FROM details_new WHERE paid_from > paid_until)",
                     "Paid from is after paid until.")
    return out


def _details_sql(fields: tuple[str, ...]) -> str:
    """Save `fields` for the clients in @d_ids (blank = NULL): check, log real changes, update or insert."""
    new = []
    for f in fields:
        value = f"NULLIF(@d_{f}[OFFSET(o)], '')"
        new.append(f"CAST({value} AS DATE) AS {f}" if f in config.DATE_FIELDS else f"{value} AS {f}")
    of = lambda alias: "TO_JSON_STRING(STRUCT(" + ", ".join(f"{alias}.{f}" for f in fields) + "))"  # noqa: E731
    changed = f"(t.jobiqo_org_id IS NULL OR {of('t')} != {of('n')})"
    return ("CREATE TEMP TABLE details_new AS SELECT i AS jobiqo_org_id, " + ", ".join(new)
            + " FROM UNNEST(@d_ids) AS i WITH OFFSET o;\n"
            + _fail("EXISTS (SELECT 1 FROM details_new WHERE jobiqo_org_id NOT IN"
                    " (SELECT jobiqo_org_id FROM `{ds}.client_list`))",
                    "Some of these Jobiqo IDs are not in the client list.")
            + _detail_checks(fields) + LOG
            + f"""SELECT CURRENT_TIMESTAMP(), @user, 'client_details', CAST(n.jobiqo_org_id AS STRING), @d_action,
  TO_JSON(t), TO_JSON(STRUCT({", ".join(f"n.{f} AS {f}" for f in fields)}))
FROM details_new AS n LEFT JOIN `{{ds}}.client_details` AS t ON t.jobiqo_org_id = n.jobiqo_org_id
WHERE {changed};
UPDATE `{{ds}}.client_details` AS t
SET {", ".join(f"{f} = n.{f}" for f in fields)}, updated_at = CURRENT_TIMESTAMP(), updated_by = @user
FROM details_new AS n
WHERE n.jobiqo_org_id = t.jobiqo_org_id AND {changed};
INSERT INTO `{{ds}}.client_details` (jobiqo_org_id, {", ".join(fields)}, updated_at, updated_by)
SELECT n.*, CURRENT_TIMESTAMP(), @user FROM details_new AS n
WHERE n.jobiqo_org_id NOT IN (SELECT jobiqo_org_id FROM `{{ds}}.client_details`);
DROP TABLE details_new;
""")


def _details_params(details: dict[int, dict], fields: tuple[str, ...], action: str) -> list:
    def text(value) -> str:
        if value is None or (isinstance(value, float) and value != value):    # None or NaN: blank
            return ""
        return value.isoformat() if isinstance(value, date) else " ".join(str(value).split())
    ids = list(details)
    return ([IA("d_ids", ids), S("d_action", action), S("gov_code_pattern", config.GOV_CODE_PATTERN)]
            + [A(f"d_{f}", [text(details[i].get(f)) for i in ids]) for f in fields]
            + [A(f"list_{f}", values) for f, values in config.FIXED_LISTS.items()])


def set_details(cl: bigquery.Client, dataset: str, user: str, details: dict[int, dict],
                action: str = "edit") -> None:
    """Set client_details fields for many clients in one checked transaction (the tidy script uses it; the Edit
    page saves through update_client). Every client gives the same fields, each from config.DETAIL_FIELDS;
    a blank value becomes NULL, fields not given keep their value. Clients with no client_details row get one.
    Only real changes are logged, under `action`."""
    if not details:
        return
    fields = _detail_fields(details)
    _save(cl, dataset, _details_sql(fields), _common(user) + _details_params(details, fields, action))


# The client's successors as saved, and as asked for: JSON text (NULL when none) so the two can be compared.
SUCCESSORS_NOW = ("(SELECT TO_JSON_STRING(ARRAY_AGG(STRUCT(successor_id, change_type, effective_date, note)"
                  " ORDER BY successor_id)) FROM `{ds}.client_successors` WHERE jobiqo_org_id = @c_jobiqo_org_id)")
SUCCESSORS_NEW = ("(SELECT TO_JSON_STRING(ARRAY_AGG(STRUCT(s AS successor_id, @change_type AS change_type,"
                  " @effective_date AS effective_date, @note AS note) ORDER BY s)) FROM UNNEST(@successors) AS s)")


def set_client_status(cl: bigquery.Client, dataset: str, user: str, jobiqo_org_id: int, status: str,
                      successors: list[int] | None = None, change_type: str = "merged",
                      effective_date: date | None = None, note: str | None = None) -> None:
    """Change a client's status. A merged client must say what it became: one successor, or more for a split
    (config.CHANGE_TYPES). Calling this again with status 'merged' on a merged client changes its successors.
    Leaving 'merged' removes them. Mapping rows are not touched: Problems lists rows that point to a merged or
    dissolved client until an editor moves them (move_active_mappings) or retires them."""
    if status not in config.CLIENT_STATUSES:
        raise ValueError(status)
    if change_type not in config.CHANGE_TYPES:
        raise ValueError(change_type)
    successors = sorted({int(s) for s in successors or []})
    if successors and status != "merged":
        raise ValueError("only a merged client has successors")
    changed = f"{SUCCESSORS_NOW} IS DISTINCT FROM {SUCCESSORS_NEW}"
    body = _exists("client_list", "jobiqo_org_id = @c_jobiqo_org_id", "That client no longer exists.") \
        + _fail("@status != 'merged' AND EXISTS (SELECT 1 FROM `{ds}.client_list`"
                " WHERE jobiqo_org_id = @c_jobiqo_org_id AND status = @status)", "The client already has this status.") \
        + _fail("@status = 'merged' AND IFNULL(ARRAY_LENGTH(@successors), 0) = 0", "Choose the client or clients it became.") \
        + _fail("@c_jobiqo_org_id IN UNNEST(@successors)", "A client cannot be its own successor.") \
        + _fail("EXISTS (SELECT 1 FROM UNNEST(@successors) AS s WHERE s NOT IN (SELECT jobiqo_org_id FROM"
                " `{ds}.client_list` WHERE status NOT IN UNNEST(@gone_statuses)))",
                "Each client it became must be in the client list, and not merged or dissolved.") \
        + LOG + """SELECT CURRENT_TIMESTAMP(), @user, 'client_list', CAST(jobiqo_org_id AS STRING), 'status',
  TO_JSON(t), TO_JSON(STRUCT(@status AS status))
FROM `{ds}.client_list` AS t WHERE jobiqo_org_id = @c_jobiqo_org_id AND status != @status;
UPDATE `{ds}.client_list` SET status = @status, status_since = CURRENT_TIMESTAMP(),
  updated_at = CURRENT_TIMESTAMP(), updated_by = @user
WHERE jobiqo_org_id = @c_jobiqo_org_id AND status != @status;
""" + LOG + f"""SELECT CURRENT_TIMESTAMP(), @user, 'client_successors', CAST(@c_jobiqo_org_id AS STRING), 'successors',
  PARSE_JSON({SUCCESSORS_NOW}), PARSE_JSON({SUCCESSORS_NEW})
FROM UNNEST([1]) WHERE {changed};
DELETE FROM `{{ds}}.client_successors` WHERE jobiqo_org_id = @c_jobiqo_org_id AND {changed};
INSERT INTO `{{ds}}.client_successors` (jobiqo_org_id, successor_id, change_type, effective_date, note, added_at,
  added_by)
SELECT @c_jobiqo_org_id, s, @change_type, @effective_date, @note, CURRENT_TIMESTAMP(), @user
FROM UNNEST(@successors) AS s
WHERE NOT EXISTS (SELECT 1 FROM `{{ds}}.client_successors` WHERE jobiqo_org_id = @c_jobiqo_org_id);
"""
    _save(cl, dataset, body, _common(user) + [
        I("c_jobiqo_org_id", jobiqo_org_id), S("status", status), IA("successors", successors),
        S("change_type", change_type), D("effective_date", effective_date),
        S("note", " ".join((note or "").split()) or None)])


def move_active_mappings(cl: bigquery.Client, dataset: str, user: str, from_id: int, to_id: int) -> None:
    """Move every active mapping row of one client to another (a merged client's rows to its successor)."""
    body = _fail("@from_id = @to_id", "Choose a different client.") \
        + _exists("client_list", "jobiqo_org_id = @to_id AND status NOT IN UNNEST(@gone_statuses)",
                  "That client is not in the client list, or is merged or dissolved.") \
        + _exists("client_mapping", "jobiqo_org_id = @from_id AND status = 'active'",
                  "This client has no active mapping rows.") \
        + LOG + """SELECT CURRENT_TIMESTAMP(), @user, 'client_mapping', mapping_id, 'move', TO_JSON(t),
  TO_JSON(STRUCT(@to_id AS jobiqo_org_id))
FROM `{ds}.client_mapping` AS t WHERE jobiqo_org_id = @from_id AND status = 'active';
UPDATE `{ds}.client_mapping` SET jobiqo_org_id = @to_id, updated_at = CURRENT_TIMESTAMP(), updated_by = @user
WHERE jobiqo_org_id = @from_id AND status = 'active';
"""
    _save(cl, dataset, body, _common(user) + [I("from_id", from_id), I("to_id", to_id)])


def retire_active_mappings(cl: bigquery.Client, dataset: str, user: str, jobiqo_org_id: int) -> None:
    """Retire every active mapping row of one client (a dissolved client's ways in)."""
    body = _exists("client_mapping", "jobiqo_org_id = @c_jobiqo_org_id AND status = 'active'",
                   "This client has no active mapping rows.") \
        + LOG + """SELECT CURRENT_TIMESTAMP(), @user, 'client_mapping', mapping_id, 'retire', TO_JSON(t),
  TO_JSON(STRUCT('retired' AS status))
FROM `{ds}.client_mapping` AS t WHERE jobiqo_org_id = @c_jobiqo_org_id AND status = 'active';
UPDATE `{ds}.client_mapping` SET status = 'retired', updated_at = CURRENT_TIMESTAMP(), updated_by = @user
WHERE jobiqo_org_id = @c_jobiqo_org_id AND status = 'active';
"""
    _save(cl, dataset, body, _common(user) + [I("c_jobiqo_org_id", jobiqo_org_id)])


def change_jobiqo_id(cl: bigquery.Client, dataset: str, user: str, old_id: int, new_id: int) -> None:
    """Correct a client's Jobiqo ID. Its details, mapping rows (retired ones too), not-duplicate marks and
    successor links move with it. The change is logged under both IDs; older log entries stay under the old ID."""
    if int(new_id) <= 0:
        raise ValueError("a Jobiqo ID is a positive whole number")
    swap = lambda c: f"IF({c} = @old_id, @new_id, {c})"  # noqa: E731
    body = _exists("client_list", "jobiqo_org_id = @old_id", "That client no longer exists.") \
        + _fail("EXISTS (SELECT 1 FROM `{ds}.client_list` WHERE jobiqo_org_id = @new_id)",
                "This Jobiqo ID is already in the client list.") \
        + LOG + """VALUES
  (CURRENT_TIMESTAMP(), @user, 'client_list', CAST(@old_id AS STRING), 'change id',
   TO_JSON(STRUCT(@old_id AS jobiqo_org_id)), TO_JSON(STRUCT(@new_id AS jobiqo_org_id))),
  (CURRENT_TIMESTAMP(), @user, 'client_list', CAST(@new_id AS STRING), 'change id',
   TO_JSON(STRUCT(@old_id AS jobiqo_org_id)), TO_JSON(STRUCT(@new_id AS jobiqo_org_id)));
UPDATE `{ds}.client_list` SET jobiqo_org_id = @new_id, updated_at = CURRENT_TIMESTAMP(), updated_by = @user
WHERE jobiqo_org_id = @old_id;
UPDATE `{ds}.client_details` SET jobiqo_org_id = @new_id, updated_at = CURRENT_TIMESTAMP(), updated_by = @user
WHERE jobiqo_org_id = @old_id;
UPDATE `{ds}.client_mapping` SET jobiqo_org_id = @new_id, updated_at = CURRENT_TIMESTAMP(), updated_by = @user
WHERE jobiqo_org_id = @old_id;
UPDATE `{ds}.client_successors` SET jobiqo_org_id = @new_id WHERE jobiqo_org_id = @old_id;
UPDATE `{ds}.client_successors` SET successor_id = @new_id WHERE successor_id = @old_id;
""" + f"""UPDATE `{{ds}}.not_duplicates`
SET jobiqo_org_id_a = LEAST({swap('jobiqo_org_id_a')}, {swap('jobiqo_org_id_b')}),
    jobiqo_org_id_b = GREATEST({swap('jobiqo_org_id_a')}, {swap('jobiqo_org_id_b')})
WHERE @old_id IN (jobiqo_org_id_a, jobiqo_org_id_b);
"""
    _save(cl, dataset, body, _common(user) + [I("old_id", old_id), I("new_id", new_id)])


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


def rename_capture_method(cl: bigquery.Client, dataset: str, user: str, old: str, new: str,
                          key_type: str | None = None) -> None:
    """Rename a capture method on the list and on every mapping row that uses it, and optionally change its
    key type. Logged once for the list and once per mapping row."""
    if key_type is not None and key_type not in config.KEY_TYPES:
        raise ValueError(key_type)
    rows = "`{ds}.client_mapping` WHERE capture_method = @old"
    body = (_exists("capture_methods", "capture_method = @old", "That capture method is not on the list.")
            + _fail("@v = ''", "Enter a name.")
            + _fail("EXISTS (SELECT 1 FROM `{ds}.capture_methods` WHERE LOWER(capture_method) = LOWER(@v)"
                    " AND capture_method != @old)", "That capture method is already on the list.")
            + _fail(f"@key_type = 'id' AND EXISTS (SELECT 1 FROM {rows} AND status != 'retired'"
                    " AND client_id IS NULL)", "Some of its rows have no Client_ID, which this key type needs.")
            + _fail(f"@key_type = 'name' AND EXISTS (SELECT 1 FROM {rows} AND status != 'retired'"
                    " AND client_id IS NOT NULL)", "Some of its rows have a Client_ID, which this key type forbids.")
            + LOG + """SELECT CURRENT_TIMESTAMP(), @user, 'capture_methods', @old, 'rename',
  TO_JSON(STRUCT(capture_method, key_type)),
  TO_JSON(STRUCT(@v AS capture_method, IFNULL(@key_type, key_type) AS key_type))
FROM `{ds}.capture_methods` WHERE capture_method = @old;
""" + LOG + f"""SELECT CURRENT_TIMESTAMP(), @user, 'client_mapping', mapping_id, 'rename method',
  TO_JSON(STRUCT(capture_method)), TO_JSON(STRUCT(@v AS capture_method))
FROM {rows} AND @v != @old;
UPDATE `{{ds}}.capture_methods` SET capture_method = @v, key_type = IFNULL(@key_type, key_type)
WHERE capture_method = @old;
UPDATE `{{ds}}.client_mapping` SET capture_method = @v, updated_at = CURRENT_TIMESTAMP(), updated_by = @user
WHERE capture_method = @old AND @v != @old;
""")
    _save(cl, dataset, body, _common(user) + [S("old", old), S("v", " ".join(new.split())),
                                              S("key_type", key_type)])


def remove_capture_method(cl: bigquery.Client, dataset: str, user: str, name: str) -> None:
    """Take a capture method off the list. Only one that no mapping row has ever used (retired rows count),
    so no row or history points to a method that is gone. Not offered in the app."""
    body = (_exists("capture_methods", "capture_method = @v", "That capture method is not on the list.")
            + _fail("EXISTS (SELECT 1 FROM `{ds}.client_mapping` WHERE capture_method = @v)",
                    "Mapping rows use this capture method, so it stays on the list.")
            + LOG + """SELECT CURRENT_TIMESTAMP(), @user, 'capture_methods', @v, 'remove', TO_JSON(STRUCT(capture_method, key_type)), NULL
FROM `{ds}.capture_methods` WHERE capture_method = @v;
DELETE FROM `{ds}.capture_methods` WHERE capture_method = @v;
""")
    _save(cl, dataset, body, _common(user) + [S("v", name)])


def add_output_feed(cl: bigquery.Client, dataset: str, user: str, name: str) -> None:
    """Add an output feed to the list."""
    body = _fail("@v = ''", "Enter a name.") + _fail(
        "EXISTS (SELECT 1 FROM `{ds}.output_feeds` WHERE LOWER(output_feed) = LOWER(@v))",
        "That output feed is already on the list.") + """
INSERT INTO `{ds}.output_feeds` (output_feed, added_at, added_by) VALUES (@v, CURRENT_TIMESTAMP(), @user);
""" + LOG + """VALUES (CURRENT_TIMESTAMP(), @user, 'output_feeds', @v, 'add', NULL, TO_JSON(STRUCT(@v AS output_feed)));
"""
    _save(cl, dataset, body, _common(user) + [S("v", " ".join(name.split()))])


def add_list_value(cl: bigquery.Client, dataset: str, user: str, list_name: str, value: str) -> None:
    """Add a value to one of the lists in config.EDITABLE_LISTS (ATS platforms, client types)."""
    if list_name not in config.EDITABLE_LISTS:
        raise ValueError(list_name)
    body = _fail("@v = ''", "Enter a value.") + _fail(
        "EXISTS (SELECT 1 FROM `{ds}.list_values` WHERE list_name = @list_name AND LOWER(value) = LOWER(@v))",
        "That value is already on the list.") + """
INSERT INTO `{ds}.list_values` (list_name, value, added_at, added_by)
VALUES (@list_name, @v, CURRENT_TIMESTAMP(), @user);
""" + LOG + """VALUES (CURRENT_TIMESTAMP(), @user, 'list_values', CONCAT(@list_name, ': ', @v), 'add', NULL,
  TO_JSON(STRUCT(@list_name AS list_name, @v AS value)));
"""
    _save(cl, dataset, body, _common(user) + [S("list_name", list_name), S("v", " ".join(value.split()))])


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
    and dates (a blank one becomes NULL). A client NOT listed that was paid becomes organic, keeping its last paid
    basis and dates as history; any other unlisted client keeps its tier (organic, or blank: not set). Listed
    clients with no client_details row get one. Only real changes are logged."""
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
    changed = f"IF(t.jobiqo_org_id IS NULL, n.tier IS NOT NULL, {_PAID_OF('t')} != {_PAID_OF('n')})"
    fields = ", ".join(config.PAID_FIELDS)
    body = _fail("EXISTS (SELECT 1 FROM UNNEST(@p_ids) AS i WHERE i NOT IN"
                 " (SELECT jobiqo_org_id FROM `{ds}.client_list`))",
                 "Some of these Jobiqo IDs are not in the client list.") + f"""
CREATE TEMP TABLE paid_new AS
SELECT c.jobiqo_org_id, IF(p.jobiqo_org_id IS NULL, IF(d.tier = 'paid', 'organic', d.tier), p.tier) AS tier,
       {keep('paid_basis')}, {keep('paid_from')},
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
WHERE n.jobiqo_org_id NOT IN (SELECT jobiqo_org_id FROM `{{ds}}.client_details`) AND n.tier IS NOT NULL;
DROP TABLE paid_new;
"""
    ids = list(paid)
    text = lambda f: [str(paid[i].get(f) or "") for i in ids]  # noqa: E731
    _save(cl, dataset, body, _common(user) + [IA("p_ids", ids), A("p_tier", text("tier")),
                                              A("p_basis", text("paid_basis")), A("p_from", text("paid_from")),
                                              A("p_until", text("paid_until"))])
