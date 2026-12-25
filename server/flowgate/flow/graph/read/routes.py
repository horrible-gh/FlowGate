"""AI read transport. Four GET routes (canvas, runs/current, context, nodes/{node_key}); v1 remains user-only."""
from fastapi import APIRouter, Depends, Request
from flowgate.flow.graph.http import envelope
from flowgate.flow.graph.engine.errors import GraphApiError
from flowgate.flow.graph.read import authz, service
from flowgate.account.identity.tokens import client_device

# for a mobile-screen chat token these addresses are absent (plain 404); card workers are untouched.
router = APIRouter(prefix="/api/v2/ai", tags=["AiGraphRead"], dependencies=[Depends(client_device.guard)])


def response(request, handler):
    try:
        return envelope.ok(handler())
    except GraphApiError as exc:
        return envelope.fail(request, exc.status, exc.code, exc.params, exc.code)
    except Exception:
        # No exception repr: auth/storage/provider exceptions can contain credentials.
        return envelope.fail(request, 500, "internal_error")


def _get(request, flow_id, resource, node_key=None):
    raw = request.headers.get("Authorization", "")
    token = authz.verify(raw[7:].strip() if raw.startswith("Bearer ") else None)
    allowed = {"canvas": {"view", "subflow"}, "context": {"subflow"}, "node": {"view"}}.get(resource, set())
    if set(request.query_params) - allowed or any(len(request.query_params.getlist(k)) > 1 for k in allowed):
        authz.refuse("invalid_request", 422)
    return service.read(token, flow_id, resource, request.query_params.get("view"), node_key=node_key,
                        subflow=request.query_params.get("subflow"))


@router.get("/flows/{flow_id}/canvas")
def canvas(flow_id: str, request: Request):
    return response(request, lambda: _get(request, flow_id, "canvas"))


@router.get("/flows/{flow_id}/runs/current")
def current(flow_id: str, request: Request):
    return response(request, lambda: _get(request, flow_id, "current"))


@router.get("/flows/{flow_id}/context")
def context(flow_id: str, request: Request):
    """Every card of the main canvas (``subflow``: of the inside of that subflow card) with its place, neighbours,
    run / discard state, delete answer and the start of its documents, and the area of the Flow. Read only; a read-mode chat token may call it, as the canvas."""
    return response(request, lambda: _get(request, flow_id, "context"))


@router.get("/flows/{flow_id}/nodes/{node_key}")
def node(flow_id: str, node_key: str, request: Request):
    """One card: its context entry and canvas node. A card worker reads only its own card, without neighbours."""
    return response(request, lambda: _get(request, flow_id, "node", node_key))
