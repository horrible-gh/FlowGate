"""A test card whose review ended with broken cases left (``test_cycle.broken_cases``).

One rule for every way its review ends (a normal end, the review count spent, the review AI ended silently), judged
before what the card is set to do when its review count is spent: a card that is not discarded comes after it — the card
goes on, approved unpassed (the decision and the warning of ``exhaustion``, with the broken cases it left); none does —
the card is not approved and waits for a person (``REASON``). A card that stopped so is approved by the server once
every case passed (``assigned_entries.approve_passed``) and starts again with its review when nothing is left to run
(``assigned_entries``). A reviewer's own ``hold``, an author's revision and a run a person ended are not such an end.
"""
from __future__ import annotations

from typing import NamedTuple, Optional

from flowgate.flow.card.intervention import reasons
from flowgate.flow.card.settings import test_cycle
from flowgate.flow.card.settings.review import exhaustion, judged
from flowgate.flow.card.settings.runtime import auto_approval
from flowgate.flow.card.settings.stages import assignment as sa
from flowgate.shared import ai_run_ports

STOP = reasons.CASES_LEFT_BROKEN                    # what the review ended on, in place of the loop's stop reason
REASON = auto_approval.REVIEW_NOT_PASSED + STOP     # its B-1
PASSED, HELD = "review_passed", "review_verdict_hold"
AUTHOR_REVISION = "awaiting_author_revision"
APPROVED = ("approved", "wf_done")


class Left(NamedTuple):
    cases: list[dict]                               # ``test_cycle.broken_cases``
    round_no: Optional[int]                         # the round of a review that registered no verdict, else None


def held_by_server(loop: dict, doc_id: str) -> bool:
    """The loop's last verdict on ``doc_id`` is the server's own hold (``test_cycle.review_end``), not a reviewer's."""
    from flowgate.ai.invoke.engine.oracle import review_findings  # noqa: PLC0415
    from flowgate.workspace.document.repository import document_reviews  # noqa: PLC0415
    rows = [row for row in document_reviews.list_by_doc(doc_id) or [] if row.get("review_run_id") == loop.get("run_id")]
    if not loop.get("run_id") or not rows:
        return False
    return any(isinstance(finding, dict) and finding.get("cause") == ai_run_ports.CASES_BROKEN
               for finding in review_findings(max(rows, key=lambda row: int(row.get("id") or 0))))


def left_at_end(a: dict, loop: dict, doc: Optional[dict]) -> Optional[Left]:
    """The broken cases the ended ``loop`` of the assignment ``a`` left on the scenario ``doc``, or None: the end is
    judged as before. Raises on a source or a case that cannot be read."""
    if a.get("stage") != sa.RESULT_REVIEW or not doc or str(doc.get("type_code") or "").upper() != "TS" \
            or doc.get("doc_review_status") in APPROVED:
        return None
    stop, silent = loop.get("stop_reason"), None
    if stop in judged.INTERRUPTED:
        silent = judged.judged_round(a, loop, doc)
        if silent is None:
            return None
    elif stop == exhaustion.EXHAUSTED:
        if loop.get("stop_detail") == AUTHOR_REVISION:
            return None
    elif stop == HELD:
        if not held_by_server(loop, doc["doc_id"]):
            return None
    elif stop != PASSED:
        return None
    cases = test_cycle.broken_cases(doc)
    return Left(cases, silent) if cases else None


def stopped(row: dict, reason: Optional[str]) -> bool:
    """The node run ``row`` waits in review because broken cases were left (``reason``: its latest recorded one)."""
    return row.get("status") == "review" and reason == REASON


def wire(row: dict, reason: Optional[str]) -> dict:
    """``left_broken``: how many broken cases a card stopped on them has now, else None."""
    if not stopped(row, reason) or not row.get("result_doc_id"):
        return {"left_broken": None}
    from flowgate.flow.card.settings.runtime import run_steps  # noqa: PLC0415
    return {"left_broken": len(test_cycle.broken_cases(run_steps.document_row(row["result_doc_id"]), measure=False))}
