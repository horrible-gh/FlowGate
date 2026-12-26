"""What the chat card layout remembers between placements (migration 229). Storage only; the rules live in
``card_tidy``.

- ``graph_layout_undo``: the positions the cards had before a tidy (``save_undo``), restored once by ``undo``
  (``layout.undo_id`` of a placement).
- ``chat_card_layout_marks``: each card a chat placed at a computed position and the card before it (``mark_placed``).
  A person moving it within ``card_tidy.LEARN_WINDOW_SEC`` (``learn_moves``, called after the Canvas layout save)
  records one sample (axis, gap); ``learned`` gives the auto mode's direction and gap from them.
- ``user_canvas_width``: the Canvas width (world units) the user last looked at (``save_width`` / ``width``).
"""
from __future__ import annotations

import json
import logging
import secrets
from datetime import datetime, timezone
from typing import Mapping, Optional

import sqlalchemy as sa

from flowgate.flow.graph.store.layout_store import utc_now_ms
from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store

_log = logging.getLogger(__name__)
_u = tables.graph_layout_undo.c
_m = tables.chat_card_layout_marks.c
_w = tables.user_canvas_width.c
UNDO_PREFIX = "lu_"
LAST_UNDO = "last"      # asked instead of an undo id: the Flow's latest tidy


# ── undo ────────────────────────────────────────────────────────────────────


def save_undo(flow_id: str, user_id: Optional[str], before: Mapping[str, tuple[float, float]]) -> str:
    """A new undo id holding ``before`` (``{node_key: (x, y)}`` the tidied cards had)."""
    undo_id = UNDO_PREFIX + secrets.token_hex(8)
    get_store()._execute(sa.insert(tables.graph_layout_undo).values(
        undo_id=undo_id, group_id=flow_id, user_id=user_id,
        positions=json.dumps({k: [float(x), float(y)] for k, (x, y) in before.items()}, sort_keys=True),
        created_at=utc_now_ms(), used_at=None))
    return undo_id


def undo_row(flow_id: str, undo_id: str) -> Optional[dict]:
    """``{positions: {node_key: (x, y)}, used: bool}`` of this Flow's undo id; None: unknown here."""
    row = get_store()._fetch_one(
        sa.select(_u.positions, _u.used_at).where(_u.undo_id == undo_id, _u.group_id == flow_id))
    if not row:
        return None
    try:
        raw = json.loads(row["positions"] or "{}")
    except ValueError:
        raw = {}
    return {"positions": {k: (float(v[0]), float(v[1])) for k, v in raw.items()}, "used": bool(row.get("used_at"))}


def last_undo_id(flow_id: str) -> Optional[str]:
    """The undo id of this Flow's latest tidy, used or not; None: no tidy yet."""
    row = get_store()._fetch_one(
        "SELECT undo_id FROM graph_layout_undo WHERE group_id = ? ORDER BY created_at DESC LIMIT 1", [flow_id])
    return row["undo_id"] if row else None


def last_tidy(flow_id: str) -> str:
    """Whether this Flow has a tidy to put back: ``none``, ``can_be_put_back`` or ``already_put_back``."""
    undo_id = last_undo_id(flow_id)
    row = undo_row(flow_id, undo_id) if undo_id else None
    if row is None:
        return "none"
    return "already_put_back" if row["used"] else "can_be_put_back"


def mark_undo_used(undo_id: str) -> None:
    get_store()._execute(sa.update(tables.graph_layout_undo).where(_u.undo_id == undo_id).values(used_at=utc_now_ms()))


# ── placed cards and the auto mode's learning ──────────────────────────────


def mark_placed(flow_id: str, user_id: Optional[str], placed: Mapping[str, tuple[float, float, Optional[str]]]) -> None:
    """``{node_key: (x, y, anchor_key)}`` the chat just placed at computed positions (a new placement of the same key
    starts again)."""
    now = utc_now_ms()
    for key, (x, y, anchor) in placed.items():
        get_store()._execute(
            "INSERT INTO chat_card_layout_marks (group_id, node_key, user_id, anchor_key, x, y, placed_at, "
            "sample_direction, sample_gap, moved_at) VALUES (?, ?, ?, ?, ?, ?, ?, NULL, NULL, NULL) "
            "ON CONFLICT (group_id, node_key) DO UPDATE SET user_id = excluded.user_id, "
            "anchor_key = excluded.anchor_key, x = excluded.x, y = excluded.y, placed_at = excluded.placed_at, "
            "sample_direction = NULL, sample_gap = NULL, moved_at = NULL",
            [flow_id, key, user_id, anchor, float(x), float(y), now],
        )


