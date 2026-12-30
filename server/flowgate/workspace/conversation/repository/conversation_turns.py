"""Persistence primitives for append-only conversation turns.

Statements are SQLAlchemy Core.  The ON CONFLICT writes and the insert that computes its
own seq are SQL text in the canonical SQLite dialect, which FlowGateStore translates.
Transaction ownership stays with callers so a unique violation can be rolled back before
PostgreSQL is queried again.
"""
from __future__ import annotations

import hashlib
from datetime import datetime, timedelta, timezone
from typing import Optional

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store, now_iso

_t = tables.conversation_turns.c
_p = tables.conversation_participants.c
_c = tables.conversation_docs.c
_d = tables.documents.c

PARTICIPANT_KEY_MAX = 160
MIGRATION_LOCK_TTL_SECONDS = 600
_JST = timezone(timedelta(hours=9))


def compose_participant_key(prefix: str, identity: str) -> str:
    """Build a deterministic, MySQL-index-safe participant key."""
    full = f"{prefix}:{identity}"
    if len(full) <= PARTICIPANT_KEY_MAX:
        return full
    digest = hashlib.sha256(full.encode("utf-8")).hexdigest()[:12]
    return f"{full[:PARTICIPANT_KEY_MAX - 13]}~{digest}"


def _held_by(owner: Optional[str]):
    # The column is nullable and ``== None`` would match a stored NULL: a missing owner matches no row.
    return sa.null() if owner is None else _c.lock_owner == owner


def current_head_seq(doc_id: str) -> int:
    row = get_store()._fetch_one(
        sa.select(sa.func.coalesce(sa.func.max(_t.seq), 0).label("head_seq")).where(_t.doc_id == doc_id)
    )
    return int((row or {}).get("head_seq") or 0)


def recent_chat(group_id: str, user_id: Optional[str]) -> Optional[str]:
    """The chat (CH) of a Flow with the newest turn, one of ``user_id``'s own first; a chat without turns counts from
    when it was made. None for a Flow without a chat."""
    # Both columns are nullable: a missing user owns no chat and a missing Flow has none.
    owned = sa.null() if user_id is None else _d.owner_id == user_id
    in_flow = sa.null() if group_id is None else _d.group_id == group_id
    last_at = sa.func.coalesce(sa.func.max(_t.created_at), sa.func.max(_d.created_at)).label("last_at")
    own = sa.func.max(sa.case((owned, 1), else_=0)).label("own")
    row = get_store()._fetch_one(
        sa.select(_d.doc_id, last_at, own).select_from(tables.documents)
        .outerjoin(tables.conversation_turns, _t.doc_id == _d.doc_id)
        .where(in_flow, _d.type_code == 'CH').group_by(_d.doc_id)
        .order_by(own.desc(), last_at.desc(), _d.doc_id.desc()).limit(1)
    )
    return (row or {}).get("doc_id")


def get_turn(doc_id: str, seq: int) -> Optional[dict]:
    return get_store()._fetch_one(
        sa.select(tables.conversation_turns).where(_t.doc_id == doc_id, _t.seq == seq)
    )


def get_turn_by_idempotency_hash(doc_id: str, idempotency_hash: str) -> Optional[dict]:
    return get_store()._fetch_one(
        sa.select(tables.conversation_turns)
        .where(_t.doc_id == doc_id, _t.idempotency_hash == idempotency_hash)
    )


def list_turns(doc_id: str) -> list[dict]:
    return get_store()._fetch_all(
        sa.select(tables.conversation_turns).where(_t.doc_id == doc_id).order_by(_t.seq)
    )


def count_turns(doc_id: str) -> int:
    row = get_store()._fetch_one(
        sa.select(sa.func.count().label("total")).select_from(tables.conversation_turns).where(_t.doc_id == doc_id)
    )
    return int((row or {}).get("total") or 0)


def fetch_turns_after(doc_id: str, after_seq: int, limit: int) -> list[dict]:
    """Forward page.  Callers pass limit+1 so "is there more" needs no second query."""
    # ``> None`` is an error in SQLAlchemy; in SQL it matches no row.
    newer = sa.null() if after_seq is None else _t.seq > after_seq
    return get_store()._fetch_all(
        sa.select(tables.conversation_turns).where(_t.doc_id == doc_id, newer)
        .order_by(_t.seq).limit(limit)
    )


