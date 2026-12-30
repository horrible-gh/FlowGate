"""The start card of a Flow whose first cards were made for source changes, before it had a root document.

Such a Flow is confirmed already, so the start card a root normally gets (``engine.root_start``: a draft card, bound at
the first confirmation) would never be bound. It goes in front of the first card of source changes instead, as a revision
of its own, and is bound and done at once. Only while the confirmed Flow holds nothing but such cards: a structure a
person confirmed stays theirs.
"""
from __future__ import annotations

from typing import Optional

from flowgate.flow.graph.canvas.canvas_events import publish_canvas_changed
from flowgate.flow.card.identity import card_numbers
from flowgate.flow.graph.engine.engine_router import read_ownership
from flowgate.flow.graph.engine.graph_service import new_key
from flowgate.flow.graph.engine.run.apply import load_context
from flowgate.flow.graph.model.graph_model import EDGE_ID_PREFIX, NODE_KEY_PREFIX, SOURCE_CARD_PALETTE_IDS
from flowgate.flow.graph.model.root_binding import resolve_root
from flowgate.flow.graph.model.run_policies import policies_of
from flowgate.flow.graph.ports import card_document_ports, card_settings_ports
from flowgate.flow.graph.projection.flow_snapshot import alive_documents, read_snapshot, registered_doc_types
from flowgate.flow.graph.run import revision
from flowgate.flow.graph.run.source_card import placement, write
from flowgate.flow.graph.store import assignment_store, definition_store, layout_store, run_store


def waits(flow_id: str) -> bool:
    """The confirmed Flow holds nothing but cards of source changes and has no start card bound."""
    if read_ownership(flow_id).state != "graph" or assignment_store.root_binding(flow_id) is not None:
        return False
    record = definition_store.revision(flow_id, definition_store.latest_revision_no(flow_id))
    return record is not None and all(n.get("palette_item_id") in SOURCE_CARD_PALETTE_IDS for n in record["nodes"])


def missing_root(flow_id: str) -> Optional[dict]:
    """The Flow's one live root when it waits for this: ``{"doc_id", "doc_type"}``."""
    if not waits(flow_id):
        return None
    status, candidates = resolve_root(alive_documents(read_snapshot(flow_id)))
    if status != "one":
        return None
    doc_type = str(candidates[0].get("type_code") or "").upper()
    drawn = (definition_store.draft(flow_id) or {}).get("nodes") or []
    if any(n.get("node_type") == "document" and n.get("doc_type") == doc_type for n in drawn):
        return None
    return {"doc_id": candidates[0]["doc_id"], "doc_type": doc_type}


def new_card_key(flow_id: str) -> str:
    """A node key no card of the Flow has or had a place under."""
    record = definition_store.revision(flow_id, definition_store.latest_revision_no(flow_id))
    drawn = (definition_store.draft(flow_id) or {}).get("nodes") or []
    return new_key(NODE_KEY_PREFIX, {n["node_key"] for n in [*record["nodes"], *drawn]}
                   | set(layout_store.positions(flow_id)))


def put_in_front(group: dict, root: dict, palette_item_id: str, label: str, user_id: Optional[str],
                 locale: Optional[str], key: Optional[str] = None) -> str:
    """Inside the Flow guard, for ``root`` of ``missing_root``. The start card's node key: ``key`` when its document
    was made for it before (``new_card_key``), else a new one."""
    flow_id = group["group_id"]
    latest = definition_store.latest_revision_no(flow_id)
    record = definition_store.revision(flow_id, latest)
    head = placement.head_of(record, {e["source"]: [(e["edge_id"], e["target"])] for e in record["edges"]}, None)
    key = key or new_card_key(flow_id)
    edge_id = new_key(EDGE_ID_PREFIX, {e["edge_id"] for e in record["edges"]})
    node = {"node_key": key, "node_type": "document", "doc_type": root["doc_type"], "palette_item_id": palette_item_id,
            "label": label, "assignee_kind": None, "assignee_user_id": None, "assignee_provider_id": None}
    arrow = {"edge_id": edge_id, "source": key, "target": head, "condition": None}

    def in_front(nodes: list, edges: list, _known) -> placement.Spliced:
        there = any(n["node_key"] == head for n in nodes)       # a draft may have dropped a card taken back
        return placement.Spliced([node, *nodes], [arrow, *edges] if there else list(edges), {}, {})

    number = write.store_definition(group, record, latest, in_front, user_id)
    write.bind_root(flow_id, key, root["doc_id"], root["doc_type"], number, user_id)
    card_numbers.assign(flow_id, [key])
    card_document_ports.draft_saved(group, user_id, [node], [], registered_doc_types(group.get("project_id")), [],
                                    locale=locale)
    card_settings_ports.cards_created(group, user_id, [node])
    run = run_store.current_run(flow_id)
    if run is not None:
        jobs: list = []
        revision.adopt_revision(group, run, user_id, jobs, keep_step=True, placed=frozenset({key}))
        write.take_root(load_context(run, group.get("project_id"), user_id, jobs),
                        policies_of(run_store.policy_entries(run["run_id"])))
        revision.judge_idle_reason(group, run, user_id)
    publish_canvas_changed(project_id=group.get("project_id"), flow_id=flow_id, reason="revision", actor_user_id=user_id,
                           origin_client_id=None, revision_no=number)
    return key
