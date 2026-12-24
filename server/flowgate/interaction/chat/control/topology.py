"""Explicit fork/join placement, without exposing general graph editing.

links name card:0..card:4, $after, $end, or existing source node keys.
Only new cards and the selected end may receive new edges. Existing edges are
preserved except the anchor-to-confirm edge that ordinary insertion replaces.

Inside a subflow (``frame``) $end is its end card, or the card ``join`` names: several lines may run to the end card
without a join card, and every new card has to be on a way from the start card to the end card.
"""
from dataclasses import replace

from flowgate.flow.graph.model import policies, subflow
from flowgate.flow.graph.model.graph_model import SUBFLOW_START_NODE_TYPE
from flowgate.flow.graph.model.root_binding import doc_key
from flowgate.flow.graph.engine import graph_service
from flowgate.flow.graph.ports import graph_validation_ports
from flowgate.flow.graph.engine.errors import GraphApiError

from flowgate.interaction.chat.control import placement


def invalid(field, reason):
    raise GraphApiError(422, "invalid_request", {"errors": [{"field": field, "reason": reason}]})


def parse(body, count):
    if "links" not in body:
        if "join" in body:
            invalid("join", "requires_links")
        return None
    links = body["links"]
    if not isinstance(links, list) or not links or len(links) > 30:
        invalid("links", "requires_1_to_30_links")
    join = body.get("join")
    if "join" in body and (not isinstance(join, str) or not join):
        invalid("join", "not_a_node_key")
    seen = set()
    for i, link in enumerate(links):
        if not isinstance(link, dict) or set(link) != {"source", "target"}:
            invalid(f"links[{i}]", "only_source_and_target_required")
        for name in ("source", "target"):
            ref = link[name]
            if not isinstance(ref, str) or not ref:
                invalid(f"links[{i}].{name}", "not_a_reference")
            if ref.startswith("card:") and ref not in {f"card:{n}" for n in range(count)}:
                invalid(f"links[{i}].{name}", "unknown_card_reference")
        pair = (link["source"], link["target"])
        if pair in seen:
            invalid(f"links[{i}]", "duplicate_link")
        seen.add(pair)
    return links


def choose(record, protected, after, want_gate, join, root, discarded=(), frame=None):
    # An explicit end bypasses automatic confirm selection, but still resolves
    # the anchor with the existing ambiguity and root rules.
    end = frame.end if frame is not None else None
    chosen = placement.plan(record.get("nodes", []), record.get("edges", []), protected,
                            after, want_gate, root_type=root["doc_type"] if root else None,
                            root_keys=[doc_key(root["doc_id"])] if root else (), discarded=discarded, end=end)
    if join is None:
        if end is None or chosen.before == end:
            return chosen
        return replace(chosen, before=end, removed_edge=None)      # never the confirm card before the end card
    if join not in {n["node_key"] for n in record.get("nodes", [])}:
        raise GraphApiError(404, "chat_cards_join_unknown", {"join": join})
    if join in protected:
        raise GraphApiError(409, "chat_cards_join_protected", {"join": join})
    return replace(chosen, before=join, new_gate=False,
                   removed_edge=chosen.removed_edge if chosen.before == join else None)


def _as_requirement(node, frame):
    # The graph rules start at a requirement card; inside a subflow the start card stands for it.
    if frame is None or node["node_type"] != SUBFLOW_START_NODE_TYPE:
        return node
    return {**node, "node_type": "document", "doc_type": "R"}


def draft_body(record, version, chosen, cards, gate_label, root_card, links, canvas=None, frame=None):
    body = placement.draft_body(record, version, chosen, cards, gate_label, root_card, canvas)
    # Keep its nodes and retained edges; replace only the newly generated chain.
    body["edges"] = [e for e in body["edges"] if e["edge_id"] is not None]
    existing = {n["node_key"] for n in record.get("nodes", [])}
    new = {f"{placement.CLIENT_NODE}{i}" for i in range(len(cards))}
    refs = {f"card:{i}": f"{placement.CLIENT_NODE}{i}" for i in range(len(cards))}
    refs["$after"] = chosen.anchor
    end = chosen.before or (placement.CLIENT_GATE if chosen.new_gate else None)
    if end:
        refs["$end"] = end
    removed = next((e for e in record.get("edges", []) if e["edge_id"] == chosen.removed_edge), None)
    pairs = {(e["source"], e["target"]) for e in body["edges"]}
    for i, link in enumerate(links):
        source = refs.get(link["source"], link["source"])
        target = refs.get(link["target"], link["target"])
        if source not in existing | new | {chosen.anchor}:
            raise GraphApiError(404, "chat_cards_link_unknown", {"reference": link["source"]})
        if target not in new | ({end} if end else set()):
            raise GraphApiError(422, "chat_cards_link_target_invalid", {"reference": link["target"]})
        if (source, target) in pairs:
            invalid(f"links[{i}]", "duplicate_link")
        pairs.add((source, target))
        condition = removed.get("condition") if removed and source == chosen.anchor else None
        body["edges"].append({"edge_id": None, "client_key": f"{placement.CLIENT_EDGE}{i}",
                              "source": source, "target": target, "condition": condition})
    incoming = {e["target"] for e in body["edges"]}
    outgoing = {e["source"] for e in body["edges"]}
    if not new <= incoming or (end and (not new <= outgoing or end not in incoming)):
        raise GraphApiError(422, "chat_cards_links_incomplete", {})
    if chosen.anchor not in {refs.get(e["source"], e["source"]) for e in links}:
        raise GraphApiError(422, "chat_cards_links_incomplete", {"reason": "anchor_not_connected"})
    # Draft saves deliberately allow invalid graphs. Chat topology placement
    # must instead reject them before any draft or card document is written.
    graph_record = {
        "nodes": [{**_as_requirement(n, frame), "node_key": n["node_key"] or n["client_key"]} for n in body["nodes"]],
        "edges": [{**e, "edge_id": e["edge_id"] or e["client_key"]} for e in body["edges"]],
    }
    graph = graph_service.as_graph(graph_record)
    issues = graph_validation_ports.validate(graph, policies.current())
    if issues:
        raise GraphApiError(422, "chat_cards_graph_invalid", {"issues": issues})
    from flowgate.flow.graph.validation.run_scope import run_scope
    if frame is None:
        taken = run_scope(graph).targets
    else:
        members = tuple(n["node_key"] for n in graph_record["nodes"])
        taken = subflow.connected(replace(frame, members=members), graph_record["edges"])
    if not new <= taken:
        raise GraphApiError(422, "chat_cards_links_incomplete", {"reason": "new_card_outside_run"})
    return body