def fetch_turns_before(doc_id: str, before_seq: int, limit: int) -> list[dict]:
    """Backward page (scroll-up).  Rows come back newest-first; the caller reverses."""
    # As above: a missing position matches no row.
    older = sa.null() if before_seq is None else _t.seq < before_seq
    return get_store()._fetch_all(
        sa.select(tables.conversation_turns).where(_t.doc_id == doc_id, older)
        .order_by(_t.seq.desc()).limit(limit)
    )


def first_turns(doc_id: str, limit: int) -> list[dict]:
    return fetch_turns_after(doc_id, 0, limit)


def latest_user_locale(doc_id: str) -> Optional[str]:
    """The locale of the newest person turn (a FlowGate turn speaks it)."""
    row = get_store()._fetch_one(
        sa.select(_t.locale).where(_t.doc_id == doc_id, _t.speaker == 'user')
        .order_by(_t.seq.desc()).limit(1)
    )
    return (row or {}).get("locale")


def newest_user_seq(doc_id: str, after_seq: int, upto_seq: int) -> int:
    """The newest message of a person after ``after_seq`` and up to ``upto_seq`` that is not deleted; 0 without one."""
    row = get_store()._fetch_one(
        sa.select(sa.func.max(_t.seq).label("seq")).where(
            _t.doc_id == doc_id, _t.speaker == 'user', _t.deleted_at.is_(None),
            _t.seq > int(after_seq), _t.seq <= int(upto_seq))
    )
    return int((row or {}).get("seq") or 0)


def oldest_unread_user_seq(doc_id: str, seqs: list[int]) -> Optional[int]:
    """The oldest of ``seqs`` that is a person's message, not deleted, and that no AI turn has read; None without one.

    An AI turn read up to its ``based_on_seq``."""
    if not seqs:
        return None
    read = (sa.select(sa.func.coalesce(sa.func.max(_t.based_on_seq), 0))
            .where(_t.doc_id == doc_id, _t.speaker == 'ai', _t.deleted_at.is_(None)).scalar_subquery())
    row = get_store()._fetch_one(
        sa.select(sa.func.min(_t.seq).label("seq")).where(
            _t.doc_id == doc_id, _t.speaker == 'user', _t.deleted_at.is_(None),
            _t.seq.in_([int(seq) for seq in seqs]), _t.seq > read)
    )
    value = (row or {}).get("seq")
    return int(value) if value is not None else None


def insert_turn_with_next_seq(
    *,
    doc_id: str,
    speaker: str,
    participant_key: str,
    display_name: Optional[str],
    locale: Optional[str],
    body: str,
    body_hash: str,
    based_on_seq: int,
    source_run_id: Optional[str],
    idempotency_key: str,
    idempotency_hash: str,
    created_at: str,
) -> dict:
    """Allocate the next per-document sequence and insert it in one statement.

    Deliberately has no ON CONFLICT/IGNORE clause.  A uniqueness error is the signal
    that the outer service must roll back and retry in a fresh transaction.
    """
    store = get_store()
    store._execute(
        "INSERT INTO conversation_turns "
        "(doc_id, seq, speaker, participant_key, display_name, locale, body, body_hash, "
        "based_on_seq, stale_since_seq, source_run_id, idempotency_key, "
        "idempotency_hash, created_at) "
        "SELECT ?, COALESCE(MAX(seq), 0) + 1, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?, ?, ? "
        "FROM conversation_turns WHERE doc_id = ?",
        [
            doc_id, speaker, participant_key, display_name, locale, body, body_hash,
            based_on_seq, source_run_id, idempotency_key, idempotency_hash,
            created_at, doc_id,
        ],
    )
    row = get_turn_by_idempotency_hash(doc_id, idempotency_hash)
    if row is None:
        raise RuntimeError("conversation turn insert produced no row")
    return row


