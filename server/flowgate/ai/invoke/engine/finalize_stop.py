"""Run finalization, the stop decision and its records (`finalize_stop.py`).

The stop code a finished run gets, the provider-failure readers, the human sentence for a stop
code, the chain-stop row and the group-lease denial record, the stop stamp, and the stop row
that `_finalize_run` applies to the run.

Moved out of finalize.py as is; finalize.py re-exports every name defined here.
"""

from __future__ import annotations

import json
from typing import Optional

from flowgate.workspace.document.repository import documents as db_docs
from flowgate.infra.db.connection import now_iso
from flowgate.ai.invoke.engine import oracle as oracle_module
from flowgate.ai.invoke.engine import review
from flowgate.ai.invoke.engine.runtime import (
    INBOX_NOTIFY_STOP_CODES,
    NO_OUTPUT_MAX_ATTEMPTS,
    QUESTION_ANSWER_UNVERIFIED_STOP_CODE,
    RESUMABLE_STOP_CODES,
    REVIEW_CAP_REACHED_STOP_CODE,
    REVIEW_EXHAUSTED_STOP_CODE,
    REVIEW_NO_VERDICT_STOP_CODE,
    REVIEW_REJECT_DENIED_STOP_CODE,
    REVIEW_REJECT_FAILED_STOP_CODE,
    REVIEW_STALLED_STOP_CODE,
    REVIEW_VERDICT_HOLD_STOP_CODE,
    REWORKER_UNAVAILABLE_STOP_CODE,
    TEST_GATE_BLOCKED_STOP_CODE,
    TEST_RUN_PENDING_STOP_CODE,
    _actual_work_executor_provider_id,
    _runs_lock,
    _svc,
    excerpt,
    logger,
    review_submission_rejection_label,
)


def _resolve_stop_code(run: dict, respawn_pending: bool) -> Optional[str]:
    """Why did the chain stop here? (evaluated in this exact order.)

    1-4 outrank whatever the inbox tagged: a human cancel or a blown deadline is the truth no
    matter what the self-chain thought it was doing when the request arrived. A single-mode or
    non-document run has no stop code at all — nothing about it can stop a chain.
    """
    cancel_event = run.get("cancel_event")
    if (cancel_event is not None and cancel_event.is_set()) or run.get("end_reason") == "cancelled":
        return "cancelled"
    if run.get("end_reason") == "timeout":
        return "timeout"
    if run.get("end_reason") == "user_paused":
        return "user_paused"
    if run.get("end_reason") == "all_providers_failed":
        return "providers_exhausted"
    # the group gate refused this run's OWN worker, so nothing the
    # worker submitted was ever registered. It outranks whatever the inbox tagged because
    # the inbox never saw the request — the middleware turned it away first. Deliberately
    # mode-independent: the regression's three dead reviews were mode="single", the exact shape that
    # used to fall all the way through this function to `return None` (no code, no reason).
    # Only claimed when the run produced nothing; a run that did land its documents and then
    # tripped the gate on a stray call keeps its ordinary ending and the register_errors row.
    if run.get("lease_denied_code") and int(run.get("docs_reached") or 0) == 0:
        return "group_lease_denied"
    if run.get("inbox_stop_code"):
        return run["inbox_stop_code"]
    if respawn_pending:
        return "hop_handoff"
    if run.get("retry_block_reason") == "question_pending":
        # follow-up proposal 1/3: this hop's own docs_target/docs_reached shape is
        # identical to no_output_exhausted's (target ≥1, reached 0) — the only thing that
        # tells them apart is WHY nothing landed. _has_pending_question already told
        # _retry_eligible this hop is waiting on a human answer, not silently dead; name it
        # separately so it never reaches _notify_chain_failure_if_needed as a failure.
        return "question_pending"
    if int(run.get("docs_reached") or 0) == 0 and run.get("outcome") == "none" and (
        (run.get("mode") == "continuous" and int(run.get("docs_target") or 0) >= 1)
        # the same fact told on the axis a scope-oracle rework run actually
        # has — it exited on its own and its judge was not satisfied (the `oracle_mismatch`
        # shape). Its docs_target is 0 by construction, so the document-count clause above can
        # never speak for it, and all 15 measured clean failures ended with stop_code NULL.
        # A rework that DID raise the revision has outcome "complete" and keeps its NULL.
        or (oracle_module._scope_oracle_retry_run(run) and run.get("end_reason") == "exited")
    ):
        # The shape of this incident: the hop ran, the hop finished, the hop made nothing —
        # and until now the system had no name for that, so it treated it as an ordinary end.
        return "no_output_exhausted"
    if provider_failure_of(run) is not None:
        # the provider/CLI itself said it failed (non-zero exit, a
        # `turn.failed`/`error` event) and the run did not complete. Every code above keeps
        # its precedence; only what used to end with no code at all is named here.
        return PROVIDER_FAILED_STOP_CODE
    return None


