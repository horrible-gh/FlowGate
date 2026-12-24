"""CRUD for the user_ui_settings table.

One row per user, holding the non-chat UI preferences.  Today that is a single column,
``ai_finished_card_retention_minutes`` — how long a finished AI-run card survives in the
header monitor.

The absence of a row is itself the answer to "has this person ever chosen a retention", so nothing here creates one implicitly: read paths call :func:`get` only,
:func:`upsert` is the single write and its only caller is the PATCH handler.

The SET list is built from the columns the request actually sent even though there is
only one of them today.  The schema has that shape so the day a second UI
preference lands, saving one of them cannot silently rewrite the other.
"""
from __future__ import annotations

from typing import Optional

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store

_u = tables.user_ui_settings.c

# The setting columns, in INSERT order.  A tuple so the SET
# list below is built from the same source as the VALUES list.
SETTING_COLUMNS = ("ai_finished_card_retention_minutes",)


def get(user_id: str) -> Optional[dict]:
    """Return this user's stored row, or None when they have never saved."""
    return get_store()._fetch_one(
        sa.select(_u.user_id, _u.ai_finished_card_retention_minutes, _u.created_at, _u.updated_at)
        .where(_u.user_id == user_id)
    )


def upsert(
    user_id: str,
    *,
    columns: dict,
    unset_columns: dict,
    updated_at: str,
) -> None:
    """Write only the columns in ``columns``; fill the rest on INSERT from ``unset_columns``.

    The UPDATE branch touches the sent columns plus ``updated_at`` and nothing else —
    notably not ``created_at``, which would otherwise be reset on every save and stop
    meaning "when this row first appeared".
    """
    if not columns:
        # An empty patch must not reach storage at all: a row written here would flip
        # "this user has never saved" to false for somebody who chose nothing
        #.
        raise ValueError("upsert requires at least one column")

    values = [
        columns[name] if name in columns else unset_columns[name]
        for name in SETTING_COLUMNS
    ]
    set_parts = [f"{name} = excluded.{name}" for name in SETTING_COLUMNS if name in columns]
    set_parts.append("updated_at = excluded.updated_at")
    placeholders = ", ".join(["?"] * (len(SETTING_COLUMNS) + 3))
    get_store()._execute(
        "INSERT INTO user_ui_settings "
        "(user_id, " + ", ".join(SETTING_COLUMNS) + ", created_at, updated_at) "
        f"VALUES ({placeholders}) "
        "ON CONFLICT (user_id) DO UPDATE SET " + ", ".join(set_parts),
        [user_id, *values, updated_at, updated_at],
    )