def insert_migrated_turn(
    *, doc_id: str, seq: int, speaker: str, participant_key: str,
    display_name: Optional[str], locale: Optional[str], body: str,
    body_hash: str, based_on_seq: int, idempotency_key: str,
    idempotency_hash: str, created_at: str,
) -> dict:
    get_store()._execute(sa.insert(tables.conversation_turns).values(
        doc_id=doc_id, seq=seq, speaker=speaker, participant_key=participant_key, display_name=display_name,
        locale=locale, body=body, body_hash=body_hash, based_on_seq=based_on_seq, stale_since_seq=None,
        source_run_id=None, idempotency_key=idempotency_key, idempotency_hash=idempotency_hash,
        created_at=created_at))
    row = get_turn(doc_id, seq)
    if row is None:
        raise RuntimeError("migrated conversation turn insert produced no row")
    return row


def compute_stale_since(
    doc_id: str, based_on_seq: int, assigned_seq: int, participant_key: str
) -> Optional[int]:
    if based_on_seq >= assigned_seq - 1:
        return None
    # ``!= None`` would be IS NOT NULL and match every row: a missing key matches none.
    by_others = sa.null() if participant_key is None else _t.participant_key != participant_key
    row = get_store()._fetch_one(
        sa.select(sa.func.min(_t.seq).label("stale_since_seq"))
        .where(_t.doc_id == doc_id, _t.seq > based_on_seq, _t.seq < assigned_seq, by_others)
    )
    value = (row or {}).get("stale_since_seq")
    return int(value) if value is not None else None


def set_stale_since(doc_id: str, seq: int, stale_since_seq: Optional[int]) -> None:
    get_store()._execute(
        sa.update(tables.conversation_turns).where(_t.doc_id == doc_id, _t.seq == seq)
        .values(stale_since_seq=stale_since_seq)
    )


def get_participant(doc_id: str, participant_key: str) -> Optional[dict]:
    return get_store()._fetch_one(
        sa.select(tables.conversation_participants)
        .where(_p.doc_id == doc_id, _p.participant_key == participant_key)
    )


def list_participants(doc_id: str) -> list[dict]:
    # FlowGate's own turns (system:*, e.g. the chat commit notice) keep their row for
    # read positions, but FlowGate is not a participant of the conversation.
    return get_store()._fetch_all(
        sa.select(tables.conversation_participants)
        .where(_p.doc_id == doc_id, _p.participant_key.not_like('system:%'))
        .order_by(_p.first_seen_seq, _p.id)
    )


def get_last_read_seq(doc_id: str, participant_key: str) -> int:
    row = get_participant(doc_id, participant_key)
    return int((row or {}).get("last_read_seq") or 0)


def touch_participant(
    *, doc_id: str, participant_key: str, kind: str,
    display_name: Optional[str], written_seq: Optional[int] = None,
    read_upto: Optional[int] = None, viewed_upto: Optional[int] = None,
    seen_at: Optional[str] = None,
) -> dict:
    """Create/touch a participant while making every cursor monotonic."""
    store = get_store()
    ts = seen_at or now_iso()
    first_seen = int(written_seq or 0)
    store._execute(
        "INSERT INTO conversation_participants "
        "(doc_id, participant_key, kind, display_name, first_seen_seq, last_read_seq, "
        "last_viewed_seq, last_written_seq, last_seen_at) "
        "VALUES (?, ?, ?, ?, ?, 0, 0, 0, ?) "
        "ON CONFLICT (doc_id, participant_key) DO NOTHING",
        [doc_id, participant_key, kind, display_name, first_seen, ts],
    )
    if display_name:
        store._execute(
            "UPDATE conversation_participants SET display_name = ?, last_seen_at = ? "
            "WHERE doc_id = ? AND participant_key = ?",
            [display_name, ts, doc_id, participant_key],
        )
    else:
        store._execute(
            "UPDATE conversation_participants SET last_seen_at = ? "
            "WHERE doc_id = ? AND participant_key = ?",
            [ts, doc_id, participant_key],
        )
    if written_seq is not None:
        store._execute(
            "UPDATE conversation_participants SET last_written_seq = ? "
            "WHERE doc_id = ? AND participant_key = ? AND last_written_seq < ?",
            [written_seq, doc_id, participant_key, written_seq],
        )
    if read_upto is not None:
        store._execute(
            "UPDATE conversation_participants SET last_read_seq = ? "
            "WHERE doc_id = ? AND participant_key = ? AND last_read_seq < ?",
            [read_upto, doc_id, participant_key, read_upto],
        )
    if viewed_upto is not None:
        # Read first: reversing these statements can violate viewed <= read.
        store._execute(
            "UPDATE conversation_participants SET last_read_seq = ?, last_seen_at = ? "
            "WHERE doc_id = ? AND participant_key = ? AND last_read_seq < ?",
            [viewed_upto, ts, doc_id, participant_key, viewed_upto],
        )
        store._execute(
            "UPDATE conversation_participants SET last_viewed_seq = ? "
            "WHERE doc_id = ? AND participant_key = ? AND last_viewed_seq < ?",
            [viewed_upto, doc_id, participant_key, viewed_upto],
        )
    row = get_participant(doc_id, participant_key)
    if row is None:
        raise RuntimeError("conversation participant upsert produced no row")
    return row


