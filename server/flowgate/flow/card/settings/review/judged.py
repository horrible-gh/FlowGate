"""A test card the server approves on its cases, without a review's pass: its review AI ended without a verdict although
every case is judged, or the card stopped on broken cases (``broken``) and every case passed since.

The review AI writes each case's result first and submits its verdict last. When it ends in between (it left the verdict
out, its process or its PC went away, the server restarted), nothing is left for a second review to judge, so the
server approves the card as the missing pass would have: the same judgement of the cases (``test_cycle
.every_case_judged``, none of them broken) and the same approval. The decision is recorded apart from a review pass and from the spent review
count (``exhaustion``), whose warning and next-card notice are not this approval's. The approval itself is told by the
scenario's approval snapshot (``KIND``), which the completion writes in its own transaction: a server that stops right
after it leaves nothing to add.
"""
from __future__ import annotations

from collections import Counter
from typing import Optional

from flowgate.delivery.verify.repository import scenario_store
from flowgate.flow.card.settings import test_cycle
from flowgate.flow.card.settings.review import exhaustion
from flowgate.flow.card.settings.runtime import run_reads, run_steps
from flowgate.flow.card.settings.stages import assignment as sa
from flowgate.workspace.document.repository import document_review_rounds as review_rounds

REASON = "every_case_judged"
DECIDED = "judged_approval_requested"
WITHDRAWN = "judged_approval_withdrawn"
KIND = "all_judged"                     # the approval snapshot's kind (``scenario_store.APPROVAL_KINDS``)

# the loop stops that carry no verdict: the hop's retries ran out (a lost connection included), a restart, the deadline
INTERRUPTED = ("retry_exhausted", "restart_orphaned", "total_timeout")
STOPPED_BY_USER = ("cancelled", "user_paused")


class Moved(RuntimeError):
    """The scenario changed after its cases were judged: the approval is not decided on it."""


def _review_interrupted(loop: dict) -> bool:
    """The hop the loop ended in was a review. A forced stop leaves the hop columns as the last checkpoint wrote them,
    so the hop that was working is the one that checkpoint reserved."""
    kind, succeeded = loop.get("last_hop_kind"), loop.get("last_hop_outcome") == "succeeded"
    if kind is None:
        return not loop.get("starts_with_rework")
    return succeeded if kind == "rework" else not succeeded


def _stopped_by_user(ai_run_id: str) -> bool:
    record = run_reads.ai_run_record(ai_run_id) or {}
    return record.get("stop_code") in STOPPED_BY_USER or record.get("end_reason") in STOPPED_BY_USER


def judged_round(a: dict, loop: dict, doc: dict) -> Optional[int]:
    """The review round of ``doc`` whose cases are all judged while the review of the assignment ``a`` ended without a
    verdict, or None (the card goes on as before): not a scenario in its result review, a verdict of the loop in this
    round (its ``issues`` / ``hold`` stand), a rejected scenario, a run a person stopped, or a case left to judge. Who
    wrote the scenario (an AI or a person) makes no difference: the review AI judged its cases alike."""
    run_id = loop.get("run_id")
    if a.get("stage") != sa.RESULT_REVIEW or not run_id or not _review_interrupted(loop):
        return None
    if doc.get("doc_review_status") == "rejected":
        return None
    current = review_rounds.round_revision(doc)          # read before the cases: a later change is another round
    if review_rounds.is_registered(run_id, doc["doc_id"], current) or _stopped_by_user(run_id):
        return None
    return current if test_cycle.every_case_judged(doc) else None


def decisions(run_id: str, key: str, attempt_id: Optional[str]) -> list[dict]:
    """The attempt's decisions that stand, oldest first: a withdrawn one is none."""
    rows = exhaustion.records(run_id, key, attempt_id, DECIDED)
    if not rows:
        return []
    # an assignment is decided again only after its last decision was withdrawn: each withdrawal takes its oldest one
    gone = Counter((r.get("stage"), r.get("seq")) for r in exhaustion.records(run_id, key, attempt_id, WITHDRAWN))
    standing = []
    for row in rows:
        at = (row.get("stage"), row.get("seq"))
        if gone[at]:
            gone[at] -= 1
        else:
            standing.append(row)
    return standing


def decision(run_id: str, key: str, attempt_id: Optional[str], stage: str, seq=None) -> Optional[dict]:
    rows = decisions(run_id, key, attempt_id)
    return next((r for r in reversed(rows) if r.get("stage") == stage and (seq is None or r.get("seq") == seq)), None)


def remember(a: dict, loop: dict, doc: dict, judged: int) -> None:
    """The decision, in the caller's Flow guard and pinned to the round ``judged``; ``Moved`` when the scenario is in
    another round by now (the caller's claim is rolled back with it)."""
    current = run_steps.document_row(doc["doc_id"]) or {}
    if review_rounds.round_revision(current) != judged:
        raise Moved(doc["doc_id"])
    run_steps.append_run_event(a["run_id"], DECIDED, REASON, {
        "node_key": a["node_key"], "attempt_id": a["attempt_id"], "stage": a["stage"], "seq": a["seq"],
        "loop_id": loop.get("run_id"), "doc_id": doc["doc_id"], "revision_no": int(current.get("revision_no") or 0),
        "round_revision_no": judged, "stop_reason": loop.get("stop_reason")})


def withdraw(a: dict, decided: dict) -> None:
    """The decision ``decided`` no longer holds, in the caller's Flow guard: nothing is approved on it any more."""
    run_steps.append_run_event(a["run_id"], WITHDRAWN, REASON, {
        k: decided.get(k) for k in ("node_key", "attempt_id", "stage", "seq", "loop_id", "doc_id", "revision_no",
                                    "stop_reason")})


def _approved_by_server(row: dict, attempt_id: Optional[str], doc_id: str) -> bool:
    """The attempt's live completion of the scenario ``doc_id`` is the server's own approval, by the snapshot written
    in the completion's transaction (a person who approved the card after the decision left another kind)."""
    from flowgate.flow.card.completion import repository as completions  # noqa: PLC0415

    if completions.live(row["run_id"], row["node_key"], attempt_id, doc_id) is None:
        return False
    scenario = test_cycle.scenario_of(run_steps.document_row(doc_id)) or {}
    snapshot_id = scenario.get("approved_snapshot_id")
    approval = scenario_store.get_approval(snapshot_id) if snapshot_id else None
    return bool(approval) and approval["approval_kind"] == KIND


def wire(row: dict, attempt_id: Optional[str]) -> dict:
    made = decision(row["run_id"], row["node_key"], attempt_id, sa.RESULT_REVIEW)
    if made is None or not _approved_by_server(row, attempt_id, made["doc_id"]):
        return {"judged_approval": None}
    return {"judged_approval": {k: made.get(k) for k in ("doc_id", "revision_no")}}
