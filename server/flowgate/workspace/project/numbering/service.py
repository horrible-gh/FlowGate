"""Numbering service — reserve and concurrency control.

Uses the id_counter table to reserve group, subgroup, and document sequences atomically.
threading.Lock keeps the threads of one process apart; between processes the affected-row count of the
UPDATE decides who got a number. MariaDB may give a transaction up instead of answering that count: ``_reserved``.
"""
from __future__ import annotations

import threading
from typing import Optional

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.conflicts import locking_reads_see_latest, run_again_when_lost
from flowgate.infra.db.connection import get_store, now_iso
from flowgate.workspace.project.repository import projects as db_projects
from flowgate.workspace.project.repository import groups as db_groups
from flowgate.workspace.project.numbering.id_formatter import (
    format_group_code,
    format_subgroup_code,
    format_doc_code,
)

_c = tables.id_counter.c
_d = tables.documents.c

# Project-specific advisory lock (in-process)
_locks: dict[str, threading.Lock] = {}
_locks_meta = threading.Lock()


def _get_lock(project_id: str) -> threading.Lock:
    with _locks_meta:
        if project_id not in _locks:
            _locks[project_id] = threading.Lock()
        return _locks[project_id]


# ── Load configuration ───────────────────────────────────────────────────────

def _get_widths(project_id: str) -> dict[str, int]:
    """Load digit widths from the project settings. Use defaults if missing."""
    ps = db_projects.get_settings(project_id)
    if ps:
        return {
            "group": ps.get("digits_group", 4) or 4,
            "subgroup": ps.get("digits_sub_group", 3) or 3,
            "document": ps.get("digits_type", 4) or 4,
        }
    return {"group": 4, "subgroup": 3, "document": 4}


# type_code sentinel for the group-shared document counter (prevents key collisions with the subgroup counter)
_DOC_COUNTER_TYPE = "__doc__"


# ── Internal: atomic id_counter increment ────────────────────────────────────

def _counter_is(key: tuple) -> list:
    """Conditions for the ``id_counter`` row of ``key``: project, module, group, subgroup, series, type."""
    columns = (_c.project_id, _c.module, _c.group_seq, _c.sub_group_seq, _c.series, _c.type_code)
    return [column == value for column, value in zip(columns, key)]


def _insert_counter(store, key: tuple, last_seq: int) -> bool:
    """Create the counter row of ``key``. False when another connection created it first.

    The INSERT has its own savepoint, so a caller's open transaction stays usable after that conflict.
    """
    project_id, module, group_seq, sub_group_seq, series, type_code = key
    with store.transaction():
        return store.insert_isolated(sa.insert(tables.id_counter).values(
            project_id=project_id, module=module, group_seq=group_seq, sub_group_seq=sub_group_seq,
            series=series, type_code=type_code, last_seq=last_seq, updated_at=now_iso(),
        ), None, "id_counter_insert")


def _reserved(reserve) -> int:
    """``reserve()``, also when another connection takes a number of the same counter at the same time.

    Without a caller's transaction a reservation MariaDB gave up starts over. Within one it cannot: the caller's
    earlier writes would be lost with it. There the counter row is read and changed by its latest value instead, and
    the number still belongs to the caller's transaction and is given back when that rolls back.
    """
    with locking_reads_see_latest():
        return run_again_when_lost(reserve)


def _reserve_seq(
    project_id: str,
    module: str,
    group_seq: str,
    sub_group_seq: str,
    series: str,
    type_code: str,
    max_retry: int = 5,
    _seed: int = 0,
) -> int:
    """Atomically reserve and return the next seq from the id_counter table.

    _seed: Initial last_seq value when the counter row does not exist (starts at 1 when 0).

    A number belongs to the caller whose own write counted: its INSERT, or its UPDATE when that changed
    exactly one row. ``_get_lock`` only covers this process; another server process may read the same value.
    """
    store = get_store()
    key = (project_id, module, group_seq, sub_group_seq, series, type_code)

    for attempt in range(max_retry):
        current = sa.select(_c.last_seq).where(*_counter_is(key))
        if attempt:
            # Inside a MariaDB transaction a plain SELECT repeats the value of its first read; a locking read
            # returns the latest committed one. SQLite has no row locks and leaves the clause out.
            current = current.with_for_update()
        row = store._fetch_one(current)
        if row is None:
            # Insert a new row (start from the seed value when _seed > 0)
            if _insert_counter(store, key, _seed + 1):
                return _seed + 1
            continue
        next_seq = row["last_seq"] + 1
        # last_seq always changes, so MariaDB (which counts changed rows only) reports 1 as well.
        if store._execute_affected(
            sa.update(tables.id_counter)
            .where(*_counter_is(key), _c.last_seq == row["last_seq"])
            .values(last_seq=next_seq, updated_at=now_iso())
        ) == 1:
            return next_seq
        # Another connection took next_seq first -> read again

    raise RuntimeError(f"Numbering collision: {key} — failed after {max_retry} retries")


