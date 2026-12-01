"""HTTP adapter of the command card. Mounted under the ``/flowgate`` context like the card settings; same envelope.

    GET  /api/v1/flows/{flow_id}/nodes/{node_key}/commands        the card's command list and its last run
    PUT  /api/v1/flows/{flow_id}/nodes/{node_key}/commands        {"commands": [...], "expected_version": n}
    GET  /api/v1/flows/{flow_id}/nodes/{node_key}/command-runs    the card's runs, newest first
    POST /api/v1/flows/{flow_id}/nodes/{node_key}/command-runs    run the commands now

Every route takes a person's access token only (``authenticate`` refuses a worker token), so an AI at work can neither
register a command nor start a run. Changing the list and starting a run need the Flow's write permission.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Request

from flowgate.card_commands import service
from flowgate.flow.card.settings.runtime import flow_access as legacy

router = APIRouter(prefix="/api/v1", tags=["CardCommands"])

_BODY_KEYS = {"commands", "expected_version"}


def _may_write(user_id: str, group: dict) -> bool:
    try:
        legacy.authorize(user_id, group, "write")
    except legacy.GraphApiError:
        return False
    return True


@router.get("/flows/{flow_id}/nodes/{node_key}/commands")
def get_card_commands(flow_id: str, node_key: str, request: Request):
    def handle() -> dict:
        user_id = legacy.authenticate(request)
        group = legacy.load_flow(flow_id)
        legacy.authorize(user_id, group, "read")
        return service.read(group, node_key, _may_write(user_id, group))

    return legacy.run(request, handle)


@router.put("/flows/{flow_id}/nodes/{node_key}/commands")
def put_card_commands(flow_id: str, node_key: str, request: Request, body: Any = Body(default=None)):
    def handle() -> dict:
        user_id = legacy.authenticate(request)
        if not isinstance(body, dict):
            raise legacy.invalid(request, [{"field": "body", "reason": "not_an_object"}])
        errors = [{"field": key, "reason": "unknown_field"} for key in sorted(set(body) - _BODY_KEYS)]
        items, item_errors = service.parse_commands(body.get("commands"))
        errors += item_errors
        expected = body.get("expected_version")
        if expected is not None and (isinstance(expected, bool) or not isinstance(expected, int) or expected < 0):
            errors.append({"field": "expected_version", "reason": "not_a_version"})
        if errors:
            raise legacy.invalid(request, errors)
        group = legacy.load_flow(flow_id)
        legacy.authorize(user_id, group, "write")
        legacy.require_writable(flow_id)
        return service.write(group, node_key, items, expected, user_id, legacy.client_id_of(request))

    return legacy.run(request, handle)


@router.get("/flows/{flow_id}/nodes/{node_key}/command-runs")
def get_card_command_runs(flow_id: str, node_key: str, request: Request):
    def handle() -> dict:
        user_id = legacy.authenticate(request)
        group = legacy.load_flow(flow_id)
        legacy.authorize(user_id, group, "read")
        return service.history(group, node_key)

    return legacy.run(request, handle)


@router.post("/flows/{flow_id}/nodes/{node_key}/command-runs")
def post_card_command_run(flow_id: str, node_key: str, request: Request):
    def handle() -> dict:
        user_id = legacy.authenticate(request)
        group = legacy.load_flow(flow_id)
        legacy.authorize(user_id, group, "write")
        legacy.require_writable(flow_id)
        return {"run": service.start(flow_id, node_key, group.get("project_id"), service.TRIGGER_MANUAL, user_id)}

    return legacy.run(request, handle, 202)
