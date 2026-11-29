"""Reuse boundary of the card memos.

Everything this package takes from the v0.1 code goes through here, called only — never changed: the
Graph API envelope (user JWT, error shape), the RBAC permission check the envelope uses, the Flow load /
disposal check and the Flow guard. Which card a node key is comes from the card settings (``card_settings``).
"""
from __future__ import annotations

from flowgate.flow.graph.http import envelope
from flowgate.flow.graph.canvas import canvas as canvas_service
from flowgate.flow.graph.engine import graph_service
from flowgate.flow.graph.engine.errors import GraphApiError
from flowgate.flow.graph.canvas.flow_guard import with_flow_guard
from flowgate.account.identity.rbac.permission import has_permission

__all__ = ["GraphApiError", "with_flow_guard", "authenticate", "authorize", "invalid", "run", "load_flow",
           "require_writable", "PERMISSIONS"]

# A memo follows the document permissions (CH O3: the existing document authoring rights).
PERMISSIONS = {"read": "project.document.read", "create": "project.document.create",
               "update": "project.document.update", "delete": "project.document.delete"}


def authenticate(request) -> str:
    return envelope.authenticate(request)


def authorize(user_id: str, group: dict, required: str) -> None:
    """``required``: read / create / update / delete — the document permission of that name."""
    if not has_permission(user_id, group.get("project_id") or "", PERMISSIONS[required]):
        raise GraphApiError(403, "flow_access_denied", {"flow_id": group["group_id"], "required": required})


def invalid(request, errors: list[dict]) -> GraphApiError:
    return envelope.invalid(request, errors)


def run(request, handler, status: int = 200):
    return envelope.run(request, handler, status)


def load_flow(flow_id: str) -> dict:
    return canvas_service.load_flow(flow_id)


def require_writable(flow_id: str) -> None:
    graph_service.require_writable(flow_id)
