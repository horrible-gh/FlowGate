"""CRUD for the chat_edge_calls table: the edge level one chat call was issued with, by its token.

No row means the call has no level (base) and nothing to tell the screen.
"""
from __future__ import annotations

from typing import Iterable, Optional

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store

_c = tables.chat_edge_calls.c


def insert(token: dict, level: str, fallback: bool, created_at: str) -> None:
    """The record of the chat token ``token`` (the values its own row is stored with)."""
    get_store()._execute(sa.insert(tables.chat_edge_calls).values(
        token_id=token["token_id"], user_id=token["issued_to"], project_id=token["project"],
        group_id=token.get("group_id"), doc_id=token.get("doc_ref"), ai_run_id=token.get("ai_run_id"),
        level=level, fallback=1 if fallback else 0, created_at=created_at, updated_at=created_at))


def get(token_id: str) -> Optional[dict]:
    row = get_store()._fetch_one(
        sa.select(_c.token_id, _c.user_id, _c.group_id, _c.doc_id, _c.level, _c.fallback, _c.turn_seq)
        .where(_c.token_id == token_id))
    return dict(row) if row else None


def fall_back(token_id: str, updated_at: str) -> None:
    """The call answers without a level because the level or its lines could not be read."""
    get_store()._execute(sa.update(tables.chat_edge_calls).where(_c.token_id == token_id)
                         .values(level="base", fallback=1, updated_at=updated_at))


def set_turn_seq(token_id: str, seq: int, updated_at: str) -> None:
    get_store()._execute(sa.update(tables.chat_edge_calls).where(_c.token_id == token_id)
                         .values(turn_seq=seq, updated_at=updated_at))


def of_turns(doc_id: str, seqs: Iterable[int]) -> dict[int, dict]:
    """``{seq: record}`` of the calls that wrote the turns ``seqs`` of the conversation ``doc_id``, in one read."""
    wanted = sorted(set(seqs))
    if not wanted:
        return {}
    rows = get_store()._fetch_all(
        sa.select(_c.token_id, _c.turn_seq, _c.level, _c.fallback)
        .where(_c.doc_id == doc_id, _c.turn_seq.in_(wanted)))
    return {int(row["turn_seq"]): dict(row) for row in rows or []}
