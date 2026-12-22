"""How a chat AI run reaches the evidence delete request (``delivery.verify.runs.delete_requests``).

    API chat run   chat tool ``request_evidence_delete`` (``session.integration.provide_chat_tools``)
    CLI chat run   the same descriptor's ``cli_mention`` (POST /evidence-delete-requests)

Both call the service the POST route calls. Every chat mode may ask; nothing is deleted until a person approves.
"""
from __future__ import annotations

from typing import Any

from flowgate.delivery.verify.runs import delete_requests as svc

TOOL_NAME = "request_evidence_delete"

DESCRIPTION = (
    "Ask a person to approve deleting test evidence files of this chat's Flow; reading mode may ask too. "
    "Returns at once with pending requests: do NOT wait for the decision and do not resend the same files. "
    "Nothing is deleted until a person approves it in the chat. A direct evidence DELETE is refused (403)."
)

SCHEMA = {
    "type": "object",
    "properties": {
        "items": {
            "type": "array", "minItems": 1, "maxItems": svc.MAX_ITEMS,
            "items": {
                "type": "object",
                "properties": {"ts_doc_id": {"type": "string", "minLength": 1,
                                             "description": "a test card's scenario: its anchor_doc_id"},
                               "key": {"type": "string", "minLength": 1,
                                       "description": "the file's evidence_id, or its key in the Flow's attachments"}},
                "required": ["ts_doc_id", "key"],
                "additionalProperties": False,
            },
        },
        "note": {"type": "string", "maxLength": svc.NOTE_MAX_CHARS},
    },
    "required": ["items"],
    "additionalProperties": False,
}

PROMPT_HINT = (
    "To have test evidence files deleted, call `request_evidence_delete` (every chat mode, reading mode too); "
    "it returns at once and a person approves it in the chat later. Never wait for it; mention it in your reply."
)


def call(run: dict, tool_input: Any) -> tuple[int, dict]:
    """In-process tool entry for API providers."""
    from flowgate.interaction.chat.runtime import evidence_delete_routes as routes

    try:
        result = routes.create_request(routes.run_requester(run), tool_input)
    except svc.DeleteRequestError as exc:
        body = exc.body()
        body["op"] = TOOL_NAME
        return exc.status, body
    except Exception:  # noqa: BLE001 - a tool failure is a result the model sees, never a crashed run
        svc.logger.error("evidence delete request tool failed for run %s", run.get("run_id"), exc_info=True)
        return 500, {"ok": False, "op": TOOL_NAME,
                     "error": {"code": "evidence_delete_request_failed", "message": "the request could not be stored"}}
    return 201, result


def cli_mention(api_base: str, raw_token: str) -> str:
    from flowgate.ai.prompt.blocks.blocks.cards import evidence_delete_request_brief
    return evidence_delete_request_brief(api_base, raw_token)


def chat_descriptor() -> dict:
    """The chat tool (``session.integration.provide_chat_tools``)."""
    return {
        "name": TOOL_NAME,
        "description": DESCRIPTION,
        "schema": SCHEMA,
        "handler": call,
        "cli_mention": cli_mention,
        "prompt_hint": PROMPT_HINT,
    }
