"""Test cards of a Flow in the states its case window tells apart: ended, and deleted from the drawing."""
from __future__ import annotations


def end_card(flow: dict, node_key: str) -> None:
    """The card's only attempt has ended: the card is done. One card of a Flow (the attempt brings its run)."""
    from flowgate.infra.db.connection import get_store
    from testkit.seed import ai_roles

    attempt = ai_roles.stage_attempt(flow, node_key=node_key)
    get_store()._execute("UPDATE graph_node_attempts SET status = 'ended' WHERE attempt_id = ?",
                         [attempt["attempt_id"]])


def delete_card(flow: dict, user: dict, node_key: str) -> None:
    """Save the Flow's draft without the card."""
    from flowgate.flow.graph.engine import graph_service
    from flowgate.flow.graph.model import draft_request
    from testkit.seed import flow_graph

    body = flow_graph.canvas_request(flow)
    body["nodes"] = [node for node in body["nodes"] if node["node_key"] != node_key]
    request = draft_request.parse_draft(body)
    if request.errors:
        raise AssertionError(f"invalid draft request: {request.errors}")
    graph_service.save_draft(flow, user["user_id"], request, None)


def card_in_subflow(flow: dict, user: dict) -> dict:
    """A test card inside a subflow card of a Flow with no draft yet; its stored node."""
    from flowgate.flow.graph.engine import graph_service
    from flowgate.flow.graph.model import draft_request
    from flowgate.flow.graph.store import definition_store
    from testkit.seed import flow_graph

    keys = flow_graph.with_subflow(flow, user)
    body = flow_graph.canvas_request(flow, keys["s"])
    body["nodes"].append({"client_key": "tmp_test", "node_type": "document", "doc_type": "TS", "label": "Inside"})
    request = draft_request.parse_draft(body)
    if request.errors:
        raise AssertionError(f"invalid draft request: {request.errors}")
    key = graph_service.save_draft(flow, user["user_id"], request, None)["key_map"]["tmp_test"]
    return next(node for node in definition_store.draft(flow["group_id"])["nodes"] if node["node_key"] == key)
