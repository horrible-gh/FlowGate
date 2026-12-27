"""CRUD for the chat_edge_calls table: the edge level one chat call was issued with, by its token, and what became of
the call under it.

No row means the call has no level (base) and nothing to tell the screen.
"""
from __future__ import annotations

from typing import Iterable, Optional

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store

_c = tables.chat_edge_calls.c

# ``request_seq`` of a call whose answer is not stored yet: the answer decides it. Every reader takes a number of 0 or
# less as "no user message"; 0 itself stays as it is, a call FlowGate started on its own answers none.
REQUEST_UNDECIDED = -1

# ``edit_once_carry``: whether the one time of an edit-once call may go on in the call its allowance starts
CARRY_NONE, CARRY_OPEN, CARRY_TAKEN, CARRY_CLOSED = "none", "open", "taken", "closed"


def insert(token: dict, level: str, fallback: bool, created_at: str, **values) -> None:
    """The record of the chat token ``token`` (the values its own row is stored with)."""
    get_store()._execute(sa.insert(tables.chat_edge_calls).values(
        token_id=token["token_id"], user_id=token["issued_to"], project_id=token["project"],
        group_id=token.get("group_id"), doc_id=token.get("doc_ref"), ai_run_id=token.get("ai_run_id"),
        level=level, fallback=1 if fallback else 0, created_at=created_at, updated_at=created_at, **values))


def get(token_id: str) -> Optional[dict]:
    row = get_store()._fetch_one(sa.select(tables.chat_edge_calls).where(_c.token_id == token_id))
    return dict(row) if row else None


def fall_back(token_id: str, updated_at: str) -> None:
    """The call answers without a level because the level or its lines could not be read."""
    update(token_id, updated_at, level="base", fallback=1)


def update(token_id: str, updated_at: str, **values) -> None:
    get_store()._execute(sa.update(tables.chat_edge_calls).where(_c.token_id == token_id)
                         .values(updated_at=updated_at, **values))


def move_carry(token_id: str, before: str, after: str, updated_at: str) -> bool:
    """``edit_once_carry`` of the call from ``before`` to ``after``; False when it is something else by now."""
    return get_store()._execute_affected(
        sa.update(tables.chat_edge_calls).where(_c.token_id == token_id, _c.edit_once_carry == before)
        .values(edit_once_carry=after, updated_at=updated_at)) == 1


def close_carries(user_id: str, group_id: str, updated_at: str) -> None:
    """The user picked a mode for the Flow: no earlier edit-once call goes on in a later one."""
    get_store()._execute(
        sa.update(tables.chat_edge_calls)
        .where(_c.user_id == user_id, _c.group_id == group_id, _c.edit_once_carry.in_((CARRY_OPEN, CARRY_TAKEN)))
        .values(edit_once_carry=CARRY_CLOSED, updated_at=updated_at))


def of_turns(doc_id: str, seqs: Iterable[int]) -> dict[int, dict]:
    """``{seq: record}`` of the calls that wrote the turns ``seqs`` of the conversation ``doc_id``, in one read."""
    wanted = sorted(set(seqs))
    if not wanted:
        return {}
    rows = get_store()._fetch_all(
        sa.select(tables.chat_edge_calls).where(_c.doc_id == doc_id, _c.turn_seq.in_(wanted)))
    return {int(row["turn_seq"]): dict(row) for row in rows or []}
