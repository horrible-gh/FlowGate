"""The chat mode a screen shows: what the user's AI in that conversation may do now.

1. A call of the user is running in the conversation: the grant its token has now.
2. Otherwise what a call sent now gets (``token_service.next_chat_mode``), the judgement of the token issue itself:
   read_only while a card holds the Flow, edit_once while the cards an edit-once call of this conversation started are
   not done, else the saved mode.

A copied mention never does more than the screen shows, wherever its AI runs. A card that takes the Flow
(:func:`cards_changed`) and a call that starts in the conversation (the token issue) take the open mentions back to what
is shown then, for good: the saved mode is for the calls made later. Only without a card and without an answering call
is an open mention itself the call the screen speaks of (a copied edit-once that is still at work). Every change is told
by a signal without the mode (``chat_mode.announce``); the screen reads it again here.
"""
from __future__ import annotations

import logging
from typing import NamedTuple, Optional

from flowgate.account.identity.repository import tokens as db_tokens
from flowgate.account.identity.tokens import chat_mode
from flowgate.infra.db.connection import after_commit, isolated_read
from flowgate.interaction.chat.repository import user_chat_source_access

_log = logging.getLogger(__name__)


class Shown(NamedTuple):
    mode: str
    # A mode at least as wide that waits for the running call to end (None: nothing waits).
    next_mode: Optional[str] = None
    # Read is shown only because a card holds the Flow: the user's own mode is wider and comes back once it is done.
    held_by_card: bool = False


def shown(user_id: str, project_id: str, group_id: str, chat_doc_id: Optional[str] = None) -> Shown:
    """The mode to show in the conversation ``chat_doc_id`` (None: no conversation is open, no call is looked for)."""
    from flowgate.account.identity.tokens import service as token_service
    following = token_service.next_chat_mode(user_id, project_id, group_id, chat_doc_id)
    if not chat_doc_id:
        return _following(following, user_id, project_id, group_id, None)
    width = token_service.chat_mode_width
    grants = db_tokens.open_chat_grants(user_id, project_id, group_id, chat_doc_id)
    answering = _answering(grants, group_id, chat_doc_id)
    if answering is not None:
        return Shown(answering, following if following != answering and width(following) >= width(answering) else None)
    copied = max((chat_mode.mode_of(row) for row in grants if row["ai_run_id"] is None), key=width, default=following)
    if width(copied) > width(following) and not token_service.card_holds_flow(group_id):
        return Shown(copied)
    return _following(following, user_id, project_id, group_id, chat_doc_id)


def _following(mode: str, user_id: str, project_id: str, group_id: str, chat_doc_id: Optional[str]) -> Shown:
    """``mode`` is what a call sent now gets, with whether it is read only for a card."""
    from flowgate.account.identity.tokens import service as token_service
    return Shown(mode, held_by_card=mode == chat_mode.READ_ONLY and token_service.chat_card_read(
        user_id, project_id, group_id, "read", chat_doc_id=chat_doc_id))


def answering_mode(user_id: str, project_id: str, group_id: str, chat_doc_id: str) -> Optional[str]:
    """The grant the user's call that answers in the conversation has now (None: none answers)."""
    return _answering(db_tokens.open_chat_grants(user_id, project_id, group_id, chat_doc_id), group_id, chat_doc_id)


def _answering(grants: list[dict], group_id: str, chat_doc_id: str) -> Optional[str]:
    from flowgate.account.identity.tokens import service as token_service
    if not any(row["ai_run_id"] for row in grants):
        return None
    working = _working_runs(group_id, chat_doc_id)
    return max((chat_mode.mode_of(row) for row in grants if row["ai_run_id"] in working),
               key=token_service.chat_mode_width, default=None)


def _working_runs(group_id: str, chat_doc_id: str) -> set[str]:
    """The chat runs at work now, by the leases they hold: the conversation's own for a read chat, the Flow's for one
    that edits or runs commands. A run that is cancelled or over keeps its lease until its cleanup is done."""
    from flowgate.ai.invoke import service as ai_invoke_service
    from flowgate.ai.invoke.repository import chat_ai_leases, group_ai_leases

    working = set()
    for lease in (chat_ai_leases.get_active(chat_doc_id), group_ai_leases.get_active(group_id)):
        if lease and lease.get("action_scope") == "chat":
            run = ai_invoke_service.get_run_record(str(lease["run_id"])) or {}
            if not run.get("chat_call_over") and run.get("status") not in ("cancelling", "finished"):
                working.add(lease["run_id"])
    return working


def cards_changed(flow_id: Optional[str] = None, run_id: Optional[str] = None, stopped: bool = False) -> None:
    """``ai_run_ports.chat_cards_changed`` handler: a card run took or left the Flow (``flow_id``, or the Flow of
    ``run_id``). A card that took it takes the copied mentions back to reading in the same transaction, so none edits
    while the screens show read. Once that is committed, the users whose chat there may do more than reading are told.
    ``stopped``: a person stopped the cards, so an edit-once that goes on in the Flow is over. Never raises."""
    try:
        isolated_read(lambda: _hold_copies(flow_id, run_id), "chat_copies_held")
    except Exception:  # noqa: BLE001 -- never the failure of the card run
        _log.error("the copied chat mentions were not taken back to reading flow=%s run=%s", flow_id, run_id,
                   exc_info=True)

    def tell() -> None:
        try:
            from flowgate.flow.graph.store import run_store
            from flowgate.interaction.chat.runtime import card_followup
            flow = flow_id or (run_store.run_by_id(run_id) or {}).get("group_id")
            if not flow:
                return
            if stopped:
                card_followup.end_edit_once(flow)
            card_followup.tell_user(flow)
            user_chat_source_access.announce_to_wider(flow)
        except Exception:  # noqa: BLE001 -- best effort, never the failure of the card run
            _log.warning("the chat screens were not told of a card change flow=%s run=%s", flow_id, run_id, exc_info=True)

    if not after_commit(tell):
        tell()


def _hold_copies(flow_id: Optional[str], run_id: Optional[str]) -> None:
    from flowgate.account.identity.tokens import service as token_service
    from flowgate.flow.graph.store import run_store
    token_service.hold_copied_mentions(flow_id or (run_store.run_by_id(run_id) or {}).get("group_id"))