def placed_since(flow_id: str, undo_id: str) -> dict[str, tuple[float, float]]:
    """``{node_key: (x, y)}`` where a chat put its cards with the tidy ``undo_id`` or later."""
    rows = get_store()._fetch_all(
        "SELECT node_key, x, y FROM chat_card_layout_marks WHERE group_id = ? AND placed_at >= "
        "(SELECT created_at FROM graph_layout_undo WHERE undo_id = ?)", [flow_id, undo_id])
    return {r["node_key"]: (float(r["x"]), float(r["y"])) for r in rows or []}


def tidied_at(undo_id: str) -> str:
    """When the tidy ``undo_id`` was made; empty: unknown."""
    row = get_store()._fetch_one("SELECT created_at FROM graph_layout_undo WHERE undo_id = ?", [undo_id])
    return str(row["created_at"]) if row else ""


def move_marks(flow_id: str, moved: Mapping[str, tuple[float, float]]) -> None:
    """The server moved these placed cards itself: they still stand where the chat put them, not where a person did."""
    for key, (x, y) in moved.items():
        get_store()._execute("UPDATE chat_card_layout_marks SET x = ?, y = ? WHERE group_id = ? AND node_key = ?",
                             [float(x), float(y), flow_id, key])


def _age_sec(stamp: Optional[str], now: datetime) -> Optional[float]:
    try:
        then = datetime.fromisoformat(str(stamp))
    except (TypeError, ValueError):
        return None
    if then.tzinfo is None:
        then = then.replace(tzinfo=timezone.utc)
    return (now - then).total_seconds()


def learn_moves(flow_id: str, user_id: Optional[str], moved: Mapping[str, tuple[float, float]],
                positions: Mapping[str, tuple[float, float]]) -> int:
    """The person's moves of cards their chat placed within the window: one sample each (a later move within the
    window replaces it). Returns the samples recorded."""
    from flowgate.flow.graph.model import card_tidy
    if not user_id or not moved:
        return 0
    keys = sorted(moved)
    marks = get_store()._fetch_all(
        sa.select(_m.node_key, _m.anchor_key, _m.x, _m.y, _m.placed_at)
        .where(_m.group_id == flow_id, _m.user_id == user_id, _m.node_key.in_(keys))) or []
    now = datetime.now(timezone.utc)
    recorded = 0
    for mark in marks:
        age = _age_sec(mark["placed_at"], now)
        if age is None or age < 0 or age > card_tidy.LEARN_WINDOW_SEC:
            continue
        x, y = moved[mark["node_key"]]
        if abs(x - float(mark["x"])) < 1 and abs(y - float(mark["y"])) < 1:
            continue
        sample = card_tidy.move_sample(positions.get(mark["anchor_key"]) if mark["anchor_key"] else None, (x, y))
        if sample is None:
            continue
        get_store()._execute(
            sa.update(tables.chat_card_layout_marks)
            .where(_m.group_id == flow_id, _m.node_key == mark["node_key"])
            .values(sample_direction=sample[0], sample_gap=float(sample[1]), moved_at=utc_now_ms()))
        recorded += 1
    return recorded


def samples(user_id: Optional[str]) -> list[tuple[str, float]]:
    """This user's move samples, newest first."""
    if not user_id:
        return []
    from flowgate.flow.graph.model import card_tidy
    rows = get_store()._fetch_all(
        sa.select(_m.sample_direction, _m.sample_gap)
        .where(_m.user_id == user_id, _m.sample_direction.is_not(None))
        .order_by(_m.moved_at.desc()).limit(int(card_tidy.LEARN_RECENT))) or []
    return [(r["sample_direction"], float(r["sample_gap"] or 0)) for r in rows]


# ── the Canvas width the user last looked at ───────────────────────────────


def save_width(user_id: Optional[str], width: float) -> None:
    if not user_id or not width or width <= 0:
        return
    now = utc_now_ms()
    get_store()._execute(
        "INSERT INTO user_canvas_width (user_id, width, updated_at) VALUES (?, ?, ?) "
        "ON CONFLICT (user_id) DO UPDATE SET width = excluded.width, updated_at = excluded.updated_at",
        [user_id, float(width), now])


def width(user_id: Optional[str]) -> Optional[float]:
    if not user_id:
        return None
    row = get_store()._fetch_one(sa.select(_w.width).where(_w.user_id == user_id))
    return float(row["width"]) if row and row.get("width") else None


def after_canvas_save(flow_id: str, user_id: Optional[str], moved: Mapping[str, tuple[float, float]],
                      view_width: Optional[float]) -> None:
    """Called after a Canvas layout save committed: the auto mode's samples and the viewed width. Never fails the
    save (logged, ids only)."""
    try:
        if view_width:
            save_width(user_id, view_width)
        if moved:
            from flowgate.flow.graph.store import layout_store
            learn_moves(flow_id, user_id, moved, layout_store.positions(flow_id))
    except Exception:  # noqa: BLE001 - a lost sample only delays the learning
        _log.warning("card layout learning failed flow=%s user=%s", flow_id, user_id, exc_info=True)
