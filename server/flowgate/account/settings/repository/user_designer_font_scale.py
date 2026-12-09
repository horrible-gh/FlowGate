"""CRUD for the user_designer_font_scale table (migration 226).

One row per user: the Designer's six font size values (F160-3) — overall and the chat / document / panel / code / terminal areas, in
percent. The row is separate from ``user_ui_settings`` for the reason ``user_designer_layout`` is: that row's existence
means "this person chose a finished-card retention", and changing a font size must not create it.

Same shape as ``user_designer_layout``: reading never creates a row, ``upsert`` is the single write, and its SET list
holds only the columns the request sent.
"""
from __future__ import annotations

from typing import Optional

from flowgate.infra.db.connection import get_store

SCALE_COLUMNS = ("scale_all", "scale_chat", "scale_document", "scale_panel", "scale_code", "scale_terminal")

_SELECT = (
    "SELECT user_id, " + ", ".join(SCALE_COLUMNS) + ", created_at, updated_at "
    "FROM user_designer_font_scale WHERE user_id = ?"
)


def get(user_id: str) -> Optional[dict]:
    """Return this user's stored values, or None when they have never saved one."""
    return get_store()._fetch_one(_SELECT, [user_id])


def upsert(
    user_id: str,
    *,
    columns: dict,
    unset_columns: dict,
    updated_at: str,
) -> None:
    """Write only the values in ``columns``; a new row takes the rest from ``unset_columns``."""
    if not columns:
        raise ValueError("upsert requires at least one column")

    values = [
        columns[name] if name in columns else unset_columns[name]
        for name in SCALE_COLUMNS
    ]
    set_parts = [f"{name} = excluded.{name}" for name in SCALE_COLUMNS if name in columns]
    set_parts.append("updated_at = excluded.updated_at")
    placeholders = ", ".join(["?"] * (len(SCALE_COLUMNS) + 3))
    get_store()._execute(
        "INSERT INTO user_designer_font_scale "
        "(user_id, " + ", ".join(SCALE_COLUMNS) + ", created_at, updated_at) "
        f"VALUES ({placeholders}) "
        "ON CONFLICT (user_id) DO UPDATE SET " + ", ".join(set_parts),
        [user_id, *values, updated_at, updated_at],
    )