# ── provider/CLI failure, classified on the server ─────────────
# a resolve_conflict run ended `finished/exited/outcome=none` with stop_code and
# stop_reason NULL while its stdout tail carried `"Selected model is at capacity"`
# (`turn.failed`) and the CLI exited 1, so no screen could say why. The provider's own
# words are read HERE, once, into the canonical stop_code/stop_reason pair; the UI never
# parses provider output.
PROVIDER_FAILED_STOP_CODE = "provider_failed"


_PROVIDER_ERROR_EVENT_TYPES = frozenset(("turn.failed", "error"))


_PROVIDER_FAILURE_MESSAGE_MAX = 300


def _provider_error_message(text: Optional[str]) -> Optional[str]:
    """The last error an NDJSON provider stream reported (codex `--json`: a `turn.failed`
    event's `error.message`, or an `error` event's `message`). None when there is none."""
    message: Optional[str] = None
    for line in (text or "").splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict) or event.get("type") not in _PROVIDER_ERROR_EVENT_TYPES:
            continue
        error = event.get("error")
        candidate = error.get("message") if isinstance(error, dict) else error
        if not isinstance(candidate, str) or not candidate.strip():
            candidate = event.get("message")
        if isinstance(candidate, str) and candidate.strip():
            message = " ".join(candidate.split())
    return message


def provider_failure_of(run: dict) -> Optional[dict]:
    """``{"exit_code", "message"}`` when a run that did not complete ended on a provider
    failure the provider itself reported; None for completed, cancelled, timed-out or
    paused runs (their own codes already say why) and for a clean exit."""
    if run.get("outcome") == "complete" or run.get("end_reason") != "exited":
        return None
    exit_code = run.get("exit_code")
    message = (_provider_error_message(run.get("stdout_tail"))
               or _provider_error_message(run.get("stderr_tail")))
    failed_exit = isinstance(exit_code, int) and not isinstance(exit_code, bool) and exit_code != 0
    if message is None and not failed_exit:
        return None
    if message is not None and len(message) > _PROVIDER_FAILURE_MESSAGE_MAX:
        message = message[:_PROVIDER_FAILURE_MESSAGE_MAX - 3] + "..."
    return {"exit_code": exit_code, "message": message}


def is_resumable(stop_code: Optional[str]) -> bool:
    """one criterion: would re-running this hop have a chance?

    Stops a human has to clean up (head mismatch, approval, blocked advance) and stops a human
    meant (cancel) are deliberately excluded. Resuming those would undo a person's decision.
    """
    return stop_code in RESUMABLE_STOP_CODES


