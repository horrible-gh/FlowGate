"""The cards of what an edit-mode chat did to the source (``flow.graph.run.source_card``).

``note_start`` keeps where the Flow branch stood before the chat's AI starts. At the run's end, after the chat commit
point, ``make_cards`` asks for the cards of every commit since then, the AI's own ones included. It runs before the run
gives up the Flow's AI lease, so the request is stored before a card could start; a run that ends without it is found
by its kept start. No next card of the Flow opens until the cards are there. Neither ever raises.
"""
from __future__ import annotations

import logging

from flowgate.interaction.chat.runtime.commit import run_may_write

logger = logging.getLogger(__name__)


def _edits(run: dict) -> bool:
    return run.get("action_scope") == "chat" and bool(run.get("group_id")) and run_may_write(run)


def note_start(run: dict) -> None:
    from flowgate.ai.invoke.repository import chat_ai_leases
    from flowgate.flow.graph.run.source_card import entry

    try:
        if _edits(run):
            chat_ai_leases.note_start_head(run.get("run_id"), run.get("doc_ref"), run["group_id"],
                                           entry.branch_head(run["group_id"]))
    except Exception:
        logger.warning("chat run %s: the branch position at its start was not kept", run.get("run_id"), exc_info=True)


def make_cards(run: dict) -> None:
    from flowgate.ai.invoke.repository import chat_ai_leases
    from flowgate.flow.graph.run.source_card import entry

    try:
        if _edits(run):
            entry.chat_ended(run["group_id"], run["run_id"], doc_id=run.get("doc_ref"),
                             start_head=chat_ai_leases.start_head(run["run_id"]), user_id=run.get("issued_to"))
    except Exception:
        logger.warning("chat run %s: its source cards were not asked for", run.get("run_id"), exc_info=True)
