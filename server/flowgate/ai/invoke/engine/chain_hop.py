"""The per-hop auto-resume: the own-question park, _maybe_auto_resume_hop and the chain-completed / advance-blocked settle.

Moved out of chain.py as is; chain.py re-exports every name defined here.
"""

from __future__ import annotations

from typing import Optional
from fastapi import HTTPException

from flowgate.ai.invoke.engine import finalize
from flowgate.ai.invoke.engine.providers import terminal
from flowgate.ai.invoke.engine import review
from flowgate.ai.invoke.engine.runtime import (
    CHAIN_MEMBER_HOP_KINDS,
    HOP_HANDOFF_FAILED_STOP_CODE,
    HOP_HANDOFF_STOP_CODE,
    REWORKER_UNAVAILABLE_STOP_CODE,
    _svc,
    logger,
)
from flowgate.ai.invoke.engine.chain_handoff import (
    _carry,
    _carry_work_executor_provider_id,
    _resettle_stop_after_park,
    peek_auto_resume,
)


QUESTION_PENDING_STOP_CODE = "question_pending"


def _own_question_park_held(group_id: str, run_id: str) -> bool:
    """Is the group's paused row the system question park THIS run just wrote?"""
    try:
        from flowgate.ai.invoke.repository import ai_invoke_paused_chains as db_paused

        row = db_paused.get_by_group(group_id)
    except Exception:  # noqa: BLE001
        logger.warning("question park row lookup failed for %s", group_id, exc_info=True)
        return False
    return bool(
        row is not None
        and (row.get("stop_kind") or "user") == "system"
        and row.get("stop_code") == QUESTION_PENDING_STOP_CODE
        and row.get("stop_run_id") == run_id
    )


def _gate_hop_responder_scope(run: dict, pending: dict) -> dict:
    """Responder routing for a review/rework hop's own question (review).

    A gate-owned hop is single-mode, so it has no ``hop_item_seq`` and no header pin of its
    own. The step that asked is the slot it worked on -- the gate's pending slot, whose
    document is the hop's ``doc_ref`` -- and the header pick rides the queued bundle.
    So do the run's [검수] picks: admission stores None for both maps on a single-mode run
    (admission.start_run), so reading them off the run would hand the question to the
    stored reviewer or the header pick instead of the reviewer named for THIS run, and
    judge the step's review count without its override (review). The
    bundle is also what the park row keeps, so the next question and a restart read the
    same picks.
    """
    item_seq = None
    try:
        slot = review._pending_review_slot(pending.get("doc_ref"))
        if slot is not None and slot.get("doc_id") == run.get("doc_ref"):
            item_seq = slot.get("item_seq")
    except Exception:  # noqa: BLE001 -- the spine's current step is the old fallback
        logger.warning("gate-hop question slot lookup failed for %s", run.get("run_id"),
                       exc_info=True)
    return {
        "item_seq": item_seq,
        "base_provider_id": pending.get("base_provider_id"),
        "reviewer_overrides": pending.get("reviewer_overrides"),
        "review_count_overrides": pending.get("review_count_overrides"),
    }


def hop_left_own_question_open(group_id: Optional[str], run_id: Optional[str]) -> bool:
    """Does the hop submitting right now still have a question of its own open?

    Asked by the inbox self-chain before it auto-approves an UNREVIEWED step: a document
    submitted on an assumption its own open question states is not approved on submission.
    It is handed to the engine unapproved instead, which parks it here on question_pending
    (`_park_on_own_open_question`), and the answer's resume lets the gate settle it
    (review.resolve_review_gate's answer check). A probe that cannot read the questions
    answers True: the document is not approved on submission on records nobody could see.
    The engine's hand-off probes again (`_park_on_own_open_question`): an open question of
    its own parks it on question_pending, a probe that still cannot read parks it on
    review_history_unreadable, and only a readable "none" reaches the gate -- whose answer
    check in turn refuses to approve over an unanswered or unchecked question.
    """
    if not group_id or not run_id:
        return False
    try:
        return bool(finalize.open_questions_raised_by_run(group_id, run_id))
    except Exception:  # noqa: BLE001
        logger.warning("own-question probe failed for %s at submission; the engine decides",
                       run_id, exc_info=True)
        return True


