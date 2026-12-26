"""CRUD for the user_chat_flow_provider table.

One row per (user, project, Flow): the AI picked in that Flow's chats. NULL (or no row) =
the user's default AI; a soft-deleted AI reads as NULL. Kept out of
``user_chat_source_access``, whose upsert clears the one-shot claim on every save.
"""
from __future__ import annotations

from typing import Optional

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store

_f = tables.user_chat_flow_provider.c
_p = tables.ai_providers.c


def get(user_id: str, project_id: str, group_id: str) -> Optional[dict]:
    row = get_store()._fetch_one(
        sa.select(_f.user_id, _f.project_id, _f.group_id, _f.provider_id, _f.created_at, _f.updated_at,
                  _p.deleted_at.label("provider_deleted_at"))
        .select_from(tables.user_chat_flow_provider)
        .outerjoin(tables.ai_providers, _p.provider_id == _f.provider_id)
        .where(_f.user_id == user_id, _f.project_id == project_id, _f.group_id == group_id))
    if row is None:
        return None
    provider_id = row.get("provider_id")
    if provider_id and row.get("provider_deleted_at"):
        provider_id = None
    return {
        "user_id": row.get("user_id"),
        "project_id": row.get("project_id"),
        "group_id": row.get("group_id"),
        "provider_id": provider_id or None,
        "created_at": row.get("created_at"),
        "updated_at": row.get("updated_at"),
    }


def upsert(user_id: str, project_id: str, group_id: str, provider_id: Optional[str], updated_at: str) -> None:
    get_store()._execute(
        "INSERT INTO user_chat_flow_provider (user_id, project_id, group_id, provider_id, created_at, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?) "
        "ON CONFLICT (user_id, project_id, group_id) DO UPDATE SET provider_id = excluded.provider_id, "
        "updated_at = excluded.updated_at",
        [user_id, project_id, group_id, provider_id, updated_at, updated_at],
    )
