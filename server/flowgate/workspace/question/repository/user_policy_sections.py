"""Per-user policies, one per section of the policy layer.

A section is what the policy layer checks at one point of the work (R 3.1-3.2):

* ``qa``     -- before a question is registered. It is the former question policy (``user_question_policies``),
                moved here unchanged by migration 220.
* ``report`` -- before a report is submitted.
* ``test``   -- around a test card run. Only the slot exists: its text reaches the work AI, nothing checks it yet.

Each row keeps the text, an on/off value for the section's policy-AI check (``enabled``; NULL = the section default
below) and the AI that runs the check (``provider_id``; NULL = follow the review AI setting). Empty text means the
user wrote nothing for the section. The owner rule is unchanged (``question.policy.owner``).
"""
import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store, now_iso

TABLE = "user_policy_sections"
LEGACY_TABLE = "user_question_policies"
MAX_CHARS = 4000
SECTIONS = ("qa", "report", "test")
# The policy-AI check is on by default where it exists today (qa) and for the new report check, which only runs
# when the user wrote a report policy. The test section has no check yet, so it starts off.
DEFAULTS = {"qa": True, "report": True, "test": False}
_KEEP = object()

_s = tables.user_policy_sections.c
_q = tables.user_question_policies.c


def _check_section(section):
    if section not in SECTIONS:
        raise ValueError("policy_section_unknown")


def _empty(section):
    return {"section": section, "body": "", "enabled": DEFAULTS[section], "provider_id": None, "updated_at": None}


def _row(section, raw):
    if not raw:
        return _empty(section)
    enabled = raw.get("enabled")
    return {
        "section": section,
        "body": raw.get("body") or "",
        "enabled": DEFAULTS[section] if enabled is None else bool(int(enabled)),
        "provider_id": raw.get("provider_id") or None,
        "updated_at": raw.get("updated_at"),
    }


def _ready():
    return get_store().table_exists(TABLE)


def _legacy_qa(user_id):
    """A database that has not run migration 220 yet still reads the question policy where it was."""
    if not get_store().table_exists(LEGACY_TABLE):
        return None
    # SQLite keeps NULL in a text primary key and ``== None`` would match it: a missing user matches no row.
    owned = sa.null() if user_id is None else _q.user_id == user_id
    return get_store()._fetch_one(sa.select(_q.body, _q.updated_at).where(owned))


def get(user_id, section):
    _check_section(section)
    if not user_id:
        return _empty(section)
    if not _ready():
        return _row(section, _legacy_qa(user_id) if section == "qa" else None)
    return _row(section, get_store()._fetch_one(
        sa.select(_s.body, _s.enabled, _s.provider_id, _s.updated_at)
        .where(_s.user_id == user_id, _s.section == section)))


def get_all(user_id):
    """Every section in display order, an unsaved one with its defaults."""
    if not user_id or not _ready():
        return [get(user_id, section) for section in SECTIONS]
    rows = get_store()._fetch_all(
        sa.select(_s.section, _s.body, _s.enabled, _s.provider_id, _s.updated_at).where(_s.user_id == user_id))
    by_section = {row["section"]: row for row in rows}
    return [_row(section, by_section.get(section)) for section in SECTIONS]


def save(user_id, section, *, body=_KEEP, enabled=_KEEP, provider_id=_KEEP):
    """Update the given fields of one section; the others keep their saved (or default) values.

    One upsert that sets only the given columns, never read-modify-write: a text save and a settings auto-save of the
    same section that run at the same time each change their own fields, so neither undoes the other. ``enabled`` /
    ``provider_id`` None go back to the default (NULL).
    """
    _check_section(section)
    if not user_id:
        raise ValueError("policy_owner_required")
    fields = {}
    if body is not _KEEP:
        if not isinstance(body, str) or len(body) > MAX_CHARS:
            raise ValueError("question_policy_too_long" if section == "qa" else "policy_too_long")
        fields["body"] = body
    if enabled is not _KEEP:
        if enabled is not None and not isinstance(enabled, bool):
            raise ValueError("policy_enabled_invalid")
        fields["enabled"] = None if enabled is None else (1 if enabled else 0)
    if provider_id is not _KEEP:
        if provider_id is not None and (not isinstance(provider_id, str) or len(provider_id) > 191):
            raise ValueError("policy_provider_invalid")
        fields["provider_id"] = provider_id or None
    if not fields:
        return get(user_id, section)
    if not _ready():
        if section != "qa" or set(fields) != {"body"}:
            raise ValueError("policy_sections_unavailable")
        get_store()._execute(
            f"INSERT INTO {LEGACY_TABLE} (user_id, body, updated_at) VALUES (?, ?, ?) "
            "ON CONFLICT(user_id) DO UPDATE SET body = excluded.body, updated_at = excluded.updated_at",
            [user_id, fields["body"], now_iso()])
        return get(user_id, section)
    # a new row takes the defaults for what was not given (empty text, NULL settings)
    inserted = {"body": "", "enabled": None, "provider_id": None, **fields}
    updates = ", ".join(f"{name} = excluded.{name}" for name in ("body", "enabled", "provider_id") if name in fields)
    get_store()._execute(
        f"INSERT INTO {TABLE} (user_id, section, body, enabled, provider_id, updated_at) VALUES (?, ?, ?, ?, ?, ?) "
        f"ON CONFLICT(user_id, section) DO UPDATE SET {updates}, updated_at = excluded.updated_at",
        [user_id, section, inserted["body"], inserted["enabled"], inserted["provider_id"], now_iso()])
    return get(user_id, section)
