"""The document review loop's gate: `resolve_document_review_loop_gate` and the loop
stage timeouts.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from flowgate.ai.invoke.engine import oracle

from flowgate.ai.invoke.engine.runtime import (
    HOP_TIMEOUT_SEC,
    REVIEW_HOP_KIND,
    REVIEW_ROUNDS_NO_LIMIT,
    REVIEW_STALLED_STOP_CODE,
    REVIEW_STALL_ROUNDS,
    REVIEW_VERDICT_HOLD_STOP_CODE,
    REWORK_HOP_KIND,
    logger,
)
from flowgate.ai.invoke.engine.review_loop_history import (
    _loop_finding_count,
)
from flowgate.ai.invoke.engine.review_loop_view import (
    AUTHOR_REVISION_STOP_DETAIL,
    AUTHOR_REVISION_STOP_REASON,
    _document_loop_review_view,
    _document_loop_counted_rounds,
)
from flowgate.ai.invoke.engine.review_providers import (
    resolve_round_limit,
)


AUTO_REJECT_FAILED_STOP_DETAIL = "automatic rejection failed"


ANSWER_REWORK_DONE_DETAIL = "answer rework done (the card has no review)"


def _answer_rework_only(run: dict) -> bool:
    """the loop run's Graph execution was requested as a no-review card's answer rework (the Graph's
    ``answer_rework_only``). False without a Graph execution or on a failed read (the loop then goes on as a review
    loop: never an approval without its rework)."""
    exec_id = run.get("graph_exec_id")
    if not exec_id:
        return False
    try:
        from flowgate.flow.graph.ports import graph_execution_hooks  # noqa: PLC0415

        return bool(graph_execution_hooks.call("answer_rework_only", exec_id))
    except Exception:  # noqa: BLE001
        logger.warning("answer rework flag read failed run=%s", run.get("run_id"), exc_info=True)
        return False


def _count_exhausted(common: dict, limit: int, rounds_counted: int, rounds_used: int) -> dict:
    """The loop stopped on its spent review count."""
    detail = f"review count {limit} exhausted"
    if rounds_counted != rounds_used:
        detail += f" ({rounds_used - rounds_counted} question-caused review(s) not counted)"
    return {**common, "current_stage": "stopped", "stop_reason": "review_count_exhausted", "stop_detail": detail}


def _test_cycle_count_spent(bundle: dict, current: list[dict]) -> bool:
    """A test card's loop (``test_card_cycle``) whose counted reviews reached a finite review count. Its last review's
    issues spend the count (``review_count_exhausted``, then ``after_review_exhausted``) even when they repeat the
    previous round's findings, so the stall stop below never takes that review over."""
    if not bundle.get("test_card_cycle"):
        return False
    limit = resolve_round_limit(int(bundle["review_count"]))
    counted = _document_loop_counted_rounds(current, bundle.get("count_excluded_review_ids"))
    return limit != REVIEW_ROUNDS_NO_LIMIT and counted >= limit


