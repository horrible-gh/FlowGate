"""The cards of what an edit-mode chat did to the source (``flow.graph.run.source_card``).

``note_start`` keeps where the Flow branch stood before the chat's AI starts. At the run's end, after the chat commit
point, ``make_cards`` asks for the cards of every commit since then, the AI's own ones included. It runs before the run
gives up the Flow's AI lease, so the request is stored before a card could start; a run that ends without it is found
by its kept start. No next card of the Flow opens until the cards are there. Neither ever raises.

A chat called from the mobile screen gets no cards, for its own commits or for what it pulled. Its start is kept on the
live run only, never stored, so its end asks for no card and a run cut off leaves nothing to find. When the chat belongs
to a card's document, its end still tells its commits as work of that card. What is still owed to an earlier chat whose
end was never told is asked for at that start, up to where the branch stands then: the mobile chat's commits are no part
of it.
"""
from __future__ import annotations

import logging

from flowgate.account.identity.tokens import client_device
from flowgate.interaction.chat.runtime.commit import run_may_write

logger = logging.getLogger(__name__)


def _edits(run: dict) -> bool:
    return run.get("action_scope") == "chat" and bool(run.get("group_id")) and run_may_write(run)


def note_start(run: dict) -> None:
    from flowgate.ai.invoke.repository import chat_ai_leases
    from flowgate.flow.graph.run.source_card import entry, job

    try:
        if not _edits(run):
            return
        head = entry.branch_head(run["group_id"])
        if client_device.run_hides_cards(run):
            run["chat_start_head"] = head
            job.request_unasked(run["group_id"])
        else:
            chat_ai_leases.note_start_head(run.get("run_id"), run.get("doc_ref"), run["group_id"], head)
    except Exception:
        logger.warning("chat run %s: the branch position at its start was not kept", run.get("run_id"), exc_info=True)


def make_cards(run: dict) -> None:
    from flowgate.ai.invoke.repository import chat_ai_leases
    from flowgate.flow.graph.run.source_card import entry, job

    try:
        if _edits(run):
            if client_device.run_hides_cards(run):
                job.keep_on_card(run["group_id"], doc_id=run.get("doc_ref"), start_head=run.get("chat_start_head"))
            entry.chat_ended(run["group_id"], run["run_id"], doc_id=run.get("doc_ref"),
                             start_head=chat_ai_leases.start_head(run["run_id"]), user_id=run.get("issued_to"))
    except Exception:
        logger.warning("chat run %s: its source cards were not asked for", run.get("run_id"), exc_info=True)
