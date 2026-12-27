"""Line store (migration 218_graph_lines.sql): the line facts arrows cannot tell.

- ``graph_line_mainlines``: per branch card, the target of its "continue the line" arrow (no row: the arrow connected
  first). A stale row (its arrow gone) is ignored by the computation, never an error.
- ``graph_line_pins``: per pinned line number, its first card. A pinned number never moves and is never handed to
  another line, also after its card is removed (the row stays).
- ``graph_line_edge_order``: per arrow (edge id), the sequence it was first connected in. "The arrow connected first"
  of a branch is read from it, never from the order a save request lists its edges in. A draft save records the arrows
  new to it (an arrow whose end moved is new again); arrows saved before the migration are recorded in their stored
  order the first time the Flow is saved.

Line numbers themselves are never stored: they are computed from the arrows on every read (``line_model.compute``).
The rows live beside the draft and the revisions, so a confirmation or a Time Machine rewind never touches them and a
draft save only adds arrow sequences. Before the migration the tables are missing: every Flow reads with the stored
edge order, the default arrows and no pins, and a write is refused by the caller (``available``).
SQL text is written in the SQLite/PostgreSQL form; ``db/dialect.py`` rewrites it for MySQL.
"""
from __future__ import annotations

from typing import Optional

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store
from flowgate.flow.graph.store.layout_store import utc_now_ms

_m = tables.graph_line_mainlines.c
_p = tables.graph_line_pins.c
_o = tables.graph_line_edge_order.c

MAINLINE_TABLE = "graph_line_mainlines"
PIN_TABLE = "graph_line_pins"
ORDER_TABLE = "graph_line_edge_order"


def available() -> bool:
    store = get_store()
    return store.table_exists(MAINLINE_TABLE) and store.table_exists(PIN_TABLE)


def mainlines(flow_id: str) -> dict[str, str]:
    """``branch card -> target`` of the Flow."""
    if not available():
        return {}
    rows = get_store()._fetch_all(
        sa.select(_m.source_node_key, _m.target_node_key).where(_m.group_id == flow_id))
    return {r["source_node_key"]: r["target_node_key"] for r in rows or []}


def set_mainline(flow_id: str, source: str, target: Optional[str], by: Optional[str]) -> None:
    """Inside the caller's Flow guard. ``target`` None: back to the default (the arrow connected first)."""
    store = get_store()
    if target is None:
        store._execute("DELETE FROM graph_line_mainlines WHERE group_id = ? AND source_node_key = ?", [flow_id, source])
        return
    store._execute(
        "INSERT INTO graph_line_mainlines (group_id, source_node_key, target_node_key, updated_at, updated_by) "
        "VALUES (?, ?, ?, ?, ?) ON CONFLICT (group_id, source_node_key) DO UPDATE SET "
        "target_node_key = excluded.target_node_key, updated_at = excluded.updated_at, updated_by = excluded.updated_by",
        [flow_id, source, target, utc_now_ms(), by],
    )


def pins(flow_id: str) -> dict[int, str]:
    """``line number -> first card`` of the Flow's pinned lines."""
    if not available():
        return {}
    rows = get_store()._fetch_all(
        sa.select(_p.line_no, _p.head_node_key).where(_p.group_id == flow_id))
    return {int(r["line_no"]): r["head_node_key"] for r in rows or []}


def pin(flow_id: str, line_no: int, head_node_key: str) -> bool:
    """Inside the caller's Flow guard. Records the pin once; True when a row was written (a pinned number or card
    keeps its first pin)."""
    return get_store()._execute_affected(
        "INSERT INTO graph_line_pins (group_id, line_no, head_node_key, pinned_at) VALUES (?, ?, ?, ?) "
        "ON CONFLICT DO NOTHING",
        [flow_id, int(line_no), head_node_key, utc_now_ms()],
    ) == 1


def order_available() -> bool:
    return get_store().table_exists(ORDER_TABLE)


def edge_order(flow_id: str) -> dict[str, int]:
    """``edge id -> connection sequence`` of the Flow's arrows (empty before the migration)."""
    if not order_available():
        return {}
    rows = get_store()._fetch_all(sa.select(_o.edge_id, _o.seq).where(_o.group_id == flow_id))
    return {r["edge_id"]: int(r["seq"]) for r in rows or []}


def record_edges(flow_id: str, known_ids: list, new_ids: list, places: Optional[dict] = None) -> None:
    """Inside the draft save's Flow guard. ``known_ids``: the arrows of the definition the save replaces, in its stored
    order (recorded once, the first time: a Flow saved before the migration); ``new_ids``: the arrows this save
    connects, in request order (each takes the next sequence, also when its id had one: a moved or re-added arrow is
    connected now). An arrow already recorded keeps its sequence whatever order a later request lists it in.
    ``places``: new arrow -> the arrow whose sequence it takes over (it stands in for a deleted card's arrow)."""
    if not order_available():
        return
    store = get_store()
    current = edge_order(flow_id)
    seq = max(current.values(), default=0)
    for edge_id in known_ids:
        if edge_id not in current:
            seq += 1
            store._execute(sa.insert(tables.graph_line_edge_order).values(group_id=flow_id, edge_id=edge_id, seq=seq))
            current[edge_id] = seq
    taken_over = {new: current[old] for new, old in (places or {}).items() if old in current}
    for edge_id in new_ids:
        if edge_id in current:
            store._execute(
                sa.delete(tables.graph_line_edge_order).where(_o.group_id == flow_id, _o.edge_id == edge_id))
            del current[edge_id]
    for edge_id in new_ids:
        if edge_id in current:
            continue
        place = taken_over.get(edge_id)
        if place is None:
            seq += 1
            place = seq
        store._execute(sa.insert(tables.graph_line_edge_order).values(group_id=flow_id, edge_id=edge_id, seq=place))
        current[edge_id] = place