def _stop_reason_text(stop_code: Optional[str], run: dict) -> Optional[str]:
    """English, because the same sentence is read by the worker, stored on the
    record and shown on the card; one wording for all three."""
    if stop_code is None:
        return None
    if stop_code == "chain_completed":
        if run.get("continuation_target_seq") is None:
            # a review hop is single-mode and carries no target of its own.
            return "The chain reached its target step; the chain is complete."
        return (f"Target step {run.get('continuation_target_seq')} reached; "
                "the chain is complete.")
    if stop_code == "hop_handoff":
        return "This hop produced its document; the next hop starts in a new worker."
    if stop_code == "hop_handoff_failed" and run.get("handoff_failure_detail"):
        # what stopped the next hop (chain._handoff_failure_detail), instead of a
        # bare code with a null reason.
        return f"The next hop could not be started: {run['handoff_failure_detail']}"
    if stop_code == "no_output_exhausted":
        provider_name = run.get("continuation_selected_provider_name") or run.get("continuation_selected_provider_id") or "Selected provider"
        # `retry_block_reason` has no column in `ai_invoke_runs` and is not
        # in `finished_payload` either, so a run that never got to open its retry
        # ("token_unavailable", "providers_exhausted_for_retry", or a budget too far spent)
        # left no durable trace of WHY. `stop_reason` is persisted, so the reason rides here.
        # question_pending never reaches this branch — it is named above.
        blocked = run.get("retry_block_reason")
        blocked_text = f" No further attempt was opened: {blocked}." if blocked else ""
        return (f'"{provider_name}" produced no document in '
                f"{int(run.get('attempts_used') or 0)} attempts. "
                "The chain stopped without switching to another provider."
                f"{blocked_text}")
    if stop_code == "question_pending":
        if run.get("outcome") == "complete":
            # parked at the hand-off (chain._park_on_own_open_question) -- the
            # document is in; only the next step waits, and it waits on the responder.
            return ("This hop submitted its document but left a query of its own open. "
                    "The chain is held before the next step while the step's reviewer AI "
                    "(else the selected/default AI) answers it, and resumes on its own once "
                    "every query is answered.")
        return ("This hop registered a query and is waiting for a human answer. "
                "The chain stopped and can be resumed once it is answered.")
    if stop_code == TEST_RUN_PENDING_STOP_CODE:
        return ("This hop handed the approved TS to the test gate. The chain resumes on its "
                "own once the TSR is PASS and approved; FAIL/BLOCKED/NOT_RUN keep it stopped.")
    if stop_code == TEST_GATE_BLOCKED_STOP_CODE:
        return ("The test gate did not pass (FAIL/BLOCKED/NOT_RUN or the run failed), so "
                "the chain stopped. Resume after the failure-origin rework or a human check.")
    if stop_code == "providers_exhausted":
        return ("No AI provider could be started for this hop. "
                "The chain stopped and can be resumed.")
    if stop_code == "timeout":
        return (f"The hop exceeded its {run.get('timeout_sec')}s budget. "
                "The chain stopped and can be resumed.")
    if stop_code == "cancelled":
        return f"Cancelled by the user during attempt {run.get('attempt_no')}."
    if stop_code == "user_paused":
        return "Paused by the user at the step boundary."
    if stop_code == "head_slot_mismatch":
        return ("The submitted document did not fill the current workflow head slot; "
                "a human must triage.")
    if stop_code == "approve_denied":
        return ("The token issuer lacks document.approve; a human must approve before "
                "continuing.")
    if stop_code in ("approve_failed", "advance_blocked"):
        # ONE detail lookup for both codes, and it reads BOTH keys the
        # two producers write. The inbox self-chain reaches this table through
        # stop_reason_text(..., detail=...) and lands on `inbox_stop_detail`; the engine's
        # review gate stores the very same sentence on `review_reject_detail`
        # (_settle_gate_pass, below) because it has a live run to hang it on instead of an
        # envelope. Reading only the second key turned every gate-side failure into
        # "unknown error" while the real exception sat one key away — the diagnostic loss
        # The review reported. Order is review-gate-first: when both are set the gate's
        # is the one that describes THIS stop.
        detail = (run.get("review_reject_detail")
                  or run.get("inbox_stop_detail")
                  or "unknown error")
        if stop_code == "approve_failed":
            return f"Auto-approval failed: {detail}"
        return f"Could not advance to the next step: {detail}"
    if stop_code == "review_hold":
        return "Review mode: waiting for the human go."
    # one English sentence per code, read by the worker, stored on the
    # record and shown on the card alike.
    if stop_code == REVIEW_EXHAUSTED_STOP_CODE:
        # Legacy: only chains parked before that change carry this code.
        return ("Every review round this step was given has been used and the reviewer "
                "still reported issues. The document is left rejected with those findings; "
                "a human must take it from here.")
    if stop_code == REVIEW_CAP_REACHED_STOP_CODE:
        # Legacy: "until it passes" has no round ceiling any
        # more, so nothing emits this now; only chains parked earlier carry it. Resuming
        # it is a normal resume — see REVIEW_CAP_REACHED_STOP_CODE in RESUMABLE_STOP_CODES.
        return ("Review was set to run until it passes and was parked at the round "
                "ceiling that setting used to carry. That ceiling is gone: resuming this "
                "run lets review and rework repeat until a pass, same as any other -1 run.")
    if stop_code == REVIEW_VERDICT_HOLD_STOP_CODE:
        return ("The reviewer returned 'hold' — it could not judge this document. "
                "A human must decide; the chain does not resume on its own.")
    if stop_code == QUESTION_ANSWER_UNVERIFIED_STOP_CODE:
        # review.resolve_review_gate's answer check found nothing that can compare.
        return ("This step's document was submitted while a query of its own was open, and "
                "the answer has landed since. No automatic review can check the document "
                "against that answer (the step is not reviewed, or its answer-check round is "
                "spent), so it is neither approved nor moved past. A human must decide: "
                "approve it and resume, or reject it for rework.")
    if stop_code == REVIEW_STALLED_STOP_CODE:
        return ("The review loop stopped making progress: the rework hop raised no new "
                "revision, or the same findings came back twice. A human must triage.")
    if stop_code == REVIEW_NO_VERDICT_STOP_CODE:
        # same blocked_text pattern as no_output_exhausted
        # above — retry_block_reason has no column of its own, so this is the only durable
        # place a human can tell "both attempts ran and still left no verdict" apart from
        # "budget/provider/token exhaustion cut the second attempt before it ever opened".
        attempts_max = run.get("attempts_max")
        if attempts_max is None:
            attempts_max = NO_OUTPUT_MAX_ATTEMPTS
        blocked = run.get("retry_block_reason")
        blocked_text = f" No further attempt was opened: {blocked}." if blocked else ""
        rejected_submission = review_submission_rejection_label(run)
        rejected_text = (
            f" The reviewer did submit a verdict, but the server rejected it ({rejected_submission})."
            if rejected_submission else ""
        )
        return ("The review hop finished without recording a verdict "
                f"({int(run.get('attempts_used') or 0)} of {attempts_max} attempts used)."
                f"{rejected_text} The chain stopped and can be resumed.{blocked_text}")
    if stop_code == REVIEW_REJECT_DENIED_STOP_CODE:
        return ("The chain issuer lacks document.reject, so the reviewer's issues could not "
                "be turned into a rejection. The document is left unapproved.")
    if stop_code == REVIEW_REJECT_FAILED_STOP_CODE:
        return (f"The automatic rejection failed: "
                f"{run.get('review_reject_detail') or 'unknown error'}")
    if stop_code == REWORKER_UNAVAILABLE_STOP_CODE:
        return (
            "The reworker Provider chosen at Start "
            f"({run.get('continuation_reworker_provider_id') or 'unknown'}) was deleted, disabled or is no "
            "longer effective. No other Provider was substituted; restore or re-enable it, then resume the chain."
        )
    if stop_code == PROVIDER_FAILED_STOP_CODE:
        failure = provider_failure_of(run) or {}
        provider_name = ((run.get("provider") or {}).get("name") or run.get("provider_id")
                         or "The AI provider")
        exit_code = failure.get("exit_code")
        exit_text = f" (exit code {exit_code})" if exit_code is not None else ""
        if failure.get("message"):
            return (f'"{provider_name}" failed{exit_text}: {failure["message"]} '
                    "The run ended without completing its work.")
        return (f'"{provider_name}" exited{exit_text} before completing its work. '
                "The run ended without completing its work.")
    if stop_code == "group_lease_denied":
        # the sentence a human reads on the card instead of a bare code.
        denied_op = run.get("lease_denied_operation") or "a group change"
        denied_code = run.get("lease_denied_code") or "GROUP_AI_RUN_OWNER_MISMATCH"
        return (
            f"The group gate refused this run's own worker ({denied_code}) on {denied_op}, "
            "so nothing it submitted was registered. A human must clear this: the run is "
            "not resumable."
        )
    return None


