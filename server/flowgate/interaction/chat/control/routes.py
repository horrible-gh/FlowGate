"""CLI chat transport of the control tower (stage 1). Authentication runs before the body is parsed.

``GET`` / ``PATCH /api/v2/chat/flows/{flow_id}/nodes/{node_key}/roles`` — the AI roles of a work
card this chat placed (``card_roles``).

``GET /api/v2/chat/flows/{flow_id}/ai-options`` — the AIs (and AI groups with role profiles) a
chat may pick before it places cards (``placement_roles.options``), any mode."""
from __future__ import annotations

import json

from fastapi import APIRouter, Depends, Request
from starlette.concurrency import run_in_threadpool

from flowgate.flow.graph.http import envelope
from flowgate.flow.graph.engine.errors import GraphApiError
from flowgate.ai.invoke import response_slim as ai_response_slim

from flowgate.interaction.chat.control import authz, card_roles, placement_roles, service, recovery
from flowgate.account.identity.tokens import client_device
from flowgate.interaction.chat.runtime import card_followup
from flowgate.workspace.conversation.repository import conversation_turns

# every address here is the card surface; for a mobile-screen chat token it is absent (plain 404).
router = APIRouter(prefix="/api/v2/chat", tags=["ChatControl"], dependencies=[Depends(client_device.guard)])


def response(request, handler, status=200):
    try:
        return envelope.ok(handler(), status)
    except GraphApiError as exc:
        return envelope.fail(request, exc.status, exc.code, exc.params, exc.message or exc.code)
    except Exception:
        # No exception repr: auth/storage exceptions can carry credentials.
        return envelope.fail(request, 500, "internal_error")


def _bearer(request):
    raw = request.headers.get("Authorization", "") if request is not None else ""
    return raw[7:].strip() if raw.startswith("Bearer ") else None


def _body(raw: bytes):
    if not raw or not raw.strip():
        return None
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise GraphApiError(422, "invalid_request", {"errors": [{"field": "body", "reason": "invalid_json"}]})


def _locale(request):
    try:
        return envelope.locale_of(request)
    except Exception:
        return None


def _place_locale(request, caller):
    """The language placed cards and their documents are named in: the request's ``X-Locale``, else the one of the
    newest message a person wrote in this chat (an AI worker sends no ``X-Locale``)."""
    if request.headers.get("x-locale") or not caller.chat_doc_id:
        return _locale(request)
    return conversation_turns.latest_user_locale(caller.chat_doc_id)


@router.post("/flows/{flow_id}/cards")
async def post_cards(flow_id: str, request: Request):
    raw = await request.body()

    def handle():
        caller = authz.caller_from_bearer(_bearer(request), flow_id, write=True)
        return service.place(caller.group, caller.scope.user_id, _body(raw), _place_locale(request, caller),
                             owner=authz.owner(caller.scope, caller.chat_doc_id))

    return await run_in_threadpool(response, request, handle, 201)


@router.post("/flows/{flow_id}/runs")
async def post_run(flow_id: str, request: Request):
    raw = await request.body()

    def handle():
        caller = authz.caller_from_bearer(_bearer(request), flow_id, write=True)
        result = service.start(caller.group, caller.scope.user_id, _body(raw), caller.token)
        return card_followup.after_start(caller, result)   # called again when the run stops (followup)

    return await run_in_threadpool(response, request, handle, 201)


@router.get("/flows/{flow_id}/ai-options")
async def get_ai_options(flow_id: str, request: Request):
    def handle():
        caller = authz.caller_from_bearer(_bearer(request), flow_id, write=False)
        # A chat reads this list without its empty fields (same names, same meaning).
        return ai_response_slim.slim_ai_options(
            placement_roles.options(caller.scope.user_id, caller.group["group_id"]))

    return await run_in_threadpool(response, request, handle)


# the AI roles of a card this chat placed (``card_roles``).

@router.get("/flows/{flow_id}/nodes/{node_key}/roles")
async def get_card_roles(flow_id: str, node_key: str, request: Request):
    def handle():
        caller = authz.caller_from_bearer(_bearer(request), flow_id, write=False)
        return ai_response_slim.slim_card_roles(card_roles.view(caller, node_key))

    return await run_in_threadpool(response, request, handle)


@router.patch("/flows/{flow_id}/nodes/{node_key}/roles")
async def patch_card_roles(flow_id: str, node_key: str, request: Request):
    raw = await request.body()

    def handle():
        caller = authz.caller_from_bearer(_bearer(request), flow_id, write=True)
        return card_roles.change(caller, node_key, _body(raw))

    return await run_in_threadpool(response, request, handle)