def advance_participant_cursor(
    doc_id: str, participant_key: str, upto_seq: int, reason: str
) -> Optional[dict]:
    """Monotonically advance delivered/viewed state, clamped to the current head."""
    if reason not in {"delivered", "viewed"}:
        raise ValueError("unknown conversation read reason")
    if upto_seq < 0:
        raise ValueError("last_read_seq must be >= 0")
    row = get_participant(doc_id, participant_key)
    if row is None:
        return None
    upto = min(int(upto_seq), current_head_seq(doc_id))
    ts = now_iso()
    store = get_store()
    store._execute(
        sa.update(tables.conversation_participants)
        .where(_p.doc_id == doc_id, _p.participant_key == participant_key, _p.last_read_seq < upto)
        .values(last_read_seq=upto, last_seen_at=ts)
    )
    if reason == "viewed":
        store._execute(
            sa.update(tables.conversation_participants)
            .where(_p.doc_id == doc_id, _p.participant_key == participant_key, _p.last_viewed_seq < upto)
            .values(last_viewed_seq=upto)
        )
    return get_participant(doc_id, participant_key)


def record_backward_page_audit(
    *, doc_id: str, participant_key: str, actor_kind: str,
    before_seq: int, returned_count: int,
) -> None:
    """Append an audit fact for a scroll-up read without touching participant cursors."""
    get_store()._execute(sa.insert(tables.conversation_backward_page_audit).values(
        doc_id=doc_id, participant_key=participant_key, actor_kind=actor_kind, before_seq=int(before_seq),
        returned_count=int(returned_count), created_at=now_iso()))


def list_ch_docs_needing_migration(limit: Optional[int] = None) -> list[dict]:
    """CH documents whose migration is not yet ``migrated`` (bulk driver).

    A CH with no ``conversation_docs`` row has never been touched (pending); the LEFT
    JOIN is what makes that "no row" case visible without a separate existence check.
    Ordered by ``doc_id`` so repeated calls make steady, deterministic forward progress
    through the backlog rather than re-shuffling on ``updated_at`` drift.
    """
    waiting = (
        sa.select(_d.doc_id).select_from(tables.documents)
        .outerjoin(tables.conversation_docs, _c.doc_id == _d.doc_id)
        .where(_d.type_code == 'CH', sa.func.coalesce(_c.migration_state, 'pending') != 'migrated')
        .order_by(_d.doc_id)
    )
    if limit is not None:
        waiting = waiting.limit(int(limit))
    return get_store()._fetch_all(waiting)


def get_migration(doc_id: str) -> Optional[dict]:
    return get_store()._fetch_one(
        sa.select(tables.conversation_docs).where(_c.doc_id == doc_id)
    )


def migration_state(doc_id: str) -> str:
    row = get_migration(doc_id)
    return str((row or {}).get("migration_state") or "pending")


