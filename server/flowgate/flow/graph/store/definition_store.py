"""Graph definition store: one draft per Flow and immutable confirmed revisions.

DB0010 T07~T12 (migration 142_graph_definitions.sql), queries §4.3 Q-R5 / Q-R6 / Q-R6b / Q-W7 /
Q-W8 ①~③⑦. A draft is replaced as a whole on every save; a revision row and its nodes / edges are
inserted once and never updated or deleted here (DB0010 I-05). Coordinates are not stored here.
Which subflow a card is inside of is stored by ``subflow_store``; every read and write here carries it along.
"""
from __future__ import annotations

import json
from typing import Any, Optional

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store

from flowgate.flow.graph.model import subflow
from flowgate.flow.graph.store import subflow_store
from flowgate.flow.graph.store.layout_store import utc_now_ms

DEFINITION_TABLE = "graph_drafts"

_d = tables.graph_drafts.c
_dn = tables.graph_draft_nodes.c
_de = tables.graph_draft_edges.c
_r = tables.graph_revisions.c
_rn = tables.graph_revision_nodes.c
_re = tables.graph_revision_edges.c

_NODE_COLUMNS = (
    "node_key", "ordinal", "node_type", "doc_type", "palette_item_id", "label",
    "assignee_kind", "assignee_user_id", "assignee_provider_id",
)
_EDGE_COLUMNS = ("edge_id", "ordinal", "source_node_key", "target_node_key", "condition_json")


def _of_flow(flow_id: str):
    """The draft header of the Flow. SQLite lets this key hold NULL and ``== None`` would match it: a missing value
    matches no row."""
    return sa.null() if flow_id is None else _d.group_id == flow_id


def available() -> bool:
    """False until migration 142 is applied (callers then see "no draft, no revision")."""
    return get_store().table_exists(DEFINITION_TABLE)


def _node(row: dict) -> dict:
    return {k: row.get(k) for k in (
        "node_key", "node_type", "doc_type", "palette_item_id", "label",
        "assignee_kind", "assignee_user_id", "assignee_provider_id",
    )}


def _edge(row: dict) -> dict:
    raw = row.get("condition_json")
    return {
        "edge_id": row["edge_id"],
        "source": row["source_node_key"],
        "target": row["target_node_key"],
        "condition": json.loads(raw) if raw else None,
    }


# ── Drafts (T07~T09) ─────────────────────────────────────────────────────────

def draft_header(flow_id: str) -> Optional[dict]:
    """Q-R5 header."""
    if not available():
        return None
    row = get_store()._fetch_one(
        sa.select(_d.group_id, _d.draft_version, _d.base_revision_no, _d.created_at, _d.created_by, _d.updated_at,
                  _d.updated_by).where(_of_flow(flow_id)))
    return dict(row) if row else None


def draft(flow_id: str) -> Optional[dict]:
    """Q-R5: header + nodes + edges in request order, or None."""
    head = draft_header(flow_id)
    if head is None:
        return None
    store = get_store()
    nodes = store._fetch_all(
        sa.select(*(_dn[name] for name in _NODE_COLUMNS)).where(_dn.group_id == flow_id).order_by(_dn.ordinal))
    edges = store._fetch_all(
        sa.select(*(_de[name] for name in _EDGE_COLUMNS)).where(_de.group_id == flow_id).order_by(_de.ordinal))
    return {**head, "nodes": subflow_store.attach([_node(dict(r)) for r in nodes or []],
                                                  subflow_store.draft_members(flow_id)),
            "edges": [_edge(dict(r)) for r in edges or []]}


def create_draft(flow_id: str, base_revision_no: Optional[int], by: Optional[str]) -> int:
    """Q-W7 first save (``draft_version = 0`` request). Returns affected rows (1, or 0 if one exists)."""
    now = utc_now_ms()
    return get_store()._execute_affected(
        "INSERT INTO graph_drafts (group_id, draft_version, base_revision_no, created_at, created_by, "
        "updated_at, updated_by) VALUES (?, 1, ?, ?, ?, ?, ?) ON CONFLICT (group_id) DO NOTHING",
        [flow_id, base_revision_no, now, by, now, by],
    )


def bump_draft(flow_id: str, expected_version: int, by: Optional[str]) -> int:
    """Q-W7 later save: conditional version bump. 0 rows = ``draft_version_conflict``."""
    return get_store()._execute_affected(
        sa.update(tables.graph_drafts).where(_of_flow(flow_id), _d.draft_version == expected_version)
        .values(draft_version=_d.draft_version + 1, updated_at=utc_now_ms(), updated_by=by))