# ── Internal: initialize the group-shared document counter ───────────────────

def _max_seq_of(group_id: Optional[str]):
    """``max_seq``: the highest document seq of the group, 0 without documents. A missing group matches no row
    (``== None`` would be IS NULL, the documents without a group)."""
    in_group = sa.null() if group_id is None else _d.group_id == group_id
    return sa.select(sa.func.coalesce(sa.func.max(_d.seq), 0).label("max_seq")).where(in_group)


def _ensure_group_doc_counter(
    project_id: str,
    module: str,
    group_id: str,
    sg_key: str,
) -> None:
    """Create the group-shared document counter if missing, seeded from the current maximum documents.seq.

    Do nothing if a shared counter row with type_code=_DOC_COUNTER_TYPE already exists.
    Otherwise, insert it with the current group's MAX(seq) as the seed — the next seq becomes max+1.
    """
    store = get_store()
    shared_key = (project_id, module, group_id, sg_key, "", _DOC_COUNTER_TYPE)

    existing = store._fetch_one(sa.select(_c.last_seq).where(*_counter_is(shared_key)))
    if existing is not None:
        return  # Shared counter row already exists

    # Use the max(seq) from existing documents as the seed (or 0 if none exist)
    max_row = store._fetch_one(_max_seq_of(group_id))
    seed = max_row["max_seq"] if max_row else 0

    # False (created by another connection meanwhile) is fine: _reserve_seq goes on from that row.
    _insert_counter(store, shared_key, seed)


# ── Public API ────────────────────────────────────────────────────────────────

def reserve_group(
    project_id: str,
    module: str = "none",
) -> str:
    """Reserve and return a new group code. Example: '0001'"""
    widths = _get_widths(project_id)
    with _get_lock(project_id):
        seq = _reserved(lambda: _reserve_seq(project_id, module, "", "", "", ""))
    return format_group_code(seq, widths["group"])


def reserve_subgroup(
    group_id: str,
    module: str = "none",
) -> str:
    """Reserve and return a new subgroup code. Example: '001'

    Look up the parent project using group_id.
    """
    grp = db_groups.get_by_id(group_id)
    if grp is None:
        raise ValueError(f"Group not found: {group_id!r}")
    project_id = grp["project_id"]
    widths = _get_widths(project_id)

    # Use group_id itself as the group_seq key
    with _get_lock(project_id):
        seq = _reserved(lambda: _reserve_seq(project_id, module, group_id, "", "", ""))
    return format_subgroup_code(seq, widths["subgroup"])


def reserve_document(
    group_id: str,
    doc_type: str,
    sub_group_id: Optional[str] = None,
    module: str = "none",
) -> str:
    """Reserve and return a new document code. Example: '0001-R'

    Parameters
    ----------
    group_id : str
        Parent group ID.
    doc_type : str
        Document type code (for example, 'R', 'DS', 'T').
    sub_group_id : str | None
        Parent subgroup ID (uses an empty string if missing).
    module : str
        Module identifier.
    """
    grp = db_groups.get_by_id(group_id)
    if grp is None:
        raise ValueError(f"Group not found: {group_id!r}")
    project_id = grp["project_id"]
    widths = _get_widths(project_id)

    sg_key = sub_group_id or ""

    def reserve() -> int:
        _ensure_group_doc_counter(project_id, module, group_id, sg_key)
        return _reserve_seq(project_id, module, group_id, sg_key, "", _DOC_COUNTER_TYPE)

    with _get_lock(project_id):
        seq = _reserved(reserve)
    return format_doc_code(doc_type, seq, widths["document"])


def peek_document_code(
    group_id: str,
    doc_type: str,
    module: str = "none",
) -> str:
    """Return the next document code WITHOUT consuming the shared counter.

    Derived from the current MAX(documents.seq) of the group (+1). Intended for
    ephemeral, always-terminal, file-less docs (e.g. the AC final-approval doc)
    that are deleted and recreated across time-machine reopen cycles: routing
    them through ``reserve_document`` would burn a permanent sequence number on
    every cycle, leaving gaps (0004 → 0006). Because such docs are always the
    last in workflow order, MAX(seq)+1 is stable and collision-free.
    """
    grp = db_groups.get_by_id(group_id)
    if grp is None:
        raise ValueError(f"Group not found: {group_id!r}")
    project_id = grp["project_id"]
    widths = _get_widths(project_id)
    store = get_store()
    row = store._fetch_one(_max_seq_of(group_id))
    seq = (row["max_seq"] if row else 0) + 1
    return format_doc_code(doc_type, seq, widths["document"])
