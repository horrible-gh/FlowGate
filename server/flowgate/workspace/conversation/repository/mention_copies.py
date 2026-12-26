"""CRUD for the document_mention_copies table.

One row per (user, doc): the last mention block the user copied to hand the document off to an
AI worker, so the document header can persistently show "<mention name> · copied HH:MM" across reloads,
tabs, and devices. A new copy overwrites the previous via UPSERT — the badge shows only the most
recent. The label is derived on the client from mention_kind; the server stores the
stable code only, keeping the badge locale-correct.

The upsert is SQL text: ON CONFLICT is spelled differently per database and the store translates it.
"""
from __future__ import annotations

from typing import Optional

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store, now_iso

_m = tables.document_mention_copies.c


def upsert(user_id: str, doc_id: str, mention_kind: str) -> dict:
    """Record (or overwrite) the user's last copied mention for a document; return the row."""
    now = now_iso()
    get_store()._execute(
        "INSERT INTO document_mention_copies (user_id, doc_id, mention_kind, copied_at) "
        "VALUES (?, ?, ?, ?) "
        "ON CONFLICT(user_id, doc_id) DO UPDATE SET "
        "mention_kind = excluded.mention_kind, copied_at = excluded.copied_at",
        [user_id, doc_id, mention_kind, now],
    )
    return get(user_id, doc_id)  # type: ignore[return-value]


def get(user_id: str, doc_id: str) -> Optional[dict]:
    """Return the user's last copied-mention state for a document, or None if never copied."""
    return get_store()._fetch_one(
        sa.select(_m.user_id, _m.doc_id, _m.mention_kind, _m.copied_at)
        .where(_m.user_id == user_id, _m.doc_id == doc_id)
    )
