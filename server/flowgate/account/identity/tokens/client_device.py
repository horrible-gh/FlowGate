"""The screen a chat AI call was made from (``tokens.client_device``).

The browser says it on ``/ai-invoke/start`` (``client_device``: ``mobile`` for the phone / tablet screen, ``desktop``
for the PC screen); the value is fixed on the chat token at issue time and never changes afterwards. Not told (an
older browser, a server-started call, the copy path, any other scope) is ``None`` and behaves as the PC screen.

A chat called from the mobile screen works in the chat alone. What it does to the source gets no card
(``interaction.chat.runtime.source_card``). For that token the card surface does not exist: the
instructions never name it, help has no such area, the AI tool list carries no such tool, and the card API answers
exactly as an address that was never there (404). Nothing says why, so the AI has nothing to explain or refuse --
it reads and changes the source and documents directly, as in any other chat call.
"""
from __future__ import annotations

from typing import Any, Optional

from starlette.requests import Request

MOBILE = "mobile"
DESKTOP = "desktop"
VALUES = frozenset({MOBILE, DESKTOP})
FIELD = "client_device"

# Help areas / leaves that exist only for the card surface. ``documents/edit`` addresses a card's document by its
# card (node_key from cards/state); ``documents/edit_by_id`` (by doc_id) stays.
CARD_HELP_AREA = "cards"
# ``question/register`` is the card worker's question registration (a chat asks in the conversation itself).
CARD_HELP_LEAVES = frozenset({"documents/edit", "conversation/recovery", "question/register"})

# The chat tools that remain without the card surface: commands, attachment requests and documents by doc_id.
CARDLESS_TOOLS = frozenset({
    "run_command", "request_attachment_upload",
    "read_document_by_id", "revise_document_by_id", "create_new_document",
})


def hides_cards(token: Any) -> bool:
    """Whether this token is a chat token issued for a call from the mobile screen."""
    return (isinstance(token, dict) and token.get("action_scope") == "chat"
            and token.get(FIELD) == MOBILE)


def help_hidden(name: str, token: Any) -> bool:
    """Whether help item ``name`` belongs to the card surface this token does not have."""
    if not hides_cards(token):
        return False
    name = str(name or "")
    return name == CARD_HELP_AREA or name.startswith(CARD_HELP_AREA + "/") or name in CARD_HELP_LEAVES


def run_hides_cards(run: Optional[dict]) -> bool:
    """The same judgement for a chat run record (API transport): the run's own value, else its token's."""
    if not isinstance(run, dict) or run.get("action_scope") != "chat":
        return False
    if run.get(FIELD) is not None:
        return run.get(FIELD) == MOBILE
    token_id = run.get("current_token_id") or run.get("token_id")
    if not token_id:
        return False
    try:
        from flowgate.account.identity.repository import tokens as db_tokens
        return hides_cards(db_tokens.get_by_id(token_id))
    except Exception:
        return False


def not_found() -> None:
    """Answer exactly as an unknown address does. No code or reason of its own."""
    from starlette.exceptions import HTTPException
    raise HTTPException(status_code=404)


def guard(request: Request) -> None:
    """Route dependency of the card API a chat token can reach: for a mobile-screen chat token the address is
    absent. Any other caller (or an unreadable token) passes through to the route's own authorization."""
    raw = request.headers.get("Authorization", "")
    if not raw.startswith("Bearer "):
        return
    try:
        from flowgate.account.identity.tokens import service as token_service
        token = token_service.verify(raw[7:].strip())
    except Exception:
        return
    if hides_cards(token):
        not_found()
