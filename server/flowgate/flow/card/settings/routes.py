"""HTTP adapter of the card run settings. Mounted under the ``/flowgate``
context like the Graph routes; same envelope, user JWT only, RBAC read / write.

    GET   /api/v1/flows/{flow_id}/nodes/{node_key}/settings    the card's settings (value · default · choices)
    PATCH /api/v1/flows/{flow_id}/nodes/{node_key}/settings    {"field": <name>, "value": <value | null>}

A PATCH changes exactly one value and answers the card's settings as they are now (null = default; a time field:
the requester's own default written again with ``source`` default).
``{"field": "hold", "value": true | false | null}`` sets / releases the card's Hold (``settings.write``).

    POST   /api/v1/flows/{flow_id}/nodes/{node_key}/discard    {"reason": <text | null>}   discard the card
    DELETE /api/v1/flows/{flow_id}/nodes/{node_key}/discard                                cancel the discard
(``flowgate.flow.graph.run.discard``) — both answer ``{flow_id, node_key, changed, discarded, discard_reason}``.
``GET ...?refresh_merge_targets=true`` judges a check card's merge target candidates again instead
of reading their cache (a read option only: nothing is written).
``PATCH ...?keep_merge_targets=true`` omits the target view only for an unrelated
check setting and answers ``merge_targets_kept: true``. Without that opt-in the full response is unchanged.

    GET   /api/v1/me/card-run-defaults    the caller's own card run time / count defaults (``run_defaults``)
    PATCH /api/v1/me/card-run-defaults    only the given fields; null clears one; 422 not an integer / not a choice
    POST  /api/v1/me/card-run-defaults/apply    my defaults to the values copied from them (``run_defaults_apply``)
"""
from __future__ import annotations

import json
from typing import Any, Optional

from fastapi import APIRouter, Body, Depends, Request
from fastapi.responses import JSONResponse

from flowgate.account.identity.auth.middleware import get_current_user
from flowgate.flow.card.settings.runtime import flow_access
from flowgate.flow.card.settings import settings, context as settings_context, run_defaults

router = APIRouter(prefix="/api/v1", tags=["CardSettings"])

_BODY_KEYS = {"field", "value", "expected_settings_version", "expected_context"}
_TRUE = {"1", "true", "yes"}


def refresh_requested(request: Request) -> bool:
    """The GET's ``refresh_merge_targets`` read option (true / 1 / yes; anything else: off)."""
    return str(request.query_params.get("refresh_merge_targets") or "").strip().lower() in _TRUE


def keep_targets_requested(request: Request) -> bool:
    """PATCH response option, outside the strict body schema; unknown queries are ignored by older routes."""
    return str(request.query_params.get("keep_merge_targets") or "").strip().lower() in _TRUE


def parse_change(body: Any) -> tuple[str, Any, list[dict]]:
    """``(field, value, errors)`` of a PATCH body: exactly ``field`` (text) and ``value`` (any JSON)."""
    if not isinstance(body, dict):
        return "", None, [{"field": "body", "reason": "not_an_object"}]
    errors = [{"field": key, "reason": "unknown_field"} for key in sorted(set(body) - _BODY_KEYS)]
    name = body.get("field")
    if not isinstance(name, str) or not name.strip():
        errors.append({"field": "field", "reason": "required"})
    if "value" not in body:
        errors.append({"field": "value", "reason": "required"})
    return (name.strip() if isinstance(name, str) else ""), body.get("value"), errors


def parse_expected_version(body: Any) -> tuple[Optional[int], list[dict]]:
    """The optional ``expected_settings_version`` of a PATCH body - a whole number, never a
    boolean. ``(version | None, errors)``."""
    if not isinstance(body, dict) or "expected_settings_version" not in body:
        return None, []
    version = body["expected_settings_version"]
    if isinstance(version, bool) or not isinstance(version, int) or version < 0:
        return None, [{"field": "expected_settings_version", "reason": "not_a_version"}]
    return version, []


