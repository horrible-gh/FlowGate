"""Canvas read + layout save routes. Thin: no judgement lives here."""
from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Body, Request

from flowgate.flow.graph.model.layout_request import parse_layout
from flowgate.flow.graph.canvas import canvas as canvas_service, layout as layout_service

from flowgate.flow.graph.http import envelope

router = APIRouter(prefix="/api/v1", tags=["GraphCanvas"])


@router.get("/flows/{flow_id}/canvas")
def get_flow_canvas(flow_id: str, request: Request, view: Optional[str] = None, collapse: Optional[str] = None,
                    subflow: Optional[str] = None):
    """The main canvas, or with ``subflow`` (a subflow card's node key) the cards inside it."""
    def handle() -> dict:
        user_id = envelope.authenticate(request)
        client_id = envelope.client_id_of(request)
        if view is not None and view not in canvas_service.VIEW_MODES:
            raise envelope.invalid(request, [{"field": "view", "reason": "not_one_of:revision,draft,latest"}])
        group = canvas_service.load_flow(flow_id)
        envelope.authorize(user_id, group, "read")
        from flowgate.account.identity.repository.users import get_by_id
        from flowgate.account.identity.rbac import capabilities

        canvas = canvas_service.read_canvas(group, user_id, view=view, collapse=collapse, client_id=client_id,
                                            subflow=subflow)
        user = get_by_id(user_id)
        if user and group.get("project_id"):
            canvas["capabilities"] = capabilities.project(user, group)
            for node in canvas["nodes"]:
                node.setdefault("capabilities", canvas["capabilities"])
        return canvas

    return envelope.run(request, handle)


@router.put("/flows/{flow_id}/canvas/layout")
def put_flow_canvas_layout(flow_id: str, request: Request, body: Any = Body(default=None)):
    def handle() -> dict:
        user_id = envelope.authenticate(request)
        client_id = envelope.client_id_of(request)
        req = parse_layout(body)
        if req.errors:
            raise envelope.invalid(request, req.errors, "empty_layout" if req.only_empty else "invalid_request")
        group = canvas_service.load_flow(flow_id)
        envelope.authorize(user_id, group, "write")
        return layout_service.save_layout(group, user_id, req, client_id)

    return envelope.run(request, handle)