def resolve_document_review_loop_gate(bundle: dict) -> dict:
    """Return the next persisted stage, or a terminal stopped state."""
    now = bundle.get("now")
    reviews = list(bundle.get("reviews") or [])
    current, owned_latest = _document_loop_review_view(bundle, reviews)
    latest = owned_latest or {}
    history_latest = current[0] if current else {}
    common = {"round_no": max(1, int(bundle.get("round_no") or 1)), "stop_reason": None, "stop_detail": None}
    if latest.get("verdict") == "pass":
        return {**common, "current_stage": "stopped", "stop_reason": "review_passed"}
    # hold is a durable human stop, never an automatic rejection/rework, and it
    # must be read before every branch below that could otherwise walk a rework hop past
    # it. _checkpoint_document_review_loop_tx never rejects a hold
    # verdict, so `doc.revision_no` cannot have moved because of it either.
    if latest.get("verdict") == "hold":
        return {**common, "current_stage": "stopped", "stop_reason": REVIEW_VERDICT_HOLD_STOP_CODE, "stop_detail": "reviewer returned hold"}
    if (
        latest
        and len(current) >= REVIEW_STALL_ROUNDS
        and (current[0].get("verdict") or "").lower() == "issues"
        and (current[1].get("verdict") or "").lower() == "issues"
        and (_loop_finding_count(current[0]) or 0) > 0
        and (_loop_finding_count(current[1]) or 0) > 0
        and oracle.review_finding_digest(current[0]) == oracle.review_finding_digest(current[1])
        and not (latest.get("verdict") == "issues" and _test_cycle_count_spent(bundle, current))
    ):
        return {
            **common, "current_stage": "stopped",
            "stop_reason": REVIEW_STALLED_STOP_CODE,
            "stop_detail": "consecutive review rounds returned the same findings",
        }
    if bundle.get("document_missing"):
        return {**common, "current_stage": "stopped", "stop_reason": "retry_exhausted", "stop_detail": "target document no longer exists"}
    if bundle.get("transition_failed"):
        # The review hop itself succeeded; only turning its `issues` into a real rejection
        # failed (a document whose review status admits no `reject`, or an issuer without
        # document.reject). Retrying cannot fix that: the stage the retry reserves is the
        # REVIEW hop again, so the same revision is reviewed over and over while the
        # document is never rejected and no rework is ever taken. Stop here instead, the
        # same way the sibling gate parks on a failed rejection (run_review_gate), under the
        # existing `retry_exhausted` reason with the rejection failure as stop_detail (as
        # stop_for_checkpoint_failure does), so no new stop_reason / CHECK migration.
        detail = bundle.get("failure_detail") or "unknown error"
        return {
            **common, "current_stage": "stopped", "stop_reason": "retry_exhausted",
            "stop_detail": f"{AUTO_REJECT_FAILED_STOP_DETAIL}: {detail}"[:480],
            "attempts_used": int(bundle.get("attempts_used") or 0),
        }
    if bundle.get("remote_final_failure"):
        # The worker ends this run on the same signal; no worker remains to
        # execute a reserved retry. Close in the checkpoint transaction now.
        remote = bundle["remote_final_failure"]
        cause = (next((remote.get(key) for key in ("cause", "reason", "code") if remote.get(key)), None)
                 if isinstance(remote, dict) else None)
        detail = cause or bundle.get("failure_detail") or "remote final failure"
        return {
            **common, "current_stage": "stopped", "stop_reason": "retry_exhausted",
            "stop_detail": f"remote final failure: {detail}"[:480],
            "attempts_used": int(bundle.get("attempts_used") or 0),
        }
    if bundle.get("last_hop_outcome") == "failed" or bundle.get("history_lookup_failed"):
        used = int(bundle.get("attempts_used") or 0)
        maximum = int(bundle.get("failure_restart_max_attempts") or 0)
        if maximum == -1 or used <= maximum:
            return {**common, "current_stage": bundle.get("current_stage") or bundle.get("last_hop_kind") or REVIEW_HOP_KIND, "attempts_used": used}
        return {**common, "current_stage": "stopped", "stop_reason": "retry_exhausted", "stop_detail": bundle.get("failure_detail") or "stage retry budget exhausted", "attempts_used": used}
    if now is not None and bundle.get("deadline_at") is not None and now >= bundle["deadline_at"]:
        return {**common, "current_stage": "stopped", "stop_reason": "total_timeout", "stop_detail": "document review loop deadline reached"}
    rounds_used = len(current)
    # (A2): only the limit reads the counted rounds; ``rounds_used`` stays the progress
    # coordinate (round_no) below.
    rounds_counted = _document_loop_counted_rounds(current, bundle.get("count_excluded_review_ids"))
    limit = resolve_round_limit(int(bundle["review_count"]))
    doc = bundle.get("doc") or {}
    # A rework whose revision has moved past what the last-seen review (or, when nothing
    # has been reviewed under this run yet, the loop's own baseline) recorded is a
    # completed rework -- checked BEFORE the rounds_used==0 branch below so a rejected-start
    # loop's first hop (rework, with no review row posted yet) reaches review round 1
    # exactly once instead of being read as "nothing has happened" and repeating the same
    # rework forever.
    if bundle.get("answer_rework_only") and bundle.get("last_hop_kind") == REWORK_HOP_KIND \
            and bundle.get("last_hop_outcome") == "succeeded":
        # a card with no review whose writer's questions were answered — the
        # writer reworked with the answers (its revision moved or not); the card approves next, no review round runs
        return {**common, "current_stage": "stopped", "stop_reason": "review_passed",
                "stop_detail": ANSWER_REWORK_DONE_DETAIL}
    # A test card's loop (``test_card_cycle``: it reviews a scenario anchor) cycles work -> review: every succeeded
    # rework is reviewed, and the spent count is judged when a review returns issues (below). A work card's loop
    # stops after the rework that spent its count, without reviewing that rework.
    test_cycle = bool(bundle.get("test_card_cycle"))
    count_spent = limit != REVIEW_ROUNDS_NO_LIMIT and rounds_counted >= limit
    if (
        bundle.get("last_hop_kind") == REWORK_HOP_KIND
        and bundle.get("last_hop_outcome") == "succeeded"
        and (bundle.get("scenario_reworked")
             or int(doc.get("revision_no") or 0) > int(history_latest.get("revision_no") or bundle.get("baseline_revision_no") or 0))
    ):
        if count_spent and not test_cycle:
            return _count_exhausted(common, limit, rounds_counted, rounds_used)
        return {**common, "current_stage": REVIEW_HOP_KIND, "attempts_used": 0}
    if rounds_used == 0:
        if (bundle.get("starts_with_rework") and doc.get("doc_review_status") != "rejected"
                and bundle.get("last_hop_kind") == REWORK_HOP_KIND and bundle.get("last_hop_outcome") == "succeeded"):
            # the rework that took a question's answers (a start in rework on a document no review
            # rejected) ran and changed no revision: it is done — review it, never the same rework again
            return {**common, "current_stage": REVIEW_HOP_KIND, "attempts_used": 0}
        stage = REWORK_HOP_KIND if bundle.get("starts_with_rework") else REVIEW_HOP_KIND
        return {**common, "current_stage": stage, "attempts_used": 0}
    # Only 'issues' is a real rejection here: 'pass' returned at the top of this function
    # and 'hold' returned just below it.
    if latest.get("verdict") == "issues":
        if bundle.get("author_revision"):
            # WP-4: no rework AI — the rejection above (``_auto_reject``) stands and the loop ends; its author
            # revises and submits again, which starts a loop of its own.
            return {**common, "current_stage": "stopped", "stop_reason": AUTHOR_REVISION_STOP_REASON,
                    "stop_detail": AUTHOR_REVISION_STOP_DETAIL}
        if test_cycle and count_spent:
            return _count_exhausted(common, limit, rounds_counted, rounds_used)
        return {**common, "current_stage": REWORK_HOP_KIND, "round_no": rounds_used + 1, "attempts_used": 0}
    if int(doc.get("revision_no") or 0) > int(history_latest.get("revision_no") or bundle.get("baseline_revision_no") or 0):
        return {**common, "current_stage": REVIEW_HOP_KIND, "round_no": rounds_used + 1, "attempts_used": 0}
    return {**common, "current_stage": bundle.get("current_stage") or REVIEW_HOP_KIND, "attempts_used": int(bundle.get("attempts_used") or 0)}