def _park_on_own_open_question(run: dict, pending: dict) -> bool:
    """Hold a finished work hop's hand-off while a question it raised is open.

    the responder dispatch only ever saw a hop that stopped WITHOUT its
    document -- `_retry_eligible`'s probe requires `outcome != "complete"` and sits below
    the `peek_auto_resume` guard. A worker that followed the help text (register the Q,
    state the assumption, submit) therefore handed off with its question unanswered and
    the chain moved on. Such a hop is now parked on `question_pending` instead of reaching
    the gate; the caller has already persisted and consumed the queued intent:

      * the park row is the full hand-off bundle (`_park_handoff` → `_write_handoff_row`),
        so `resume_chain` re-derives the SAME gate cold -- the review of the slot just
        filled, or the next work hop -- and nothing queued is lost or launched twice;
      * the park releases the lease, so the responder (the asking step's reviewer, else the
        header pick, else the default chain) can be admitted; its answer resumes the chain
        through the one CAS path, `q_service.auto_resume_answered_chain`, exactly once;
      * a user pause row outranks the park: nothing is dispatched under it.

    A continuous WORK hop qualifies, and so does a gate-owned review/rework hop of the same
    chain (mode="single", hop_kind review/rework): its queued bundle IS the chain's hand-off,
    and without the park a last-round rework that left its question open was approved and
    moved past (review). `resume_chain` replays that hop's gate from the DB
    (`_question_park_gate_progress` / `_settle_question_park_gate`). Only an unanswered AI
    item THIS run raised (`asker_ai_run_id`) counts, never an older, foreign or human one.

    a probe that cannot read the questions does NOT hand off. Whether the hop left
    a question open -- and so whether its document rests on an unanswered assumption --
    cannot be told, and the gate past this point may approve the slot. The chain is parked
    on the gate's own unreadable-records stop (review_history_unreadable, a human's
    [이어서 진행] re-reads everything), and no responder is dispatched for questions nobody
    could list. Returns True when the chain was parked here.
    """
    gate_owned = run.get("hop_kind") in CHAIN_MEMBER_HOP_KINDS
    if run.get("mode") != "continuous" and not gate_owned:
        return False
    group_id = run.get("group_id")
    run_id = run.get("run_id")
    if not group_id or not run_id:
        return False
    try:
        open_items = finalize.open_questions_raised_by_run(group_id, run_id)
    except Exception as exc:  # noqa: BLE001
        logger.warning("own-question probe failed for %s at its hand-off; parked on %s",
                       run_id, review.REVIEW_HISTORY_UNREADABLE_STOP_CODE, exc_info=True)
        run["review_reject_detail"] = f"own-question probe failed: {exc}"
        _svc()._park_handoff(run, pending, review.REVIEW_HISTORY_UNREADABLE_STOP_CODE)
        return True
    if not open_items:
        return False
    logger.info(
        "ai-invoke %s: hop handed off with %d open question(s) of its own -- parking the "
        "chain on %s before the next hop", run_id, len(open_items), QUESTION_PENDING_STOP_CODE,
    )
    _svc()._park_handoff(run, pending, QUESTION_PENDING_STOP_CODE)
    if not _own_question_park_held(group_id, run_id):
        # A person's pause row outranks the system park (its card is the resume point), or
        # the row could not be written: no responder runs under either.
        return True
    finalize.dispatch_responder_for_open_questions(
        run, open_items, **(_gate_hop_responder_scope(run, pending) if gate_owned else {}))
    # An answer committed between the probe and the park found no question_pending row
    # to resume. Ask once more now that the row exists; the paused-row CAS keeps this
    # and the responder's own later resume from both starting the next hop.
    finalize._auto_resume_answered_question_chain(run)
    return True