@router.get("/flows/{flow_id}/recovery-basis")
async def get_recovery_basis(flow_id: str, request: Request):
    def handle():
        caller = authz.caller_from_bearer(_bearer(request), flow_id, write=False)
        return recovery.view(caller)
    return await run_in_threadpool(response, request, handle)


@router.get("/flows/{flow_id}/nodes/{node_key}/basis")
async def get_card_basis(flow_id: str, node_key: str, request: Request):
    def handle():
        caller = authz.caller_from_bearer(_bearer(request), flow_id, write=False)
        return recovery.view(caller, node_key)
    return await run_in_threadpool(response, request, handle)


@router.post("/flows/{flow_id}/nodes/{node_key}/retry")
async def post_card_retry(flow_id: str, node_key: str, request: Request):
    raw = await request.body()
    def handle():
        caller = authz.caller_from_bearer(_bearer(request), flow_id, write=True)
        result = recovery.change(caller, _body(raw), node_key)
        return card_followup.after_start(caller, result)
    return await run_in_threadpool(response, request, handle)


@router.post("/flows/{flow_id}/restart")
async def post_flow_restart(flow_id: str, request: Request):
    raw = await request.body()
    def handle():
        caller = authz.caller_from_bearer(_bearer(request), flow_id, write=True)
        result = recovery.change(caller, _body(raw))
        return card_followup.after_start(caller, result)
    return await run_in_threadpool(response, request, handle)


# cards into a subflow or out of it (``move_tools``): edit mode only, as the other card writes above.

@router.post("/flows/{flow_id}/nodes/move")
async def post_card_move(flow_id: str, request: Request):
    raw = await request.body()

    def handle():
        from flowgate.interaction.chat.control import move_tools
        caller = authz.caller_from_bearer(_bearer(request), flow_id, write=True)
        return move_tools.change(caller, _body(raw), _locale(request))
    return await run_in_threadpool(response, request, handle)


# the card discard (``discard_tools``): execute / edit / edit-once chats with the Flow's write permission; a
# reading-mode chat is refused (403 chat_read_mode_forbidden) and the card stays as it is.

@router.post("/flows/{flow_id}/nodes/{node_key}/discard")
async def post_card_discard(flow_id: str, node_key: str, request: Request):
    raw = await request.body()

    def handle():
        from flowgate.interaction.chat.control import discard_tools
        caller = authz.caller_from_bearer(_bearer(request), flow_id, write=False)
        return discard_tools.change(caller, node_key, True, _body(raw))
    return await run_in_threadpool(response, request, handle)


# the card delete (``delete_tools``): the card menu's own delete for a card that never started; same chat modes
# as the discard (a reading-mode chat: 403 chat_read_mode_forbidden). A started card is 409 chat_card_started; a card
# this answer did not place needs the user's words in the body, else 422 chat_delete_not_asked.

@router.delete("/flows/{flow_id}/nodes/{node_key}")
async def delete_card(flow_id: str, node_key: str, request: Request):
    raw = await request.body()

    def handle():
        from flowgate.interaction.chat.control import delete_tools
        caller = authz.caller_from_bearer(_bearer(request), flow_id, write=False)
        return delete_tools.change(caller, node_key, _locale(request), _body(raw))
    return await run_in_threadpool(response, request, handle)


@router.delete("/flows/{flow_id}/nodes/{node_key}/discard")
async def delete_card_discard(flow_id: str, node_key: str, request: Request):
    def handle():
        from flowgate.interaction.chat.control import discard_tools
        caller = authz.caller_from_bearer(_bearer(request), flow_id, write=False)
        return discard_tools.change(caller, node_key, False, None)
    return await run_in_threadpool(response, request, handle)


# the start card kind R↔B (``kind_tools``): the Inspector badge's conversion for execute / edit / edit-once
# chats; a reading-mode chat is refused (403 chat_read_mode_forbidden) and nothing changes.

@router.post("/flows/{flow_id}/root-kind")
async def post_root_kind(flow_id: str, request: Request):
    raw = await request.body()

    def handle():
        from flowgate.interaction.chat.control import kind_tools
        caller = authz.caller_from_bearer(_bearer(request), flow_id, write=False)
        return kind_tools.change(caller, _body(raw))
    return await run_in_threadpool(response, request, handle)