def _loop_deadline(value):
    if isinstance(value, datetime):
        return value
    if isinstance(value, str):
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    return None


def loop_stage_timeout_sec(loop: dict, stage: str, now: datetime, *, question_wait_sec: int = 0) -> int:
    """This hop's real execution budget.

    `rework_timeout_sec` was stored on every document review loop row and offered on the
    UI's duration picker, but nothing downstream ever read it back: the run's actual
    `timeout_sec` / `deadline_at` were computed once, at admission, from the generic
    per-hop formula and then left untouched across every in-process stage switch the
    worker makes (`_worker` reissues the token and swaps the provider, never the clock).
    A 30-minute pick and a 2-hour pick produced the identical budget.

    The review stage keeps the engine's own HOP_TIMEOUT_SEC -- this T's contract is about
    `rework_timeout_sec` specifically, and the review side has no user-facing pick to wire
    up. Either stage's budget is clamped to whatever remains of the loop's own
    `total_timeout_sec` deadline so a generous per-hop pick can never outlive the loop
    that owns it; the floor of 1 keeps a hop the gate already allowed to start (it stops
    the loop itself once remaining reaches zero) from ever receiving a non-positive
    budget from a `now` a few milliseconds later than the gate's own read.

    ``question_wait_sec`` (A2, ``loop_question_wait_sec``): the time the loop
    spent parked for its questions moves the deadline by that much -- waiting is not execution time.
    """
    base = int(loop["rework_timeout_sec"]) if stage == REWORK_HOP_KIND else HOP_TIMEOUT_SEC
    deadline = _loop_deadline(loop.get("deadline_at"))
    if deadline is None:
        return base
    deadline += timedelta(seconds=max(0, int(question_wait_sec or 0)))
    remaining = int((deadline - now).total_seconds())
    return max(1, min(base, remaining))