def _maybe_auto_resume_hop(run: dict) -> None:

    """After a hop's worker finalizes, re-spawn the next hop if the inbox self-chain queued
    one (Q153 opt-1). Server-triggered automation of resume_chain: the next start_run
    re-resolves the hop's provider, delivering true per-step providers on an unmanned chain.
    Any real stop (cancel / timeout / provider exhaustion / crash) drops the queued hop rather
    than continuing past it."""
    group_id = run.get("group_id")
    if run.get("_terminal_abandoned") or run.get("post_process_recovered"):
        return
    queued = peek_auto_resume(group_id)
    if queued is None:
        return
    run["_terminal_pending"] = queued
    pending = queued
    # Carry the session override map AND the header default pin forward so the re-spawned hop
    # applies them too (neither is persisted on a token — both ride the run, hop to hop). The
    # base pin is what an override-less step resolves to (defect ③).
    # _carry, not a bare overwrite. A review/rework hop is mode="single", so its run
    # holds None for every continuous-only field — clobbering the queued bundle with those
    # would drop the provider pin, the notes, the budget AND the review selection the moment
    # the chain ran its first review hop.
    pending = {
        **pending,
        "provider_overrides": _carry(pending, "provider_overrides",
                                     run, "continuation_provider_overrides"),
        "base_provider_id": _carry(pending, "base_provider_id",
                                   run, "continuation_base_provider_id"),
        # the provider that ACTUALLY executed
        # this hop's work, kept separately from base_provider_id (the header/default). Once
        # the queued bundle has captured it, a later review/rework hop's own run cannot
        # overwrite it — this only falls back to the run's value when the bundle has none
        # yet, so a review hop's own run["provider_id"] (its OWN reviewer, once that hop
        # executes) never reaches here even though it is not None.
        # rev4 (human rejection 2026-09-21, rej_01M31D24MZB58B80): "captured" is decided by
        # KEY PRESENCE, not `is not None` — see _carry_work_executor_provider_id.
        "work_executor_provider_id": _carry_work_executor_provider_id(pending, run),
        "provider_pinned": _carry(pending, "provider_pinned",
                                  run, "continuation_provider_pinned"),
        # 0346 T0005: carry the [전달멘트] note bundle forward the same way — the first-hop-only
        # gap is the exact regression shape this fix is guarding against (the design mandatory implementation
        # constraint 4).
        "note_overrides": _carry(pending, "note_overrides",
                                 run, "continuation_note_overrides"),
        "default_note": _carry(pending, "default_note", run, "continuation_default_note"),
        # the per-hop budget pick carries forward the same way —
        # dropping it here would silently reset a re-spawned hop back to HOP_TIMEOUT_SEC.
        "step_timeout_sec": _carry(pending, "step_timeout_sec",
                                   run, "continuation_step_timeout_sec"),
        # flowgate.default.0443 T0002 (R0001): the "재시작 횟수" pick carries forward
        # the same way the budget pick above does — dropped here, a re-spawned hop
        # silently falls back to RESTART_MAX_ATTEMPTS_DEFAULT.
        "restart_max_attempts": _carry(pending, "restart_max_attempts",
                                       run, "continuation_restart_max_attempts"),
        # handoff point 5 / the earlier implementation point 10.
        "review_count_overrides": _carry(pending, "review_count_overrides",
                                         run, "continuation_review_count_overrides"),
        "reviewer_overrides": _carry(pending, "reviewer_overrides",
                                     run, "continuation_reviewer_overrides"),
        # the chain identity and its lifetime counters, so the next hop keeps
        # counting the CHAIN's progress instead of restarting at 0/1 in the miniplayer.
        "requested_ai_group_id": _carry(pending, "requested_ai_group_id", run, "requested_ai_group_id"),
        "reworker_provider_id": _carry(pending, "reworker_provider_id", run, "continuation_reworker_provider_id"),
        "chain_id": _carry(pending, "chain_id", run, "chain_id"),
        "chain_docs_target": _carry(pending, "chain_docs_target", run, "chain_docs_target"),
        "chain_docs_reached": _carry(pending, "chain_docs_reached", run, "chain_docs_reached"),
        # The stop code this hop ended on, so the gate can tell "waiting on a human answer"
        # apart from "the hop left nothing" without re-querying.
        "last_stop_code": run.get("stop_code"),
        # the ai_direct per-item_seq auto-approve selection rides forward
        # the same way instruction_mode does, hop to hop — dropping it here would silently
        # revert a re-spawned hop to "select nothing", handing the AI an N/T the user picked
        # for server auto-handling.
        "auto_approve_item_seqs": run.get("continuation_auto_approve_item_seqs"),
    }
    # Rewrite the durable row as a complete set as of now. At request_auto_resume time only
    # inbox's half was there (document, target, mode); the provider pin, handoff note and
    # hop budget ride the run, so only here is the set complete — invariant I3.
    cancel_event = run.get("cancel_event")
    cancelled = cancel_event is not None and cancel_event.is_set()
    parked_code = run.get("stop_code")
    if not parked_code or parked_code == HOP_HANDOFF_STOP_CODE:
        parked_code = "cancelled" if cancelled else HOP_HANDOFF_FAILED_STOP_CODE

    # Persist the complete intent before consuming volatile state. No lock is held during
    # DB I/O. The identity CAS below refuses to remove a replacement enqueued meanwhile.
    if run.get("end_reason") != "exited" or cancelled:
        _svc()._write_handoff_row(group_id, pending, run, stop_code=parked_code)
    else:
        _svc()._write_handoff_row(group_id, pending, run)
    if not _svc()._pop_auto_resume_if_same(group_id, queued):
        logger.info("ai-invoke auto-resume queue changed before consume for %s", group_id)
        return
    if run.get("end_reason") != "exited" or cancelled:
        _svc()._park_handoff(run, pending, parked_code)
        return
    if run.get("_terminal_abandoned") or run.get("post_process_recovered"):
        _svc()._park_handoff(run, pending, HOP_HANDOFF_FAILED_STOP_CODE)
        return
    # the intent is persisted and consumed; a hop that left a question of its own
    # open is held HERE, before the gate can launch its review or the next hop.
    if _park_on_own_open_question(run, pending):
        return
    try:
        # entry point 2: the gate decides what the next hop IS — review, rework,
        # approve-and-continue, or stop. With no review selection it resolves to "work" and
        # calls the same _spawn_auto_resume this line used to call directly.
        parent_context = terminal.handoff_parent.set(run)
        try:
            pending["materialize_instruction_before_gate"] = True
            started = review.run_review_gate(group_id, pending, run)
        finally:
            terminal.handoff_parent.reset(parent_context)
    except HTTPException as exc:
        detail = getattr(exc, "detail", exc)
        logger.warning("ai-invoke auto-resume rejected for %s: %s", group_id, detail)
        run["handoff_failure_detail"] = _handoff_failure_detail(exc)
        # HOLD 2.2: a refused reworker is its own resumable stop, not a generic handoff failure.
        unavailable = isinstance(detail, dict) and detail.get("code") == REWORKER_UNAVAILABLE_STOP_CODE
        _svc()._park_handoff(
            run, pending, REWORKER_UNAVAILABLE_STOP_CODE if unavailable else HOP_HANDOFF_FAILED_STOP_CODE)
        return
    except ValueError as exc:
        # advance_workflow refuses the next step with a ValueError
        # (head_in_progress, sequence_exhausted, instruction_auto_complete_failed, ...). That
        # is a blocked advance, not an unexplained hand-off failure: it parks on the code the
        # inbox self-chain uses for the same refusal, with the refusal as its stop_reason.
        logger.warning("ai-invoke auto-resume could not advance %s: %s", group_id, exc)
        run["review_reject_detail"] = _handoff_failure_detail(exc)
        _svc()._park_handoff(run, pending, ADVANCE_BLOCKED_STOP_CODE)
        return
    except Exception as exc:
        logger.exception("ai-invoke auto-resume failed for %s", group_id)
        run["handoff_failure_detail"] = _handoff_failure_detail(exc)
        _svc()._park_handoff(run, pending, HOP_HANDOFF_FAILED_STOP_CODE)
        return
    if not started:
        if run.get("_chain_completed"):
            # the gate approved the chain's last step and released the lease
            # (_settle_gate_pass). That is the chain's normal end, not a failed hand-off.
            _settle_chain_completed(run)
        return          # the gate parked the chain; its durable row IS the resume card
    run["_handoff_succeeded"] = True
    # The follow-up hop actually started. **Only now** is the intent cleared.
    terminal.attempt(run, "clear_handoff_row", lambda:
        _svc()._clear_handoff_row(group_id, run.get("run_id")))


