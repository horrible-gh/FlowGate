"""Cards (graph nodes), created by saving the Flow's first graph draft."""
from __future__ import annotations


def add_cards(flow: dict, user: dict, labels: list[str], *, node_type: str = "custom",
              doc_type: str | None = None) -> list[dict]:
    """Place one card per label on a Flow that has no draft yet and return the stored nodes.

    The cards are not connected. ``node_type="document"`` needs a ``doc_type`` registered for the
    project.
    """
    from flowgate.flow.graph.engine import graph_service
    from flowgate.flow.graph.model import draft_request
    from flowgate.flow.graph.model.graph_model import CLIENT_KEY_PREFIX
    from flowgate.flow.graph.store import definition_store

    nodes = []
    for index, label in enumerate(labels, start=1):
        node = {"client_key": f"{CLIENT_KEY_PREFIX}{index}", "node_type": node_type, "label": label}
        if doc_type is not None:
            node["doc_type"] = doc_type
        nodes.append(node)
    request = draft_request.parse_draft({"draft_version": 0, "nodes": nodes, "edges": []})
    if request.errors:
        raise AssertionError(f"invalid draft request: {request.errors}")
    graph_service.save_draft(flow, user["user_id"], request, None)
    draft = definition_store.draft(flow["group_id"])
    return list(draft["nodes"]) if draft else []
