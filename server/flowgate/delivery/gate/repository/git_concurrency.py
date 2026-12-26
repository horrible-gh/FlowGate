"""Git/source concurrency storage (unit 1a; 0666 0010-DB, migrations 130~133).

server_instance / resource_lock CRUD and CAS writes. Every query
keeps the conditions and the order 0010-DB §4 fixes, where it has one — (a)~(f), (m)~(p).
operation_job exists in the schema (resource_lock.job_id FK), but this module does not
run jobs, so nothing here reads or writes it.

Contract shared by every CAS write below (DB §2.0, invariant 5): the WHERE carries the
previous value (epoch / status / holder) and success is the affected-row count from
``_execute_affected`` — never a re-read. A write whose SET could equal the stored value
on a match bumps a dedicated ``touch_seq`` so MySQL/MariaDB (which report *changed*
rows) agrees with SQLite/PostgreSQL (which report *matched* rows). resource_lock has no
such column: its two repeatable writes go through ``_execute_matched``.

Time columns hold ``now_iso()`` strings; callers bind every threshold already computed
in that format. No DB clock function appears in a condition (DB §2.0, invariant 7).
"""
from __future__ import annotations

from typing import Optional

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store, now_iso

_i = tables.server_instance.c
_l = tables.resource_lock.c

DOMAINS = ("P", "G", "W", "B", "R", "M")
HOLD_CLASSES = ("short", "long")
INSTANCE_STATUSES = ("alive", "stopped", "dead")


# ── current process instance (L 2.8 INSTANCE_ID) ─────────────────────────────
# Held here, not in the service layer, so the DB layer can read it without importing
# services.

_current_instance_id: Optional[str] = None


def current_instance_id() -> Optional[str]:
    """This process's registered instance id, or None before/without registration."""
    return _current_instance_id


def set_current_instance_id(instance_id: Optional[str]) -> None:
    global _current_instance_id
    _current_instance_id = instance_id


# ── server_instance (DB §2.4) ────────────────────────────────────────────────

def insert_instance(instance_id: str, node_key: str, pid: int,
                    process_started_at: Optional[str], now: Optional[str] = None) -> None:
    now = now or now_iso()
    get_store()._execute(
        sa.insert(tables.server_instance).values(
            instance_id=instance_id, node_key=node_key, pid=int(pid), process_started_at=process_started_at,
            started_at=now, heartbeat_at=now, status="alive", touch_seq=0)
    )


def get_instance(instance_id: str) -> Optional[dict]:
    return get_store()._fetch_one(
        sa.select(tables.server_instance).where(_i.instance_id == instance_id)
    )


def heartbeat_instance(instance_id: str, now: str) -> int:
    """(m) Instance heartbeat. 0 = this instance was declared dead/stopped (L 2.8).

    touch_seq makes a same-second repeat still count as one affected row on MySQL —
    without it a live instance would read its own heartbeat as a death sentence.
    """
    return get_store()._execute_affected(
        sa.update(tables.server_instance).where(_i.instance_id == instance_id, _i.status == "alive")
        .values(heartbeat_at=now, touch_seq=_i.touch_seq + 1)
    )


def mark_instance_stopped(instance_id: str, now: str) -> int:
    """Graceful shutdown. alive -> stopped only (monotonic, DB invariant 4)."""
    return get_store()._execute_affected(
        sa.update(tables.server_instance).where(_i.instance_id == instance_id, _i.status == "alive")
        .values(status="stopped", stopped_at=now)
    )


def mark_instance_dead(instance_id: str) -> int:
    """alive -> dead for one instance (same-node process gone, L 2.26 step 2)."""
    return get_store()._execute_affected(
        sa.update(tables.server_instance).where(_i.instance_id == instance_id, _i.status == "alive")
        .values(status="dead")
    )