# the code the inbox self-chain already parks a refused advance on, so the engine
# hand-off and the inbox name the same stop the same way (finalize._stop_reason_text reads
# its detail from `review_reject_detail`).
ADVANCE_BLOCKED_STOP_CODE = "advance_blocked"
CHAIN_COMPLETED_STOP_CODE = "chain_completed"
_HANDOFF_FAILURE_DETAIL_MAX = 500


def _handoff_failure_detail(exc: BaseException) -> str:
    """What stopped the next hop, as one bounded line for the run's stop_reason (0504 F3).

    An HTTPException carries its code/message in ``detail``; everything else is its own
    message. Either way the stop no longer reaches the record as a bare code with a null
    reason.
    """
    if isinstance(exc, HTTPException):
        detail = exc.detail
        if isinstance(detail, dict):
            code = detail.get("code")
            message = detail.get("message")
            text = ": ".join(str(part) for part in (code, message) if part) or str(detail)
        else:
            text = str(detail)
        text = f"HTTP {exc.status_code} {text}"
    elif isinstance(exc, ValueError):
        text = str(exc) or type(exc).__name__
    else:
        text = f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__
    text = " ".join(text.split())
    if len(text) > _HANDOFF_FAILURE_DETAIL_MAX:
        text = text[:_HANDOFF_FAILURE_DETAIL_MAX - 3] + "..."
    return text


def _settle_chain_completed(run: dict) -> None:
    """Record a hop whose gate completed the chain as `chain_completed` (0504 F4).

    `_settle_gate_pass` has already cleared the handoff row and released the lease, and
    sets `_chain_completed`, which keeps the worker's terminal `abandon_handoff` from
    re-parking the run as `hop_handoff_failed` (terminal.claim_abandon). Only the run's own
    record still says `hop_handoff`; this corrects it.
    """
    if run.get("status") != "finished":
        run["stop_code"] = CHAIN_COMPLETED_STOP_CODE
        run["resumable"] = finalize.is_resumable(CHAIN_COMPLETED_STOP_CODE)
        run["stop_reason"] = finalize._stop_reason_text(CHAIN_COMPLETED_STOP_CODE, run)
        return
    _resettle_stop_after_park(run, CHAIN_COMPLETED_STOP_CODE)
