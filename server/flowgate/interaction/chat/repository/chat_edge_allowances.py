"""CRUD for the chat_edge_allowances table: one [allow this time] of a user on one blocked answer.

``ready`` -> ``held`` (a call took it with its token) -> ``used``; a call that never started gives it back to
``ready``. Every change is one guarded UPDATE, so of two callers only one ever wins, and nothing leaves ``used``.
"""
from __future__ import annotations

from typing import Iterable, Optional

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store

_a = tables.chat_edge_allowances.c

READY, HELD, USED = "ready", "held", "used"


def get(allowance_id: str) -> Optional[dict]:
    row = get_store()._fetch_one(
        sa.select(tables.chat_edge_allowances).where(_a.allowance_id == str(allowance_id or "")))
    return dict(row) if row else None


def of_turns(doc_id: str, seqs: Iterable[int]) -> dict[int, dict]:
    """``{seq: allowance}`` of the turns ``seqs`` of the conversation ``doc_id``, in one read."""
    wanted = sorted(set(seqs))
    if not wanted:
        return {}
    rows = get_store()._fetch_all(
        sa.select(tables.chat_edge_allowances).where(_a.doc_id == doc_id, _a.turn_seq.in_(wanted)))
    return {int(row["turn_seq"]): dict(row) for row in rows or []}


def of_turn(doc_id: str, seq: int) -> Optional[dict]:
    return of_turns(doc_id, [int(seq)]).get(int(seq))


def held() -> list[dict]:
    """Every allowance a call holds now."""
    rows = get_store()._fetch_all(sa.select(tables.chat_edge_allowances).where(_a.state == HELD))
    return [dict(row) for row in rows or []]


def add(allowance_id: str, doc_id: str, seq: int, blocked_token_id: str, user_id: str, created_at: str) -> None:
    """Store a ready allowance of the answer; one that is there already stays as it is."""
    get_store()._execute(
        "INSERT INTO chat_edge_allowances (allowance_id, doc_id, turn_seq, blocked_token_id, user_id, state, "
        "created_at, updated_at) VALUES (?, ?, ?, ?, ?, 'ready', ?, ?) ON CONFLICT DO NOTHING",
        [allowance_id, doc_id, int(seq), blocked_token_id, user_id, created_at, created_at])


def hold(allowance_id: str, token_id: str, run_id: Optional[str], updated_at: str) -> bool:
    """``ready`` -> ``held`` by the call of ``token_id``; False when another call was first."""
    return _change(sa.and_(_a.allowance_id == allowance_id, _a.state == READY),
                   {"state": HELD, "held_token_id": token_id, "held_run_id": run_id, "updated_at": updated_at})


def use(allowance_id: str, token_id: str, updated_at: str) -> bool:
    """``held`` by ``token_id`` -> ``used``; False when that call does not hold it (any more)."""
    return _change(_held_by(allowance_id, token_id), {"state": USED, "updated_at": updated_at})


def give_back(allowance_id: str, token_id: str, updated_at: str) -> bool:
    """``held`` by ``token_id`` -> ``ready``: that call never started."""
    return _change(_held_by(allowance_id, token_id),
                   {"state": READY, "held_token_id": None, "held_run_id": None, "updated_at": updated_at})


def _held_by(allowance_id: str, token_id: str):
    # The column is nullable and ``== None`` would match a row nobody holds: a missing token matches no row.
    holder = sa.null() if token_id is None else _a.held_token_id == token_id
    return sa.and_(_a.allowance_id == allowance_id, _a.state == HELD, holder)


def _change(where, values: dict) -> bool:
    return get_store()._execute_affected(sa.update(tables.chat_edge_allowances).where(where).values(**values)) == 1