def mark_dead_other_nodes(my_node_key: str, threshold: str) -> int:
    """(n) Batch alive -> dead for OTHER nodes whose heartbeat is older than threshold.

    threshold = now - INSTANCE_DEAD_AFTER_SEC - CLOCK_SKEW_MARGIN_SEC. Same-node
    instances are judged by os_process_alive instead, never by this query.
    """
    # A missing value matches no row; ``!= None`` would match every node.
    other_node = sa.null() if my_node_key is None else _i.node_key != my_node_key
    lapsed = sa.null() if threshold is None else _i.heartbeat_at < threshold
    return get_store()._execute_affected(
        sa.update(tables.server_instance).where(_i.status == "alive", other_node, lapsed).values(status="dead")
    )


def list_alive_instances(node_key: Optional[str] = None) -> list[dict]:
    if node_key is None:
        return get_store()._fetch_all(
            sa.select(tables.server_instance).where(_i.status == "alive")
        )
    return get_store()._fetch_all(
        sa.select(tables.server_instance).where(_i.status == "alive", _i.node_key == node_key)
    )


# ── resource_lock (DB §2.1, L 2.5) ───────────────────────────────────────────

def insert_lock(*, lock_key: str, domain: str, project_id: str, group_id: Optional[str],
                target_key: Optional[str], holder_ctx_id: str, holder_kind: str,
                job_id: Optional[str], instance_id: str, lock_epoch: str, hold_class: str,
                acquired_at: str, heartbeat_until: Optional[str]) -> None:
    """(a) Acquire = insert. Raises on a lock_key collision; the caller classifies it
    with get_resource_lock (L 2.5.3) and never retries the insert blindly.

    Under PostgreSQL an expected unique violation aborts its transaction, so the caller
    runs this in a transaction of its own (D 8.4).
    """
    get_store()._execute(
        sa.insert(tables.resource_lock).values(
            lock_key=lock_key, domain=domain, project_id=project_id, group_id=group_id, target_key=target_key,
            holder_ctx_id=holder_ctx_id, holder_kind=holder_kind, job_id=job_id, instance_id=instance_id,
            lock_epoch=lock_epoch, hold_class=hold_class, acquired_at=acquired_at,
            heartbeat_until=heartbeat_until, protected=0)
    )


def get_resource_lock(lock_key: str) -> Optional[dict]:
    """(b) Re-read after an insert failure."""
    return get_store()._fetch_one(
        sa.select(tables.resource_lock).where(_l.lock_key == lock_key)
    )


def delete_lock(lock_key: str, holder_ctx_id: str, lock_epoch: str) -> int:
    """(c) Release. A protected row is never deleted by its holder (L 2.5.4)."""
    return get_store()._execute_affected(
        sa.delete(tables.resource_lock)
        .where(_l.lock_key == lock_key, _l.holder_ctx_id == holder_ctx_id, _l.lock_epoch == lock_epoch,
               _l.protected == 0)
    )


def reclaim_lock(lock_key: str, lock_epoch: str, exec_seq: int) -> int:
    """(d) Stale reclaim. exec_seq guards against a holder that started a process
    between the stale judgement and this delete (L 2.9.2)."""
    return get_store()._execute_affected(
        sa.delete(tables.resource_lock)
        .where(_l.lock_key == lock_key, _l.lock_epoch == lock_epoch, _l.protected == 0,
               _l.exec_seq == int(exec_seq))
    )


def recovery_release_lock(lock_key: str, holder_ctx_id: str) -> int:
    """Self-check restart recovery (L 2.24.3 unprotect_and_release): the run's owner is
    proved gone, so its row goes whatever its epoch or protection mark."""
    return get_store()._execute_affected(
        sa.delete(tables.resource_lock).where(_l.lock_key == lock_key, _l.holder_ctx_id == holder_ctx_id)
    )


def list_stale_long_locks(threshold: str, limit: int) -> list[dict]:
    """(e) Long locks whose heartbeat lapsed. threshold = now - CLOCK_SKEW_MARGIN_SEC."""
    lapsed = sa.null() if threshold is None else _l.heartbeat_until < threshold
    return get_store()._fetch_all(
        sa.select(tables.resource_lock).where(_l.hold_class == "long", _l.protected == 0, lapsed)
        .order_by(_l.heartbeat_until).limit(int(limit))
    )


