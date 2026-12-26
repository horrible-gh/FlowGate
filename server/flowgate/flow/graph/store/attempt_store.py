"""Card attempts read from the Graph records alone: no source, worktree or repository is resolved here.

``ports/graph_source_hooks.py`` asks these before it decides which source an attempt token works on or is judged on.
"""
from __future__ import annotations

import sqlalchemy as sa

from flowgate.flow.graph.store import run_store
from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store

_m = tables.graph_run_token_map.c
_a = tables.graph_node_attempts.c
_r = tables.graph_runs.c


def _attempts_kept() -> bool:
    store = get_store()
    return store.table_exists("graph_node_attempts") and store.table_exists("graph_runs")


def attempt_of_token(token_id):
    """The attempt a token is mapped to, None for an unmapped one."""
    if not get_store().table_exists("graph_node_attempts"):
        return None
    row = run_store._one(sa.select(_m.attempt_id).where(_m.token_id == token_id))
    return row["attempt_id"] if row and row.get("attempt_id") else None


def recorded_status(attempt_id):
    """The status in the attempt's own row, None for no such attempt."""
    if not attempt_id or not _attempts_kept():
        return None
    row = run_store._one(sa.select(_a.status).where(_a.attempt_id == attempt_id))
    return row["status"] if row else None


def succeeding_attempt(attempt_id):
    """The attempt that carries on the card of an invalidated attempt: ``{"attempt_id", "status", "prepared"}``,
    ``prepared`` once it has a source of its own. The card's open attempt, else its last one that ended after this one
    was opened; None while the card was not started again."""
    if not attempt_id or not _attempts_kept():
        return None
    old = run_store._one(
        sa.select(_a.node_key, _a.created_at, _r.group_id)
        .select_from(tables.graph_node_attempts).join(tables.graph_runs, _r.run_id == _a.run_id)
        .where(_a.attempt_id == attempt_id))
    if not old:
        return None
    rows = run_store._all(
        sa.select(_a.attempt_id, _a.status, _a.input_commit)
        .select_from(tables.graph_node_attempts).join(tables.graph_runs, _r.run_id == _a.run_id)
        .where(_r.group_id == old["group_id"], _a.node_key == old["node_key"], _a.attempt_id != attempt_id,
               sa.or_(_a.status == run_store.ATTEMPT_ACTIVE,
                      sa.and_(_a.status == run_store.ATTEMPT_ENDED, _a.created_at >= old["created_at"])))
        .order_by(_a.created_at.desc(), _a.attempt_id.desc()))
    found = next((row for row in rows if row["status"] == run_store.ATTEMPT_ACTIVE), rows[0] if rows else None)
    return found and {"attempt_id": found["attempt_id"], "status": found["status"],
                      "prepared": bool(found.get("input_commit"))}


def card_status(flow_id, node_key):
    """``active`` while one of the card's attempts is open, else the status of its last attempt, None for a card never
    opened."""
    if not flow_id or not node_key or not _attempts_kept():
        return None
    rows = run_store._all(
        sa.select(_a.status)
        .select_from(tables.graph_node_attempts).join(tables.graph_runs, _r.run_id == _a.run_id)
        .where(_r.group_id == flow_id, _a.node_key == node_key)
        .order_by(_a.created_at.desc(), _a.attempt_id.desc()))
    if any(row["status"] == run_store.ATTEMPT_ACTIVE for row in rows):
        return run_store.ATTEMPT_ACTIVE
    return rows[0]["status"] if rows else None


def card_attempt_times(flow_id, node_key):
    """``status``, ``created_at`` and ``ended_at`` of every attempt of the card; none for a card never opened."""
    if not flow_id or not node_key or not _attempts_kept():
        return []
    return run_store._all(
        sa.select(_a.status, _a.created_at, _a.ended_at)
        .select_from(tables.graph_node_attempts).join(tables.graph_runs, _r.run_id == _a.run_id)
        .where(_r.group_id == flow_id, _a.node_key == node_key))


def last_attempt_node(flow_id, node_key):
    """``node_key``, ``revision_no`` and ``group_id`` of the card's last attempt, None for a card never opened."""
    if not flow_id or not node_key or not _attempts_kept():
        return None
    return run_store._one(
        sa.select(_a.node_key, _a.revision_no, _r.group_id)
        .select_from(tables.graph_node_attempts).join(tables.graph_runs, _r.run_id == _a.run_id)
        .where(_r.group_id == flow_id, _a.node_key == node_key)
        .order_by(_a.created_at.desc(), _a.attempt_id.desc()))


def open_attempt(flow_id, node_key):
    """``attempt_id`` and ``input_commit`` of the card's open attempt, None when none is open."""
    if not flow_id or not node_key or not _attempts_kept():
        return None
    return run_store._one(
        sa.select(_a.attempt_id, _a.input_commit)
        .select_from(tables.graph_node_attempts).join(tables.graph_runs, _r.run_id == _a.run_id)
        .where(_r.group_id == flow_id, _a.node_key == node_key, _a.status == run_store.ATTEMPT_ACTIVE)
        .order_by(_a.created_at.desc(), _a.attempt_id.desc()))


def attempt_input(attempt_id):
    """The attempt's ``input_commit`` and ``input_source``, None for no such attempt."""
    return run_store._one(sa.select(_a.input_commit, _a.input_source).where(_a.attempt_id == attempt_id))