def stop_reason_text(stop_code: Optional[str], *, target_seq: Optional[int] = None,
                     detail: Optional[str] = None) -> Optional[str]:
    """The shared stop reason for a caller that has no run dict — i.e. the inbox self-chain.

    The inbox decides a stop on the request thread, and often there is no engine run alive to
    ask (a copy-mention chain has none at all). Routing it back through the same table keeps
    ONE sentence per stop code: the worker reading the response, the stored record and the
    miniplayer card all say the same thing.
    """
    return _stop_reason_text(stop_code, {
        "continuation_target_seq": target_seq,
        "inbox_stop_detail": detail,
    })


def mark_chain_stop(group_id: Optional[str], stop_code: str,
                    detail: Optional[str] = None, *, extra: Optional[dict] = None) -> bool:
    """Let the inbox self-chain tag the live run with ITS stop reason.

    Returns False when there is no engine run to tag — a copy-mention (semi-manned) chain,
    where the inbox is the only party that can tell a human anything at all.
    """
    if not group_id or not stop_code:
        return False
    run = _svc()._active_run_for_group(group_id)
    if run is None:
        return False
    run["inbox_stop_code"] = stop_code
    run["inbox_stop_detail"] = detail
    if extra:
        # facts the run's own finalization needs later (the TS handed to the
        # test gate), carried on the live run like the stop code itself.
        run.update(extra)
    return True


