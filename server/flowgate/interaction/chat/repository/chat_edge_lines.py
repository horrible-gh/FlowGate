"""Reads of the chat_edge_lines table: the lines a chat AI gets at each edge level.

The migration puts the first lines in once; from then on the table is the only source and is changed in the
database only, so nothing here writes to it.
"""
from __future__ import annotations

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store

_l = tables.chat_edge_lines.c
_FLAG = {"low": _l.for_low, "mid": _l.for_mid, "high": _l.for_high}


def of_level(level: str) -> list[dict]:
    """The enabled lines of ``level`` (``low`` / ``mid`` / ``high``) in the order they are sent."""
    rows = get_store()._fetch_all(
        sa.select(_l.line_key, _l.text_ko, _l.text_en, _l.text_ja, _l.only_when_step_missing)
        .where(_FLAG[level] == 1, _l.enabled == 1).order_by(_l.sort_order, _l.line_key))
    return [dict(row) for row in rows or []]
