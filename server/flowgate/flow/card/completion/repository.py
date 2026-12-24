"""Card completion store.

Migration 169_graph_card_completions.sql. One row per completion of a node attempt's result: the only source of "this
node is done" in a Graph run. The row is never deleted; its ``status`` tells what became of it:

    recorded    written (step ①), not yet the node's done
    applied     the node went done with it (step ②, in the same transaction as the done)
    superseded  an older verdict: the node's result / attempt / revision had moved, or the node was not in review any
                more — nothing was applied
    revoked     a Time Machine rewind took the node back after it; kept as history, never applied again

The idempotency key is ``(run_id, node_key, attempt_id, result_doc_id)``: it holds one live row, and a second writer of
the same key reads that row back (``insert``). ``generation`` numbers the key's rows (unique with the key): the key's
next row is written only by ``completion.record`` when its latest row was superseded by a newer revision of the same
result in the same attempt (a person's resubmission) — the earlier rows stay as history. ``attempt_id`` is '' for a
node run opened before migration 151.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Iterable, Optional

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store

TABLE = "graph_card_completions"
META_TABLE = "graph_card_completion_meta"
INSTALLED_AT = "installed_at"
ID_PREFIX = "cmp_"

RECORDED, APPLIED, SUPERSEDED, REVOKED = "recorded", "applied", "superseded", "revoked"
LIVE = (RECORDED, APPLIED)
TERMINAL = (SUPERSEDED, REVOKED)
STATUSES = (RECORDED, APPLIED, SUPERSEDED, REVOKED)

_c = tables.graph_card_completions.c
_meta = tables.graph_card_completion_meta.c
_evidence = tables.graph_card_completion_decisions.c
_COLUMNS = (_c.completion_id, _c.run_id, _c.group_id, _c.node_key, _c.attempt_id, _c.result_doc_id, _c.generation,
            _c.revision_no, _c.cause, _c.actor_kind, _c.actor_id, _c.requested_by, _c.verdict_id, _c.status,
            _c.status_reason, _c.created_at, _c.applied_at, _c.applied_event_seq, _c.status_changed_at)
_OLDEST_FIRST = (_c.created_at, _c.generation, _c.completion_id)


def now() -> str:
    """ISO 8601 UTC with milliseconds, like the Graph run rows (``layout_store.utc_now_ms``)."""
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def available() -> bool:
    """False until migration 169 is applied."""
    return get_store().table_exists(TABLE)


def attempt_key(attempt_id: Optional[str]) -> str:
    return str(attempt_id or "")


def _one(sql, params: Optional[list] = None) -> Optional[dict]:
    """``sql``: SQL text with its ``params``, or a SQLAlchemy statement, which holds its values."""
    row = get_store()._fetch_one(sql, params)
    return _with_decision(dict(row)) if row else None


def _all(sql, params: Optional[list] = None) -> list[dict]:
    return [_with_decision(dict(r)) for r in get_store()._fetch_all(sql, params) or []]


def _with_decision(row):
    if row.get("cause") == "human_approved" and get_store().table_exists("graph_card_completion_decisions"):
        evidence = get_store()._fetch_one(
            sa.select(_evidence.decision_id).where(_evidence.completion_id == row["completion_id"]))
        row["decision_id"] = evidence["decision_id"] if evidence else None
    return row


def by_id(completion_id: Optional[str]) -> Optional[dict]:
    if not completion_id or not available():
        return None
    return _one(sa.select(*_COLUMNS).where(_c.completion_id == completion_id))


def by_key(run_id: str, node_key: str, attempt_id: Optional[str], result_doc_id: str) -> Optional[dict]:
    """The key's latest row (its highest generation), or None."""
    if not available():
        return None
    return _one(sa.select(*_COLUMNS)
                .where(_c.run_id == run_id, _c.node_key == node_key, _c.attempt_id == attempt_key(attempt_id),
                       _c.result_doc_id == result_doc_id)
                .order_by(_c.generation.desc()).limit(1))


def live(run_id: str, node_key: str, attempt_id: Optional[str], result_doc_id: str) -> Optional[dict]:
    found = by_key(run_id, node_key, attempt_id, result_doc_id)
    return found if found is not None and found["status"] in LIVE else None


def of_node(run_id: str, node_key: str) -> list[dict]:
    """Every completion of the node in the run, oldest first."""
    if not available():
        return []
    return _all(sa.select(*_COLUMNS).where(_c.run_id == run_id, _c.node_key == node_key).order_by(*_OLDEST_FIRST))


def of_run(run_id: str) -> list[dict]:
    if not available():
        return []
    return _all(sa.select(*_COLUMNS).where(_c.run_id == run_id).order_by(*_OLDEST_FIRST))


