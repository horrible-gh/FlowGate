"""Graph-only user decision API. Mounted by the existing card document router."""
from typing import Any
from fastapi import APIRouter, Body, Request
from flowgate.flow.graph.http import envelope
from flowgate.flow.graph.canvas import canvas as canvas_service
from flowgate.flow.card.documents import decisions

router = APIRouter()


@router.get("/flows/{flow_id}/nodes/{node_key}/documents/decisions")
def get_decisions(flow_id: str, node_key: str, request: Request):
    def handle():
        user_id = envelope.authenticate(request)
        group = canvas_service.load_flow(flow_id)
        envelope.authorize(user_id, group, "read")
        return decisions.read(group, node_key, user_id)
    return envelope.run(request, handle)


@router.post("/flows/{flow_id}/nodes/{node_key}/documents/{slot}/decision")
def decide(flow_id: str, node_key: str, slot: str, request: Request, body: Any = Body(default=None)):
    def handle():
        user_id = envelope.authenticate(request)
        errors = decisions.parse_body(body)
        if errors:
            raise envelope.invalid(request, errors)
        group = canvas_service.load_flow(flow_id)
        return decisions.write(group, node_key, slot, body, user_id)
    return envelope.run(request, handle)