def ensure_migration_row(doc_id: str) -> dict:
    ts = now_iso()
    get_store()._execute(
        "INSERT INTO conversation_docs "
        "(doc_id, migration_state, turns_migrated, created_at, updated_at) "
        "VALUES (?, 'pending', 0, ?, ?) ON CONFLICT (doc_id) DO NOTHING",
        [doc_id, ts, ts],
    )
    row = get_migration(doc_id)
    if row is None:
        raise RuntimeError("conversation migration row insert produced no row")
    return row


def acquire_migration_lock(doc_id: str, owner: str) -> bool:
    ensure_migration_row(doc_id)
    now_dt = datetime.now(_JST)
    now_value = now_dt.isoformat(timespec="seconds")
    cutoff = (now_dt - timedelta(seconds=MIGRATION_LOCK_TTL_SECONDS)).isoformat(timespec="seconds")
    get_store()._execute(
        sa.update(tables.conversation_docs)
        .where(_c.doc_id == doc_id,
               sa.or_(_c.migration_state.in_(['pending', 'failed']),
                      sa.and_(_c.migration_state == 'in_progress', _c.lock_acquired_at < cutoff)))
        .values(migration_state='in_progress', lock_owner=owner, lock_acquired_at=now_value,
                failure_reason=None, updated_at=now_value)
    )
    row = get_migration(doc_id)
    return bool(row and row.get("migration_state") == "in_progress" and row.get("lock_owner") == owner)


def reset_migration_data(doc_id: str, owner: str) -> None:
    """Discard partial batches after taking or reclaiming a migration lock."""
    store = get_store()
    with store.transaction():
        row = get_migration(doc_id)
        if not row or row.get("lock_owner") != owner:
            raise RuntimeError("conversation migration lock is not owned")
        store._execute(sa.delete(tables.conversation_participants).where(_p.doc_id == doc_id))
        store._execute(sa.delete(tables.conversation_turns).where(_t.doc_id == doc_id))
        store._execute(
            sa.update(tables.conversation_docs).where(_c.doc_id == doc_id, _held_by(owner))
            .values(turns_migrated=0, updated_at=now_iso())
        )

def mark_migrated(doc_id: str, owner: str, intro: str, turns_migrated: int) -> None:
    ts = now_iso()
    get_store()._execute(
        sa.update(tables.conversation_docs).where(_c.doc_id == doc_id, _held_by(owner))
        .values(migration_state='migrated', intro=intro, failure_reason=None, turns_migrated=turns_migrated,
                lock_owner=None, lock_acquired_at=None, migrated_at=ts, updated_at=ts)
    )


def mark_failed(doc_id: str, owner: str, reason: str) -> None:
    ts = now_iso()
    store = get_store()
    with store.transaction():
        store._execute(sa.delete(tables.conversation_participants).where(_p.doc_id == doc_id))
        store._execute(sa.delete(tables.conversation_turns).where(_t.doc_id == doc_id))
        store._execute(
            sa.update(tables.conversation_docs).where(_c.doc_id == doc_id, _held_by(owner))
            .values(migration_state='failed', failure_reason=reason[:2000], turns_migrated=0,
                    lock_owner=None, lock_acquired_at=None, updated_at=ts)
        )


def rebuild_participants(doc_id: str) -> None:
    store = get_store()
    turns = list_turns(doc_id)
    grouped: dict[str, dict] = {}
    for turn in turns:
        key = turn["participant_key"]
        item = grouped.setdefault(key, {
            "kind": turn["speaker"], "display_name": turn.get("display_name"),
            "first": int(turn["seq"]), "last": int(turn["seq"]),
            "seen": turn["created_at"],
        })
        item["last"] = int(turn["seq"])
        item["seen"] = turn["created_at"]
        if turn.get("display_name"):
            item["display_name"] = turn["display_name"]
    store._execute(sa.delete(tables.conversation_participants).where(_p.doc_id == doc_id))
    for key, item in grouped.items():
        store._execute(sa.insert(tables.conversation_participants).values(
            doc_id=doc_id, participant_key=key, kind=item["kind"], display_name=item["display_name"],
            first_seen_seq=item["first"], last_read_seq=0, last_viewed_seq=0, last_written_seq=item["last"],
            last_seen_at=item["seen"]))