# Bounded so a worker that retries a refused call in a loop cannot grow the record without
# limit; the first refusal is the informative one and it is never evicted.
LEASE_DENIAL_RECORD_LIMIT = 10


def mark_group_lease_denied(
    *,
    group_id: Optional[str],
    run_id: str,
    code: str,
    operation: str,
    status_code: int = 403,
    by_worker: bool = True,
) -> bool:
    """Tell the lease-owning run that the group gate turned its own worker away.

    Called from `mutation_policy._record_denied_mutation`, off the event loop. Returns False
    when the run is not in this process's registry (a chain resumed after a restart, or a
    lease left behind by a run that already finished) — the caller treats that as a no-op.

    Two things are written, because the incident report asked for both:
      * `register_errors` — the review measured an empty error list on all three dead reviews.
        The refusal belongs in the same list a failed inbox POST lands in.
      * `lease_denied_*` — read by `_resolve_stop_code` / `_stop_reason_text` so the run
        ends with the name `group_lease_denied` and a sentence, instead of exit code 0.
    """
    run = _svc().get_run_record(run_id) or (_svc()._active_run_for_group(group_id) if group_id else None)
    if run is None:
        return False
    with _runs_lock:
        if not by_worker:
            # GROUP_AI_RUN_LOCKED — somebody ELSE was held off while this run worked. Worth
            # having on the run (names both codes), but it is not this run's
            # error and must never end it.
            others = run.setdefault("lease_blocked_others", [])
            if len(others) < LEASE_DENIAL_RECORD_LIMIT:
                others.append({"status": int(status_code), "code": code, "operation": operation})
            return True
        run.setdefault("register_errors", [])
        if len(run["register_errors"]) < LEASE_DENIAL_RECORD_LIMIT:
            run["register_errors"].append({
                "status": int(status_code),
                "reason": f"{code}: {operation}",
                "turn": run.get("turn"),
            })
        # the same refusal, in order, for the settlement rule.
        from flowgate.ai.invoke.engine import submission_ledger
        submission_ledger.record(run, ok=False, status=status_code, via="group_lease",
                                 action=operation, token_id=run.get("token_id"))
        run["lease_denied_code"] = code
        run["lease_denied_operation"] = operation
        run["lease_denied_count"] = int(run.get("lease_denied_count") or 0) + 1
    return True


