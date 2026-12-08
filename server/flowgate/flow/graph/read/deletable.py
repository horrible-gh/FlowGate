"""F164-2: whether a card could be deleted by the chat AI (F164-1 R4), judged from stored state only.

Pure: no read, no write. The context read (``context.py``) calls it per card. This module is kept apart from the F164-5 (AI card
delete) code on purpose, so the two cards do not touch the same file; after both land the rule is merged into one
function. Keep the codes below in step with R4:

- deletable: a card that was never started: no node run, or a ``pending`` one, and no body in its instruction or
  report document.
- refused (``chat_card_started``): requirement card, working / in review / paused / done / rejected, a body in the
  instruction or report, a discarded card that was started.
"""
from __future__ import annotations

from typing import Iterable, Optional

REFUSAL_CODE = "chat_card_started"          # the HTTP code F164-5 answers (409) for every refusal below

REASON_REQUIREMENT = "requirement_card"
REASON_WORKING = "card_working"
REASON_IN_REVIEW = "card_in_review"
REASON_PAUSED = "card_paused"
REASON_DONE = "card_done"
REASON_REJECTED = "card_rejected"
REASON_HAS_BODY = "document_has_body"
REASON_DISCARDED_STARTED = "discarded_after_start"

ROOT_DOC_TYPES = frozenset({"R", "B"})
_BODY_SLOTS = frozenset({"instruction", "report", "scenario", "brief", "plan"})
_STATUS_REASON = {"open": REASON_WORKING, "review": REASON_IN_REVIEW, "done": REASON_DONE,
                  "rejected": REASON_REJECTED}


def judge(*, doc_type: Optional[str], root_bound: bool, node_run: Optional[dict], discarded: bool,
          lines: Iterable[dict]) -> dict:
    """``{"deletable": bool, "refusal_code": str | None, "reasons": [str]}``.

    ``node_run``: the card's run row (``status``, ``hold``) or None; ``lines``: the card's document lines
    (``slot``, ``has_body``)."""
    run = node_run or {}
    status = run.get("status")
    reasons: list[str] = []
    if root_bound or str(doc_type or "").strip().upper() in ROOT_DOC_TYPES:
        reasons.append(REASON_REQUIREMENT)
    if status in _STATUS_REASON:
        reasons.append(_STATUS_REASON[status])
    started = status is not None and status != "pending"
    if started and run.get("hold"):
        reasons.append(REASON_PAUSED)
    if any(line.get("has_body") for line in lines if line.get("slot") in _BODY_SLOTS):
        reasons.append(REASON_HAS_BODY)
    if discarded and started:
        reasons.append(REASON_DISCARDED_STARTED)
    return {"deletable": not reasons, "refusal_code": REFUSAL_CODE if reasons else None, "reasons": reasons}
