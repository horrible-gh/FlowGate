"""CRUD for the user_chat_flow_provider table.

One row per (user, project, Flow): the AI picked in that Flow's chats. NULL (or no row) =
the user's default AI; a soft-deleted AI reads as NULL. Kept out of
``user_chat_source_access``, whose upsert clears the one-shot claim on every save.
"""
from __future__ import annotations

from typing import Optional

from flowgate.infra.db.connection import get_store


def get(user_id: str, project_id: str, group_id: str) -> Optional[dict]:
    row = get_store()._fetch_one(
        "SELECT f.user_id, f.project_id, f.group_id, f.provider_id, f.created_at, f.updated_at, "
        "p.deleted_at AS provider_deleted_at "
        "FROM user_chat_flow_provider f LEFT JOIN ai_providers p ON p.provider_id = f.provider_id "
        "WHERE f.user_id = ? AND f.project_id = ? AND f.group_id = ?",
        [user_id, project_id, group_id],
    )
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
