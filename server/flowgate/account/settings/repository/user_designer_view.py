"""CRUD for the user_designer_view table (migration 227).

One row per user: the Designer's tab visibility (which of the project explorer / file explorer / palette / conversation / Git
tabs are hidden, 0 or 1) and the layout density it starts in, plus the right-hand tab order and the tabs taken out into floating windows (migration 228). The row is separate from ``user_ui_settings`` for the
reason ``user_designer_layout`` is: that row's existence means "this person chose a finished-card retention", and hiding a tab
must not create it.

Same shape as ``user_designer_font_scale``: reading never creates a row, ``upsert`` is the single write, and its SET list holds
only the columns the request sent.
"""
from __future__ import annotations

from typing import Optional

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store

_v = tables.user_designer_view.c

VIEW_COLUMNS = (
    "hide_project", "hide_file", "hide_palette", "hide_conversation", "hide_git", "start_density",
    # migration 228: the right-hand tab order and the tabs taken out into floating windows.
    "right_tab_order", "right_tab_floating",
)


def get(user_id: str) -> Optional[dict]:
    """Return this user's stored values, or None when they have never saved one."""
    columns = [_v[name] for name in VIEW_COLUMNS]
    return get_store()._fetch_one(
        sa.select(_v.user_id, *columns, _v.created_at, _v.updated_at).where(_v.user_id == user_id)
    )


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
        for name in VIEW_COLUMNS
    ]
    set_parts = [f"{name} = excluded.{name}" for name in VIEW_COLUMNS if name in columns]
    set_parts.append("updated_at = excluded.updated_at")
    placeholders = ", ".join(["?"] * (len(VIEW_COLUMNS) + 3))
    get_store()._execute(
        "INSERT INTO user_designer_view "
        "(user_id, " + ", ".join(VIEW_COLUMNS) + ", created_at, updated_at) "
        f"VALUES ({placeholders}) "
        "ON CONFLICT (user_id) DO UPDATE SET " + ", ".join(set_parts),
        [user_id, *values, updated_at, updated_at],
    )