def replace_draft_content(flow_id: str, nodes: list[dict], edges: list[dict]) -> None:
    """Q-W7 tail: the draft's nodes and edges replaced as a whole, ordinal = request order."""
    store = get_store()
    subflow_store.clear_draft(flow_id)
    store._execute(sa.delete(tables.graph_draft_edges).where(_de.group_id == flow_id))
    store._execute(sa.delete(tables.graph_draft_nodes).where(_dn.group_id == flow_id))
    for ordinal, n in enumerate(nodes):
        store._execute(sa.insert(tables.graph_draft_nodes).values(
            group_id=flow_id, node_key=n["node_key"], ordinal=ordinal, node_type=n["node_type"],
            doc_type=n.get("doc_type"), palette_item_id=n.get("palette_item_id"), label=n["label"],
            assignee_kind=n.get("assignee_kind"), assignee_user_id=n.get("assignee_user_id"),
            assignee_provider_id=n.get("assignee_provider_id")))
    for ordinal, e in enumerate(edges):
        condition = e.get("condition")
        store._execute(sa.insert(tables.graph_draft_edges).values(
            group_id=flow_id, edge_id=e["edge_id"], ordinal=ordinal, source_node_key=e["source"],
            target_node_key=e["target"],
            condition_json=None if condition is None else json.dumps(condition, ensure_ascii=False, sort_keys=True)))
    subflow_store.write_draft(flow_id, nodes)


def rebase_draft(flow_id: str, draft_version: int, base_revision_no: int) -> int:
    """the draft an idle run's save adoption confirmed (``confirm.adopt_saved_draft``) stays as the Flow's draft,
    on the revision it became, with its version: a later save still compares its ``draft_version`` with it, so a save
    made on an older read is refused (``draft_version_conflict``) instead of starting a new draft over the adopted
    one. ``updated_at`` is left as it was (``settled_draft``). Returns affected rows."""
    return get_store()._execute_affected(
        sa.update(tables.graph_drafts).where(_of_flow(flow_id), _d.draft_version == draft_version)
        .values(base_revision_no=base_revision_no))


def settled_draft(flow_id: str, record: Optional[dict] = None) -> bool:
    """``record`` (the Flow's draft when omitted) holds nothing to confirm: it is the draft an idle run's save
    adoption made the latest revision of (``rebase_draft``) — on that revision, the version it was made from, saved no
    later than it was confirmed, the same nodes and edges."""
    record = record if record is not None else draft(flow_id)
    if record is None:
        return False
    latest = latest_revision_no(flow_id)
    if latest is None or record.get("base_revision_no") != latest:
        return False
    rev = revision(flow_id, latest)
    if rev is None or rev.get("source_draft_version") != record.get("draft_version"):
        return False
    saved, confirmed = _instant(record.get("updated_at")), _instant(rev.get("confirmed_at"))
    if saved is None or confirmed is None or saved > confirmed:
        return False
    return rev["nodes"] == record["nodes"] and rev["edges"] == record["edges"]


def _instant(value: Any) -> Optional[str]:
    """A stored ``utc_now_ms`` instant (an ISO string, or a driver's datetime) in one comparable form."""
    if value is None:
        return None
    if hasattr(value, "isoformat"):
        value = value.isoformat(timespec="milliseconds")
    return str(value).replace(" ", "T")


def delete_draft(flow_id: str) -> None:
    """Q-W8 ⑦: nodes and edges go with it (CASCADE, and explicitly for FK-off SQLite connections)."""
    store = get_store()
    subflow_store.clear_draft(flow_id)
    store._execute(sa.delete(tables.graph_draft_edges).where(_de.group_id == flow_id))
    store._execute(sa.delete(tables.graph_draft_nodes).where(_dn.group_id == flow_id))
    store._execute(sa.delete(tables.graph_drafts).where(_of_flow(flow_id)))


# ── Revisions (T10~T12) ──────────────────────────────────────────────────────

def latest_revision_no(flow_id: str) -> Optional[int]:
    """Q-R6."""
    if not available():
        return None
    row = get_store()._fetch_one(
        sa.select(sa.func.max(_r.revision_no).label("latest")).where(_r.group_id == flow_id))
    value = (row or {}).get("latest")
    return int(value) if value is not None else None