def of_document(group_id: str, result_doc_id: str) -> list[dict]:
    if not available():
        return []
    return _all(sa.select(*_COLUMNS).where(_c.group_id == group_id, _c.result_doc_id == result_doc_id)
                .order_by(*_OLDEST_FIRST))


def recorded_of_group(group_id: str) -> list[dict]:
    """The Flow's rows still ``recorded`` (written, never applied nor settled), oldest first."""
    if not available():
        return []
    return _all(sa.select(*_COLUMNS).where(_c.group_id == group_id, _c.status == RECORDED).order_by(*_OLDEST_FIRST))


def has_any(run_id: str) -> bool:
    if not available():
        return False
    return _one(sa.select(_c.completion_id).where(_c.run_id == run_id).limit(1)) is not None


def insert(row: dict, generation: int = 0) -> tuple[dict, bool]:
    """Write the completion ``row`` (status ``recorded``) as the key's ``generation`` unless that generation exists
    already: ``(the key's latest row, created)``.

    The INSERT is isolated by a savepoint (``insert_isolated``): a unique violation — another writer of the same key and
    generation, committed first — undoes only it, and the caller's transaction goes on with the existing row."""
    store = get_store()
    completion_id = ID_PREFIX + uuid.uuid4().hex
    stamp = now()
    recorded = sa.insert(tables.graph_card_completions).values(
        completion_id=completion_id, run_id=row["run_id"], group_id=row["group_id"], node_key=row["node_key"],
        attempt_id=attempt_key(row.get("attempt_id")), result_doc_id=row["result_doc_id"], generation=int(generation),
        revision_no=row.get("revision_no"), cause=row["cause"], actor_kind=row["actor_kind"],
        actor_id=row.get("actor_id"), requested_by=row.get("requested_by"), verdict_id=row.get("verdict_id"),
        status=RECORDED, status_reason=None, created_at=stamp, applied_at=None, applied_event_seq=None,
        status_changed_at=stamp)
    with store.transaction():
        created = store.insert_isolated(recorded, None, "card_completion_insert")
        if created and row.get("decision_id"):
            store._execute(sa.insert(tables.graph_card_completion_decisions).values(
                completion_id=completion_id, decision_id=row["decision_id"]))
        found = by_key(row["run_id"], row["node_key"], row.get("attempt_id"), row["result_doc_id"])
    if found is None:
        raise AssertionError("card completion missed its row")
    return found, bool(created) and found["completion_id"] == completion_id


def set_status(completion_id: str, expected: Iterable[str], status: str, reason: Optional[str] = None,
               event_seq: Optional[int] = None) -> int:
    """Conditional status change (only from one of ``expected``); the rows changed (0 / 1)."""
    if status not in STATUSES:
        raise ValueError(status)
    olds = list(expected)
    stamp = now()
    applied = {"applied_at": stamp, "applied_event_seq": event_seq} if status == APPLIED else {}
    return get_store()._execute_affected(
        sa.update(tables.graph_card_completions)
        .where(_c.completion_id == completion_id, _c.status.in_(olds))
        .values(status=status, status_reason=reason, status_changed_at=stamp, **applied))


def revoke(run_id: str, node_keys: Iterable[str], reason: str) -> list[str]:
    """The live completions of ``node_keys`` in the run -> ``revoked`` (a Time Machine rewind); their ids."""
    keys = sorted(set(node_keys))
    if not keys or not available():
        return []
    rows = get_store()._fetch_all(
        sa.select(_c.completion_id).where(_c.run_id == run_id, _c.node_key.in_(keys), _c.status.in_(LIVE))
        .order_by(_c.created_at, _c.completion_id)) or []
    out = []
    for r in rows:
        if set_status(r["completion_id"], LIVE, REVOKED, reason) == 1:
            out.append(r["completion_id"])
    return out


# ── installation (the boundary between existing runs and runs of this service) ──

def installed_at() -> Optional[str]:
    if not get_store().table_exists(META_TABLE):
        return None
    row = _one(sa.select(_meta.meta_value).where(_meta.meta_key == INSTALLED_AT))
    return str(row["meta_value"]) if row and row.get("meta_value") else None


def ensure_installed(stamp: Optional[str] = None) -> Optional[str]:
    """Write ``installed_at`` once (the first server start with the service); the stored value."""
    store = get_store()
    if not store.table_exists(META_TABLE):
        return None
    if installed_at() is None:
        with store.transaction():
            store.insert_isolated(
                sa.insert(tables.graph_card_completion_meta).values(meta_key=INSTALLED_AT, meta_value=stamp or now()),
                None, "card_completion_installed")
    return installed_at()
