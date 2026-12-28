"""the chat's card discard — "Please discard" in a chat calls the same discard as the card menu.

``discard_flow_card`` / ``cancel_flow_card_discard`` (API tools) and ``POST`` / ``DELETE
/api/v2/chat/flows/{flow_id}/nodes/{node_key}/discard`` (CLI) call ``flowgate.flow.graph.run.discard.write`` for any
card of this chat's Flow. A reading-mode chat may not (403 ``chat_read_mode_forbidden``, the card stays as it is):
it is never offered the tools and points the user to the card menu (Discard…) or another chat mode instead. Execute,
edit and edit-once chats may; the user behind the chat still needs the Flow's write permission (403
``flow_write_forbidden``)."""
from __future__ import annotations

from flowgate.interaction.chat.control import authz
from flowgate.interaction.chat.edge import card_guard
from flowgate.flow.graph.engine.errors import GraphApiError

DISCARD_TOOL = "discard_flow_card"
CANCEL_TOOL = "cancel_flow_card_discard"

GUIDE = (
    "Card discard: when the user asks to discard (폐기) a card, call discard_flow_card with its node_key (from the "
    "canvas read) and the user's reason if they gave one; never only say it is done. A reading-mode chat may not "
    "(403 chat_read_mode_forbidden): there, discard nothing and tell the user to use the card's right-click or ⋯ "
    "menu (폐기…) or to switch the chat out of reading mode. "
    "The card stays on the canvas greyed as discarded with its instruction and report kept; a running or "
    "review-waiting card's AI work is asked to end, and the cards below it and the Flow no longer wait for it. "
    "A card done in the run is refused (409 graph_discard_done_node: use the Time Machine instead); a stopping run "
    "is 409 graph_run_locked. cancel_flow_card_discard takes it back. Tell the user which card you discarded "
    "(its title) and that 폐기 취소 takes it back."
)

_FLOW = {"type": "string", "minLength": 1, "description": "This chat's Flow (its group id); defaults to it."}
_NODE = {"type": "string", "minLength": 1, "description": "The card's node_key."}
DISCARD_SCHEMA = {
    "type": "object",
    "properties": {"flow_id": _FLOW, "node_key": _NODE,
                   "reason": {"type": "string", "maxLength": 500, "description": "Why (optional, the user's words)."}},
    "required": ["node_key"],
    "additionalProperties": False,
}
CANCEL_SCHEMA = {
    "type": "object",
    "properties": {"flow_id": _FLOW, "node_key": _NODE},
    "required": ["node_key"],
    "additionalProperties": False,
}


READ_MODE_FORBIDDEN = "chat_read_mode_forbidden"
# The applied chat modes (``graph_read.authz._chat_mode``) that may discard: never reading (``read_only``).
ALLOWED_MODES = frozenset({"execute", "edit", "edit_once"})


def _writer(caller) -> None:
    """Not a reading-mode chat, and the user behind the chat may change the Flow."""
    scope = caller.scope
    mode = getattr(scope, "chat_mode", None)
    if mode not in ALLOWED_MODES:
        raise GraphApiError(403, READ_MODE_FORBIDDEN, {"flow_id": caller.group.get("group_id"),
                                                       "chat_mode": mode or "read_only"})
    try:
        allowed = bool(authz.has_permission(scope.user_id, scope.project_id, authz.WRITE_PERMISSION))
    except Exception:  # noqa: BLE001 — an unreadable permission is no permission
        allowed = False
    if not allowed:
        raise GraphApiError(403, "flow_write_forbidden", {"flow_id": caller.group.get("group_id")})


def change(caller, node_key: str, on: bool, body) -> dict:
    """Shared by both transports: ``body`` is the rest of the input (``reason`` only, for a discard)."""
    body = dict(body or {}) if isinstance(body, dict) or body is None else body
    if not isinstance(body, dict):
        raise GraphApiError(422, "invalid_request", {"errors": [{"field": "body", "reason": "not_an_object"}]})
    allowed = {"reason"} if on else set()
    unknown = sorted(set(body) - allowed)
    if unknown:
        raise GraphApiError(422, "invalid_request", {"errors": [
            {"field": name, "reason": "unknown_field"} for name in unknown]})
    _writer(caller)
    card_guard.require_discard(caller.token, caller.group["group_id"], node_key, on)
    from flowgate.flow.graph.run import discard
    return discard.write(caller.group, node_key, on, body.get("reason"), caller.scope.user_id)


def _call(run, tool_input, on: bool):
    from flowgate.interaction.chat.control import tools
    def handle():
        flow_id, body = tools._split(tool_input if tool_input is not None else {})
        key = tools._node_key(body)
        caller = authz.caller_from_run(run, flow_id or (run or {}).get("group_id"), write=False)
        return change(caller, key, on, body)
    return tools._result(handle)


def discard_call(run, tool_input):
    return _call(run, tool_input, True)


def cancel_call(run, tool_input):
    return _call(run, tool_input, False)


def cli_mention(api_base, raw_token):
    base = str(api_base or "").rstrip("/")
    base = base[:-len("/api/v1")] if base.endswith("/api/v1") else base
    return "\n".join([
        "## Card discard",
        GUIDE.replace("discard_flow_card", "the POST below").replace("cancel_flow_card_discard", "the DELETE"),
        f"POST {base}/api/v2/chat/flows/{{flow_id}}/nodes/{{node_key}}/discard",
        f"DELETE {base}/api/v2/chat/flows/{{flow_id}}/nodes/{{node_key}}/discard",
        f"Authorization: Bearer {raw_token}",
        'POST body (optional): {"reason": "<the user\'s reason>"}. Both answer {node_key, changed, discarded,',
        "discard_reason}. Neither consumes this token.",
        "",
    ])


def descriptors():
    return [
        {"name": DISCARD_TOOL, "description": "Discard one card of this chat's Flow. " + GUIDE,
         "schema": DISCARD_SCHEMA, "handler": discard_call, "cli_mention": cli_mention, "prompt_hint": GUIDE},
        {"name": CANCEL_TOOL, "description": "Take back the discard of one card of this chat's Flow (폐기 취소).",
         "schema": CANCEL_SCHEMA, "handler": cancel_call},
    ]
