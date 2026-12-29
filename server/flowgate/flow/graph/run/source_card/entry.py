"""What asks for cards of source changes no card made: an edit-mode chat run ended, or the upstream branch was pulled.

The request is stored before anything else is done: a chat run's by ``chat_ended``, a pull's together with the record of
the pull (``delivery.gate.jobs.store.insert_pull_card``). Then every unfinished job of the Flow is tried at once
(``job.process``). They never raise: the chat's answer and commits, and the pull, stay whatever becomes of the card.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Optional

from flowgate.delivery.report.reflection import record as reflection
from flowgate.flow.graph.run.source_card import job, split

_log = logging.getLogger(__name__)


def branch_head(group_id: str) -> Optional[str]:
    """Where the Flow branch stands in its worktree. None: no worktree, or it cannot be told."""
    try:
        _project, root = reflection.group_root(group_id)
        return split.head_of(root) if root is not None and Path(root).is_dir() else None
    except Exception:
        _log.warning("branch position of %s unreadable", group_id, exc_info=True)
        return None


def chat_ended(group_id: str, run_id: str, *, doc_id: Optional[str], start_head: Optional[str],
               user_id: Optional[str]) -> None:
    """The commits since ``start_head``, where the branch stood when the edit-mode chat run started, get their cards.
    A run whose request could not be stored is asked for again at the next chance (``pending.unasked``)."""
    try:
        if start_head:
            job.request_chat(group_id, run_id, doc_id=doc_id, start_head=start_head, end_head=branch_head(group_id),
                             requested_by=user_id)
    except Exception:
        _log.warning("source cards of chat run %s in %s not asked for", run_id, group_id, exc_info=True)
    job.process(group_id)


def base_pulled(group_id: str) -> None:
    """``shared.ai_run_ports.base_pulled``: the card of a recorded pull is made now, and the Flow's run goes on."""
    job.process(group_id, settle=True)
