"""Each user's settings of one chat (migrations 185 and 186): the context checkpoint.

    context_checkpoint_seq   the seq of the message the checkpoint is set on. NULL = no checkpoint.
                             Applied only while the user's context mode is [checkpoint].
    context_checkpoint_kind  'include' (send from this message) or 'exclude' (send from the next
                             message). NULL reads as 'include' (rows written before migration 186).

The older AI and execution limit columns are no longer read or written (migration 224 moved them).
"""
from __future__ import annotations

from typing import Optional

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store, now_iso

_s = tables.user_conversation_settings.c

COLUMNS = ("context_checkpoint_seq", "context_checkpoint_kind")
CHECKPOINT_KINDS = ("include", "exclude")
CHECKPOINT_KIND_DEFAULT = "include"


def get(user_id: str, doc_id: str) -> Optional[dict]:
    """The stored row as {context_checkpoint_seq, context_checkpoint_kind, updated_at}, or None."""
    row = get_store()._fetch_one(
        sa.select(_s.context_checkpoint_seq, _s.context_checkpoint_kind, _s.updated_at)
        .where(_s.user_id == user_id, _s.doc_id == doc_id)
    )
    if row is None:
        return None
    seq = row.get("context_checkpoint_seq")
    seq = int(seq) if seq is not None else None
    kind = row.get("context_checkpoint_kind")
    return {
        "context_checkpoint_seq": seq,
        # No checkpoint, no kind; an unknown stored kind reads as the default rather than stopping a chat.
        "context_checkpoint_kind": (kind if kind in CHECKPOINT_KINDS else CHECKPOINT_KIND_DEFAULT) if seq is not None else None,
        "updated_at": row.get("updated_at"),
    }


def upsert(user_id: str, doc_id: str, values: dict) -> None:
    """Write only the columns present in ``values`` (a subset of COLUMNS)."""
    columns = [c for c in COLUMNS if c in values]
    if not columns:
        return
    now = now_iso()
    names = ", ".join(columns)
    marks = ", ".join("?" for _ in columns)
    updates = ", ".join(f"{c} = excluded.{c}" for c in columns)
    get_store()._execute(
        f"INSERT INTO user_conversation_settings (user_id, doc_id, {names}, updated_at) "
        f"VALUES (?, ?, {marks}, ?) "
        f"ON CONFLICT(user_id, doc_id) DO UPDATE SET {updates}, updated_at = excluded.updated_at",
        [user_id, doc_id, *[values[c] for c in columns], now],
    )