def protect_lock(lock_key: str, lock_epoch: str, reason: str, now: str) -> int:
    """(f) Protection mark (L 2.5.5). 0 = row gone or epoch changed.

    Protecting an already protected row again (same reason, same second) reports 1."""
    held = (_l.lock_key == lock_key, _l.lock_epoch == lock_epoch)
    return get_store()._execute_matched(
        sa.update(tables.resource_lock).where(*held)
        .values(protected=1, protect_reason=reason, protected_at=now, heartbeat_until=None),
        sa.select(_l.lock_key).where(*held)
    )


def heartbeat_long_lock(lock_key: str, lock_epoch: str, holder_ctx_id: str, until: str) -> int:
    """Long-lock liveness renewal (L 2.7). 0 = reclaimed or protected -> mark_lost.

    `until` is now + LOCK_HEARTBEAT_TTL_SEC in whole seconds. Periodic renewals are
    LOCK_HEARTBEAT_INTERVAL_SEC (>= 5s) apart, but a lock taken back can be renewed in the
    second of its last renewal, with the value it already holds.
    """
    held = (_l.lock_key == lock_key, _l.lock_epoch == lock_epoch, _l.holder_ctx_id == holder_ctx_id,
            _l.protected == 0)
    return get_store()._execute_matched(
        sa.update(tables.resource_lock).where(*held).values(heartbeat_until=until),
        sa.select(_l.lock_key).where(*held)
    )


def list_locks_of_instance(instance_id: str) -> list[dict]:
    """Rows owned by one instance (idx_resource_lock_instance) — DEAD sweep (L 2.9)."""
    return get_store()._fetch_all(
        sa.select(tables.resource_lock).where(_l.instance_id == instance_id)
    )


def list_unprotected_locks_of_non_alive(limit: int) -> list[dict]:
    """Sweep candidates whose owner is not an alive instance (L 2.17.2 step_stale_locks).

    Only a candidate list: the caller still judges each row with is_stale (unknown or
    NULL owner = DEAD, L 2.8) and reclaims it by epoch CAS (L 2.9.2).
    """
    alive_owner = sa.select(_i.instance_id).where(_i.instance_id == _l.instance_id, _i.status == "alive")
    return get_store()._fetch_all(
        sa.select(tables.resource_lock)
        .where(_l.protected == 0, sa.or_(_l.instance_id.is_(None), sa.not_(sa.exists(alive_owner))))
        .order_by(_l.acquired_at).limit(int(limit))
    )


def list_protected_locks_of_kind(holder_kind: str, limit: int,
                                 after: Optional[tuple[str, str]] = None) -> list[dict]:
    """Protected rows of one holder kind (the Self-check reaper's candidates).

    Keyset pages on (acquired_at, lock_key): ``after`` is the previous page's last pair,
    so a caller can visit every row, not only the oldest ``limit``."""
    if after is None:
        return get_store()._fetch_all(
            sa.select(tables.resource_lock).where(_l.protected == 1, _l.holder_kind == holder_kind)
            .order_by(_l.acquired_at, _l.lock_key).limit(int(limit))
        )
    acquired_at, key = after
    # A missing value fails only its own comparison: without a key, rows with a later time still match.
    later = sa.null() if acquired_at is None else _l.acquired_at > acquired_at
    same_time = sa.null() if acquired_at is None else _l.acquired_at == acquired_at
    later_key = sa.null() if key is None else _l.lock_key > key
    return get_store()._fetch_all(
        sa.select(tables.resource_lock)
        .where(_l.protected == 1, _l.holder_kind == holder_kind, sa.or_(later, sa.and_(same_time, later_key)))
        .order_by(_l.acquired_at, _l.lock_key).limit(int(limit))
    )


def list_locks_in_scope(project_id: str, group_id: Optional[str] = None) -> list[dict]:
    """Blocker diagnosis by scope (idx_resource_lock_scope, D 3.13)."""
    if group_id is None:
        return get_store()._fetch_all(
            sa.select(tables.resource_lock).where(_l.project_id == project_id).order_by(_l.acquired_at)
        )
    return get_store()._fetch_all(
        sa.select(tables.resource_lock).where(_l.project_id == project_id, _l.group_id == group_id)
        .order_by(_l.acquired_at)
    )