def stamp_chain_stop(
    envelope: dict,
    stop_code: str,
    *,
    project_id: str,
    group_id: Optional[str],
    actor_user_id: Optional[str],
    anchor_doc_id: Optional[str],
    token_id: Optional[str] = None,
    item_seq: Optional[int] = None,
    detail: Optional[str] = None,
) -> dict:
    """One continuation stop, told to everyone who needs it.

    Called by the self-chaining paths (the inbox `new` handler and the decide kickoff), which
    stop a chain while its worker is still holding the HTTP response open. Until now such a
    stop said WHY in that response body alone — and the only reader of that body is a worker
    about to exit, which is how the review's chains died with the explanation still in them.

    Three things happen here:

      1. the envelope gets a machine-readable code, the shared stop reason and the resumable flag,
      2. the live engine run is tagged so its record and its miniplayer card end up saying the
         same thing the worker was just told (a no-op on a copy-mention chain, which has no
         engine run at all), and
      3. the four stops a human has to clean up leave a notification behind.

    2 and 3 are best-effort: the submitted document is already saved, and nothing here may turn
    that into a failure. The engine and the inbox hold disjoint notify sets, so a stop is
    announced exactly once regardless of which side saw it.
    """
    reason = stop_reason_text(
        stop_code,
        target_seq=envelope.get("continuation_target_seq"),
        detail=detail,
    )
    envelope["continuation_stop_code"] = stop_code
    envelope["continuation_stop_reason"] = reason
    envelope["continuation_resumable"] = is_resumable(stop_code)

    try:
        _svc().mark_chain_stop(group_id, stop_code, detail)
    except Exception:
        logger.warning("chain stop tagging failed for %s (ignored)", group_id, exc_info=True)

    if stop_code not in INBOX_NOTIFY_STOP_CODES:
        return envelope
    try:
        from flowgate.flow.workflow.pipeline import event_logger

        # The notification lands on the document that was just submitted: for all four codes
        # that IS the thing needing triage — the stray document, the one waiting on approval,
        # or the last one that did land before the advance failed.
        anchor = (db_docs.get_by_id(anchor_doc_id) or {}) if anchor_doc_id else {}
        # Carry the run this stop belongs to, exactly as the engine's own signal does — the review
        # found continuous tokens with no bridge back to their execution, and a
        # notification that cannot name its run repeats the same dead end.
        stopped = _svc()._active_run_for_group(group_id) if group_id else None
        event_logger.log_continuous_work_failed(
            project_id=project_id,
            actor_user_id=actor_user_id,
            document_id=anchor.get("id"),
            doc_id=anchor_doc_id,
            group_id=anchor.get("group_id") or group_id,
            run_id=(stopped or {}).get("run_id"),
            error=reason,
            target_seq=envelope.get("continuation_target_seq"),
            extra={"stop_code": stop_code, "token_id": token_id, "item_seq": item_seq},
        )
    except Exception:
        # Same best-effort contract as continuous_work_ended.
        logger.warning("chain stop signal failed for %s (ignored)", group_id, exc_info=True)
    return envelope


# ── Stop row / record / human signal ───────


# Stops that are not a new chain: the paused row keeps the chain identity and lifetime
# counters so the automatic resume continues the SAME chain (question answered, the earlier implementation; test gate
# passed).
_CHAIN_KEEPING_STOPS = ("question_pending", TEST_RUN_PENDING_STOP_CODE)