def revision(flow_id: str, revision_no: int) -> Optional[dict]:
    """Q-R6b: header + nodes + edges, or None."""
    if not available():
        return None
    store = get_store()
    head = store._fetch_one(
        sa.select(_r.group_id, _r.revision_no, _r.source_draft_version, _r.base_revision_no, _r.confirmed_at,
                  _r.confirmed_by).where(_r.group_id == flow_id, _r.revision_no == revision_no))
    if head is None:
        return None
    nodes = store._fetch_all(
        sa.select(*(_rn[name] for name in _NODE_COLUMNS))
        .where(_rn.group_id == flow_id, _rn.revision_no == revision_no).order_by(_rn.ordinal))
    edges = store._fetch_all(
        sa.select(*(_re[name] for name in _EDGE_COLUMNS))
        .where(_re.group_id == flow_id, _re.revision_no == revision_no).order_by(_re.ordinal))
    return {**dict(head), "nodes": subflow_store.attach([_node(dict(r)) for r in nodes or []],
                                                        subflow_store.revision_members(flow_id, revision_no)),
            "edges": [_edge(dict(r)) for r in edges or []]}


def run_revision(flow_id: str, revision_no: int) -> Optional[dict]:
    """``revision`` as a run takes it: its subflows expanded (``model.subflow.expand``), so the cards inside a subflow
    are ordinary cards and the subflow card is gone. The same as ``revision`` when it has no subflow."""
    record = revision(flow_id, revision_no)
    return dict(subflow.expand(record)) if record is not None else None


def insert_revision_from_draft(flow_id: str, revision_no: int, draft_version: int,
                               base_revision_no: Optional[int], by: Optional[str]) -> str:
    """Q-W8 ①~③: the revision header, then the draft's nodes and edges copied as they are.

    ``INSERT … SELECT`` keeps draft and revision content from diverging. The revision edge FKs
    reject a dangling edge (validation refuses one first). Returns ``confirmed_at``.
    """
    store = get_store()
    now = utc_now_ms()
    node_columns, edge_columns = ", ".join(_NODE_COLUMNS), ", ".join(_EDGE_COLUMNS)
    store._execute(
        "INSERT INTO graph_revisions (group_id, revision_no, source_draft_version, base_revision_no, "
        "confirmed_at, confirmed_by) VALUES (?, ?, ?, ?, ?, ?)",
        [flow_id, revision_no, draft_version, base_revision_no, now, by],
    )
    store._execute(
        f"INSERT INTO graph_revision_nodes (group_id, revision_no, {node_columns}) "
        f"SELECT group_id, ?, {node_columns} FROM graph_draft_nodes WHERE group_id = ?",
        [revision_no, flow_id],
    )
    store._execute(
        f"INSERT INTO graph_revision_edges (group_id, revision_no, {edge_columns}) "
        f"SELECT group_id, ?, {edge_columns} FROM graph_draft_edges WHERE group_id = ?",
        [revision_no, flow_id],
    )
    subflow_store.copy_draft_to_revision(flow_id, revision_no)
    return now


def insert_revision(flow_id: str, revision_no: int, nodes: list[dict], edges: list[dict], source_draft_version: int,
                    base_revision_no: Optional[int], by: Optional[str]) -> str:
    """A revision the server makes itself, from ``nodes`` / ``edges`` as ``revision`` reads them: the Flow's draft is
    neither read nor changed. Returns ``confirmed_at``."""
    store = get_store()
    now = utc_now_ms()
    store._execute(sa.insert(tables.graph_revisions).values(
        group_id=flow_id, revision_no=revision_no, source_draft_version=source_draft_version,
        base_revision_no=base_revision_no, confirmed_at=now, confirmed_by=by))
    for ordinal, n in enumerate(nodes):
        store._execute(sa.insert(tables.graph_revision_nodes).values(
            group_id=flow_id, revision_no=revision_no, ordinal=ordinal,
            **{name: n.get(name) for name in _NODE_COLUMNS if name != "ordinal"}))
    for ordinal, e in enumerate(edges):
        condition = e.get("condition")
        store._execute(sa.insert(tables.graph_revision_edges).values(
            group_id=flow_id, revision_no=revision_no, edge_id=e["edge_id"], ordinal=ordinal,
            source_node_key=e["source"], target_node_key=e["target"],
            condition_json=None if condition is None else json.dumps(condition, ensure_ascii=False, sort_keys=True)))
    subflow_store.write_revision(flow_id, revision_no, nodes)
    return now


def as_graph_parts(record: Optional[dict[str, Any]]) -> tuple[list[dict], list[dict]]:
    if not record:
        return [], []
    return list(record.get("nodes") or []), list(record.get("edges") or [])