@router.get("/flows/{flow_id}/nodes/{node_key}/settings")
def get_card_settings(flow_id: str, node_key: str, request: Request):
    def handle() -> dict:
        user_id = flow_access.authenticate(request)
        expected_context = None
        if "context" in request.query_params:
            try:
                expected_context = json.loads(request.query_params["context"])
            except (ValueError, TypeError):
                raise flow_access.invalid(request, [{"field": "context", "reason": "invalid_context"}])
            if not settings_context.parse(expected_context):
                raise flow_access.invalid(request, [{"field": "context", "reason": "invalid_context"}])
        group = flow_access.load_flow(flow_id)
        flow_access.authorize(user_id, group, "read")
        answer = settings.read(group, node_key, refresh_merge_targets=refresh_requested(request), viewer=user_id, expected_context=expected_context)
        try:
            flow_access.authorize(user_id, group, "write")
        except flow_access.GraphApiError:
            answer["locked"] = True
            answer["settings_capability"] = {"editable": False, "reason": "forbidden"}
        return answer

    return flow_access.run(request, handle)


@router.patch("/flows/{flow_id}/nodes/{node_key}/settings")
def patch_card_settings(flow_id: str, node_key: str, request: Request, body: Any = Body(default=None)):
    def handle() -> dict:
        user_id = flow_access.authenticate(request)
        name, value, errors = parse_change(body)
        expected_version, version_errors = parse_expected_version(body)
        errors = errors + version_errors
        expected_context = body.get("expected_context") if isinstance(body, dict) else None
        if isinstance(body, dict) and "expected_context" in body and not settings_context.parse(expected_context):
            errors.append({"field": "expected_context", "reason": "invalid_context"})
        if errors:
            raise flow_access.invalid(request, errors)
        group = flow_access.load_flow(flow_id)
        flow_access.authorize(user_id, group, "write")
        return settings.write(group, node_key, name, value, user_id, flow_access.locale_of(request),
                              expected_version=expected_version, expected_context=expected_context,
                              keep_merge_targets=keep_targets_requested(request),
                              origin_client_id=flow_access.client_id_of(request))

    return flow_access.run(request, handle)


def parse_discard(body: Any) -> tuple[Any, list[dict]]:
    """``(reason, errors)`` of a discard body: nothing, or an object with an optional ``reason``."""
    if body is None:
        return None, []
    if not isinstance(body, dict):
        return None, [{"field": "body", "reason": "not_an_object"}]
    errors = [{"field": key, "reason": "unknown_field"} for key in sorted(set(body) - {"reason"})]
    return body.get("reason"), errors


@router.post("/flows/{flow_id}/nodes/{node_key}/discard")
def discard_card(flow_id: str, node_key: str, request: Request, body: Any = Body(default=None)):
    def handle() -> dict:
        user_id = flow_access.authenticate(request)
        reason, errors = parse_discard(body)
        if errors:
            raise flow_access.invalid(request, errors)
        group = flow_access.load_flow(flow_id)
        flow_access.authorize(user_id, group, "write")
        from flowgate.flow.graph.run import discard
        return discard.write(group, node_key, True, reason, user_id)

    return flow_access.run(request, handle)


@router.delete("/flows/{flow_id}/nodes/{node_key}/discard")
def cancel_card_discard(flow_id: str, node_key: str, request: Request):
    def handle() -> dict:
        user_id = flow_access.authenticate(request)
        group = flow_access.load_flow(flow_id)
        flow_access.authorize(user_id, group, "write")
        from flowgate.flow.graph.run import discard
        return discard.write(group, node_key, False, None, user_id)

    return flow_access.run(request, handle)


@router.get("/me/card-run-defaults")
def get_my_card_run_defaults(user=Depends(get_current_user)):
    return run_defaults.payload(user["user_id"])


@router.patch("/me/card-run-defaults")
def patch_my_card_run_defaults(body: Any = Body(default=None), user=Depends(get_current_user)):
    try:
        return run_defaults.patch(user["user_id"], body)
    except run_defaults.InvalidDefault as exc:
        return JSONResponse(status_code=422, content=exc.detail)


@router.post("/me/card-run-defaults/apply")
def apply_my_card_run_defaults(body: Any = Body(default=None), user=Depends(get_current_user)):
    from flowgate.flow.card.settings import run_defaults_apply  # noqa: PLC0415
    try:
        return run_defaults_apply.apply(user["user_id"], body)
    except run_defaults.InvalidDefault as exc:
        return JSONResponse(status_code=422, content=exc.detail)