def _apply_stop_row(run: dict, respawn_pending: bool) -> None:
    """Maintain the miniplayer's [resume] card.

    Before 0359 this deleted the row for EVERY end_reason other than "user_paused", which is
    exactly why the review's 24 dead chains could not be resumed: the system destroyed the only
    coordinate the resume path takes. A resumable stop now parks a *system* row instead, and
    resume_chain consumes it through the identical path a user pause uses.
    """
    if run.get("mode") != "continuous":
        return
    if respawn_pending:
        return                                       # the next hop is already queued
    if run.get("end_reason") == "user_paused":
        # The user's own row stays — but it is REFRESHED, not left as it
        # was: pause_run snapshots at request time, before the in-flight hop reaches its
        # boundary, so the document that completed while the pause was pending would
        # otherwise be missing from what resume/bootstrap reads back.
        try:
            from flowgate.ai.invoke.repository import ai_invoke_paused_chains as db_paused

            row = db_paused.get_by_group(run["group_id"])
            if row is not None:
                db_paused.upsert(
                    group_id=row["group_id"],
                    doc_ref=row["doc_ref"],
                    paused_by=row["paused_by"],
                    paused_at=row["paused_at"],
                    continuation_target_seq=row.get("continuation_target_seq"),
                    docs_target=run.get("docs_target"),
                    docs_reached=int(run.get("docs_reached") or 0),
                    chain_id=run.get("chain_id"),
                    chain_docs_target=run.get("chain_docs_target"),
                    chain_docs_reached=int(run.get("chain_docs_reached") or 0),
                    stop_kind=row.get("stop_kind") or "user",
                    stop_code=row.get("stop_code"),
                    stop_run_id=row.get("stop_run_id"),
                    stop_last_message_excerpt=row.get("stop_last_message_excerpt"),
                    # This upsert overwrites every column, and it ALWAYS runs right after
                    # a pause. Omitting the selections here would erase what pause_run
                    # just stored.
                    requested_ai_group_id=run.get("requested_ai_group_id"),
                    continuation_reworker_provider_id=run.get("continuation_reworker_provider_id"),
                    continuation_base_provider_id=run.get("continuation_base_provider_id"),
                    continuation_provider_pinned=run.get("continuation_provider_pinned"),
                    continuation_provider_overrides=run.get("continuation_provider_overrides"),
                    # pause_run already stores the
                    # actual work-hop executor into this same row (chain.pause_run reads
                    # _actual_work_executor_provider_id) — this refresh upsert runs right
                    # after every user pause and overwrites every column, so omitting it here
                    # immediately erases what pause_run just wrote and a resumed rework
                    # silently falls back to the header/default provider.
                    # rev3 (human rejection 2026-09-21): read the same helper pause_run uses —
                    # run["provider_id"] (the actual post-startup-fallback executor) ahead of
                    # continuation_selected_provider_id (the pre-attempt chain head), or this
                    # refresh reintroduces the exact fallback bug on the very same row.
                    continuation_work_executor_provider_id=_actual_work_executor_provider_id(run),
                    continuation_default_note=run.get("continuation_default_note"),
                    continuation_note_overrides=run.get("continuation_note_overrides"),
                    # the N/T authoring mode + its per-item_seq auto-approve
                    # selection are exactly as perishable as the provider/note selections above
                    # — this same "overwrites every column" upsert is what silently dropped the
                    # mode on every user-paused chain before this fix.
                    continuation_instruction_mode=run.get("continuation_instruction_mode"),
                    continuation_auto_approve_item_seqs=run.get("continuation_auto_approve_item_seqs"),
                    continuation_step_timeout_sec=run.get("continuation_step_timeout_sec"),
                    continuation_restart_max_attempts=run.get("continuation_restart_max_attempts"),
                    # this refresh runs immediately after pause_run and overwrites every
                    # column — omitting the two maps here would erase what pause_run just wrote.
                    continuation_review_count_overrides=run.get(
                        "continuation_review_count_overrides"),
                    continuation_reviewer_overrides=run.get("continuation_reviewer_overrides"),
                )
        except Exception:
            logger.warning(
                "ai-invoke paused-row finalization failed for %s", run["run_id"], exc_info=True
            )
        return
    try:
        from flowgate.ai.invoke.repository import ai_invoke_paused_chains as db_paused

        if not run.get("resumable"):
            # Cancelled / human-triage stops: no card, exactly as before — a ghost "paused"
            # card for a chain that is really over is worse than none.
            db_paused.delete_by_group(run["group_id"])
            return
        existing = db_paused.get_by_group(run["group_id"])
        if existing is not None and (existing.get("stop_kind") or "user") != "system":
            # A row a HUMAN put there outranks one the system would write.
            return
        db_paused.upsert(
            group_id=run["group_id"],
            doc_ref=run["doc_ref"],
            paused_by=run.get("issued_to"),
            paused_at=run.get("finished_at") or now_iso(),
            continuation_target_seq=run.get("continuation_target_seq"),
            docs_target=run.get("docs_target"),
            docs_reached=int(run.get("docs_reached") or 0),
            # a question stop is not a new chain. Keep the original chain identity
            # and lifetime counters on its durable row so answer-triggered resume can
            # reconstruct the exact continuation even after a process restart. Other
            # legacy system stops retain their existing re-derived-counter behaviour.
            chain_id=(
                run.get("chain_id") if run.get("stop_code") in _CHAIN_KEEPING_STOPS else None
            ),
            chain_docs_target=(
                run.get("chain_docs_target")
                if run.get("stop_code") in _CHAIN_KEEPING_STOPS
                else None
            ),
            chain_docs_reached=(
                int(run.get("chain_docs_reached") or 0)
                if run.get("stop_code") in _CHAIN_KEEPING_STOPS
                else 0
            ),
            stop_kind="system",
            stop_code=run.get("stop_code"),
            stop_run_id=run.get("run_id"),
            stop_last_message_excerpt=excerpt(run.get("last_message")),
            # 's provider/note preference columns are deliberately NOT written
            # here unless 0435's explicit provider pin is active. This branch only creates
            # a row where none existed (a user row outranks it and returns above), so an
            # unpinned system stop must resume through normal doc-type/default resolution.
            #
            # The explicit pin is the narrow exception: it is execution policy, and a manual
            # resume after no-output exhaustion must keep that provider instead of reviving
            # the stored/default provider.
            requested_ai_group_id=run.get("requested_ai_group_id"),
            continuation_reworker_provider_id=run.get("continuation_reworker_provider_id"),
            continuation_base_provider_id=(
                run.get("continuation_base_provider_id")
                if run.get("continuation_provider_pinned")
                else None
            ),
            continuation_provider_pinned=run.get("continuation_provider_pinned"),
            # deliberately widens this: unlike the provider/note *preference*
            # columns above, instruction_mode is not a "nice-to-have default" — it is the
            # policy the chain is actually running under. A system stop (e.g.
            # no_output_exhausted) that drops it would resume an ai_direct chain back to
            # auto_approved, silently auto-approving N/T the user chose to author themselves
            # — exactly the mode-loss bug this TR fixes. So mode + its per-item_seq selection
            # ARE written on every system row, even though the other four selections are not.
            # the per-hop budget pick is policy in the same sense
            # — dropping it here would resume a chain the user picked 240 minutes for back at
            # HOP_TIMEOUT_SEC (60), silently reopening the exact "hop budget too short" report
            # this feature exists to fix. Written alongside instruction_mode for that reason.
            continuation_instruction_mode=run.get("continuation_instruction_mode"),
            continuation_auto_approve_item_seqs=run.get("continuation_auto_approve_item_seqs"),
            continuation_step_timeout_sec=run.get("continuation_step_timeout_sec"),
            continuation_restart_max_attempts=run.get("continuation_restart_max_attempts"),
            #  W4 / policy, not preference — same treatment as
            # instruction_mode and the budget above, and for the same reason. A system stop
            # that dropped the selection would resume the chain with the gate switched off,
            # which is the one failure invariant R1 exists to prevent.
            continuation_review_count_overrides=run.get("continuation_review_count_overrides"),
            continuation_reviewer_overrides=run.get("continuation_reviewer_overrides"),
        )
    except Exception:
        logger.warning("ai-invoke stop-row update failed for %s", run["run_id"], exc_info=True)
