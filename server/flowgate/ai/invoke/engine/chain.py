"""Continuous chain control (`chain.py`).

status / cancel / pause / resume, the process-wide active-run and paused-chain lists,
the per-hop re-spawn that gives every hop its own provider resolution, and the durable
handoff bookkeeping that survives a restart (the hop_handoff stop row -- FlowGate is a
time machine, so the next hop's intent may not live only in a process dict).

's caution is respected in the import direction: this module imports
`admission`, `diagnostics`, `finalize` and `review`, and none of those four imports it
back -- the handful of handoff primitives `review` needs in the other direction go
through the `ai_invoke_service` seam instead (as does `worker`'s post-hop auto-resume
trigger), which is also where the existing tests patch them.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Callable, Optional

from fastapi import HTTPException
from flowgate.workspace.document.repository import documents as db_docs
from flowgate.ai.invoke.repository import group_ai_leases as db_group_ai_leases
from flowgate.workspace.question.repository import questions as db_questions
from flowgate.infra.db.connection import now_iso
from flowgate.ai.invoke import chat_run_hooks
from flowgate.infra.process import process_runner
from flowgate.account.settings.ai import service as ai_settings_service

from flowgate.ai.invoke.engine import admission
from flowgate.ai.invoke.engine import diagnostics
from flowgate.ai.invoke.engine import finalize
from flowgate.ai.invoke.engine.providers import terminal
from flowgate.ai.invoke.engine import review
from flowgate.ai.invoke.engine.runtime import (
    CHAIN_MEMBER_HOP_KINDS,
    HOP_HANDOFF_FAILED_STOP_CODE,
    HOP_HANDOFF_GRACE_SEC,
    HOP_HANDOFF_INTERRUPTED_STOP_CODE,
    HOP_HANDOFF_STOP_CODE,
    PARK_NOTIFY_STOP_CODES,
    PROVIDER_UNAVAILABLE_CODE,
    PROVIDER_UNAVAILABLE_MESSAGE,
    QUESTION_ANSWER_UNVERIFIED_STOP_CODE,
    REVIEW_HOP_KIND,
    REVIEW_NO_VERDICT_STOP_CODE,
    REWORK_HOP_KIND,
    REWORKER_UNAVAILABLE_STOP_CODE,
    WORK_HOP_KIND,
    _actual_work_executor_provider_id,
    _auto_resume_lock,
    _http_error,
    _runs_lock,
    _svc,
    excerpt,
    logger,
)
from flowgate.ai.invoke.engine.runtime import group_resume_lock as _group_resume_lock

# Everything that used to be defined here still imports from this module: the split
# modules own the code, these re-exports keep the old names working for every caller.
from flowgate.ai.invoke.engine.chain_control import (
    cancel_run,
    has_active_run,
    is_active_run_to_end,
    mark_user_paused,
    pause_run,
    release_paused_chain,
    request_auto_resume,
)
from flowgate.ai.invoke.engine.chain_handoff import (
    _carry,
    _carry_work_executor_provider_id,
    _clear_handoff_row,
    _handoff_bundle,
    _handoff_row_in_flight,
    _park_handoff,
    _paused_row_stop_reason,
    _pop_auto_resume_if_same,
    _resettle_stop_after_park,
    _write_handoff_row,
    clear_auto_resume,
    peek_auto_resume,
    pop_auto_resume,
    startup_recover_handoffs,
)
from flowgate.ai.invoke.engine.chain_targets import (
    START_INTENT_KEY,
    _NO_SEQUENCE_SNAPSHOT,
    _group_workflow_finished,
    _next_incomplete_item_seq,
    _resolve_continuation_target,
    _sequence_completion_state,
    _start_intent_row,
    _withdraw_start_intent,
    db_wfseq,
    park_for_server_test_run,
    rebase_active_to_end,
    resolve_continuation_target,
    start_chain_at_instruction_review,
)
from flowgate.ai.invoke.engine.chain_hop import (
    ADVANCE_BLOCKED_STOP_CODE,
    CHAIN_COMPLETED_STOP_CODE,
    QUESTION_PENDING_STOP_CODE,
    _HANDOFF_FAILURE_DETAIL_MAX,
    _gate_hop_responder_scope,
    _handoff_failure_detail,
    _maybe_auto_resume_hop,
    _own_question_park_held,
    _park_on_own_open_question,
    _settle_chain_completed,
    hop_left_own_question_open,
)
from flowgate.ai.invoke.engine.chain_gate import (
    _park_question_resume_on_server_test,
    _paused_row_resume_state,
    _question_handoff_requester,
    _question_park_gate_after_settle,
    _question_park_gate_progress,
    _question_park_has_gate_work,
    _resumable_base_provider,
    _settle_question_park_gate,
    _system_pause_row_is_stale,
)
from flowgate.ai.invoke.engine.chain_active import (
    _broadcast,
    _finished_card_retention_minutes,
    _open_q_doc_ids,
    _open_q_doc_ids_by_groups,
    _review_loop_card_expired,
    active_all,
    dismiss_review_loop_card,
)


def _spawn_auto_resume(group_id: str, pending: dict) -> None:
    """Advance the workflow one step and launch a fresh worker for it — the same
    advance_workflow → start_run handoff resume_chain uses, minus the user-pause row. The
    just-completed step was auto-approved by the self-chain, so advance_workflow resolves the
    NEXT head here, and start_run re-resolves that head's provider."""
    from flowgate.flow.workflow.decision import service as workflow_decision_service

    doc_ref = pending["doc_ref"]
    to_end = bool(pending.get("to_end") or pending.get("target_seq") is None)
    target_seq = _resolve_continuation_target(doc_ref, pending.get("target_seq"), to_end=to_end)
    review_mode = bool(pending.get("review_mode"))
    instruction_mode = pending.get("instruction_mode")
    locale = pending.get("locale") or "ko"
    issued_to = pending["issued_to"]
    api_base_url = pending["api_base_url"]
    overrides = pending.get("provider_overrides")
    base_provider_id = pending.get("base_provider_id")
    provider_pinned = bool(pending.get("provider_pinned"))
    note_overrides = pending.get("note_overrides")
    default_note = pending.get("default_note")
    step_timeout_sec = pending.get("step_timeout_sec")
    restart_max_attempts = pending.get("restart_max_attempts")
    chain_id = pending.get("chain_id")
    chain_docs_target = pending.get("chain_docs_target")
    chain_docs_reached = pending.get("chain_docs_reached")
    auto_approve_item_seqs = pending.get("auto_approve_item_seqs")
    # handoff point 6: the next WORK hop re-reads the same two maps and resolves them
    # against ITS own worker item_seq.
    review_count_overrides = pending.get("review_count_overrides")
    reviewer_overrides = pending.get("reviewer_overrides")

    parts = group_id.split(".")
    project_id = parts[0]
    module = parts[1] if len(parts) > 2 and parts[1] != "none" else None

    def _issue_next(ai_run_id: Optional[str] = None) -> dict:
        adv = workflow_decision_service.advance_workflow(
            doc_id=doc_ref,
            issued_to=issued_to,
            api_base_url=api_base_url,
            locale=locale,
            continuous=True,
            continuation_target_seq=target_seq,
            continuation_review_mode=review_mode,
            continuation_instruction_mode=instruction_mode,
            # stamp the hop's run onto its token. Every continuous token ever
            # issued through this path had an empty ai_run_id, so a dead hop's
            # token led nowhere — the incident had to be reconstructed from a scratch file.
            ai_run_id=ai_run_id,
            continuation_auto_approve_item_seqs=auto_approve_item_seqs,
        )
        return {
            "raw_token": adv["token"],
            "token_id": adv["token_id"],
            "scratch_dir": adv["scratch_dir"],
            "mention": adv["mention"],
            # a re-spawned hop carries the same facts.
            "worker_document_type": adv.get("worker_document_type"),
            "auto_handled_item_seqs": adv.get("auto_handled_item_seqs") or [],
        }

    _svc().start_run(
        project_id=project_id,
        module=module,
        group_id=group_id,
        doc_ref=doc_ref,
        action_scope="new",
        mode="continuous",
        continuation_target_seq=target_seq,
        continuation_review_mode=review_mode,
        continuation_to_end=to_end,
        continuation_instruction_mode=instruction_mode,
        continuation_locale=locale,
        issued_to=issued_to,
        api_base_url=api_base_url,
        mention_builder=lambda _raw, _scratch: None,
        issue_builder=_issue_next,
        provider_id=base_provider_id,
        requested_ai_group_id=pending.get("requested_ai_group_id"),
        continuation_reworker_provider_id=pending.get("reworker_provider_id"),
        provider_pinned=provider_pinned,
        continuation_provider_overrides=overrides,
        continuation_note_overrides=note_overrides,
        continuation_default_note=default_note,
        chain_id=chain_id,
        chain_docs_target=chain_docs_target,
        chain_docs_reached=chain_docs_reached,
        continuation_auto_approve_item_seqs=auto_approve_item_seqs,
        continuation_step_timeout_sec=step_timeout_sec,
        continuation_restart_max_attempts=restart_max_attempts,
        continuation_review_count_overrides=review_count_overrides,
        continuation_reviewer_overrides=reviewer_overrides,
    )


def resume_chain(
    *, group_id: str, user_id: str, api_base_url: str, locale: str = "ko",
    is_admin: bool = False,
) -> dict:
    """Resume a paused chain (see `_resume_chain_locked`), then run what had to wait for
    the group's resume lock to be released.

    The lock is not reentrant. A question park whose replayed gate hands the chain to a
    server test run that has already ended resumes the chain again through this very
    function (review), so that resume is deferred to here.
    """
    after_release: list[Callable[[], None]] = []
    try:
        return _resume_chain_locked(
            group_id=group_id, user_id=user_id, api_base_url=api_base_url, locale=locale,
            is_admin=is_admin, after_release=after_release,
        )
    finally:
        for action in after_release:
            action()


def _resume_chain_locked(
    *, group_id: str, user_id: str, api_base_url: str, locale: str = "ko",
    is_admin: bool = False, after_release: list[Callable[[], None]],
) -> dict:
    """Resume a user-paused continuous chain from its next incomplete step.

    The ORDER is the overlap protection: (1) group lock → (2) active-run check →
    (3) atomic paused-row consumption → (4) start. A row consumed by another path
    (auto-resume, another session, an external worker) surfaces as resume_conflict,
    never as a second concurrent run.

    only the user who paused the chain (``paused_by``) or an admin may
    resume it -- a project-read-only teammate sending this group's id must not be able
    to consume or relaunch somebody else's paused chain. The check reads the row and
    the consumption below re-verifies the SAME snapshot via a compare-and-swap
    (fix): a plain group-only delete after the authorization read
    would let a newer row -- upserted by a *different* user between the two calls --
    be consumed by the old owner's already-authorized request. Tying the delete to
    the exact row the authorization check inspected closes that window.
    """
    from flowgate.ai.invoke.repository import ai_invoke_paused_chains as db_paused
    from flowgate.flow.workflow.decision import service as workflow_decision_service

    with _group_resume_lock(group_id):
        active = _svc()._active_run_for_group(group_id)
        if active is not None:
            raise _http_error(409, "run_already_active",
                              "An active run already exists for this group.",
                              run_id=active["run_id"])
        pre_row = db_paused.get_by_group(group_id)
        if pre_row is None:
            raise _http_error(409, "resume_conflict",
                              "This chain was already resumed by another path.",
                              group_id=group_id)
        # SS2: ownership is judged BEFORE anything else this row could tell
        # the caller -- a project-read-only teammate sending this group's id must not be
        # able to consume, relaunch, OR preflight somebody else's paused chain.
        if not is_admin and pre_row.get("paused_by") != user_id:
            raise _http_error(403, "paused_chain_forbidden",
                              "Only the user who paused this chain (or an admin) may "
                              "resume it.", group_id=group_id)
        project_id = group_id.split(".", 1)[0]
        preflight = _svc()._paused_row_resume_state(project_id, pre_row, include_target=True)
        if not preflight["resume_available"]:
            raise _http_error(
                422,
                preflight["resume_block_code"],
                preflight["resume_block_reason"],
                group_id=group_id,
            )

        # CAS-consume the exact row the authorization and preflight checks above just
        # read -- not a bare delete_and_return(group_id), which would happily take
        # whatever row is live at THIS instant even if it is not the row that was
        # authorized. A row that changed identity (newer paused_by/paused_at/stop_kind/
        # stop_run_id) between the reads fails the predicate and falls through to
        # resume_conflict below, same as "nothing to consume".
        row = db_paused.release_owned(
            group_id,
            paused_by=pre_row.get("paused_by"),
            paused_at=pre_row.get("paused_at"),
            stop_kind=pre_row.get("stop_kind"),
            stop_run_id=pre_row.get("stop_run_id"),
        )
        # release_owned is tri-state: a bare None (nothing left to
        # consume) and a ReleaseSuperseded (a newer row replaced the one this call was
        # authorized against) both fall through to the SAME resume_conflict here --
        # either way the row this call was authorized for is not the one to relaunch.
        if row is None or isinstance(row, db_paused.ReleaseSuperseded):
            raise _http_error(409, "resume_conflict",
                              "This chain was already resumed by another path.",
                              group_id=group_id)
        target_seq = preflight["_resume_target_seq"]

        def _restore_row(stop_code: Optional[str] = None) -> None:
            # The resume did not happen — put the consumed row back so the paused
            # card survives and the user can retry (row preservation).
            # review: ``stop_code`` re-parks it on the stop a replayed gate
            # reached instead; a row written meanwhile (a user pause) outranks that.
            try:
                if stop_code is not None and db_paused.get_by_group(group_id) is not None:
                    return
                db_paused.upsert(
                    group_id=row["group_id"],
                    doc_ref=row["doc_ref"],
                    paused_by=row["paused_by"],
                    paused_at=row["paused_at"],
                    continuation_target_seq=row.get("continuation_target_seq"),
                    docs_target=row.get("docs_target"),
                    docs_reached=int(row.get("docs_reached") or 0),
                    chain_id=row.get("chain_id"),
                    chain_docs_target=row.get("chain_docs_target"),
                    chain_docs_reached=int(row.get("chain_docs_reached") or 0),
                    stop_kind=row.get("stop_kind") or "user",
                    stop_code=stop_code or row.get("stop_code"),
                    stop_run_id=row.get("stop_run_id"),
                    stop_last_message_excerpt=row.get("stop_last_message_excerpt"),
                    # Restoring the row means restoring it whole: a retry of this resume
                    # must still find the user's selections (0365 DB0004 §5-3 case 5).
                    requested_ai_group_id=row.get("requested_ai_group_id"),
                    continuation_reworker_provider_id=row.get("continuation_reworker_provider_id"),
                    continuation_base_provider_id=row.get("continuation_base_provider_id"),
                    continuation_provider_pinned=row.get("continuation_provider_pinned"),
                    continuation_provider_overrides=row.get("continuation_provider_overrides"),
                    # part of restoring the row
                    # whole too — a failed resume must not drop the captured work executor.
                    continuation_work_executor_provider_id=row.get(
                        "continuation_work_executor_provider_id"),
                    continuation_default_note=row.get("continuation_default_note"),
                    continuation_note_overrides=row.get("continuation_note_overrides"),
                    # the N/T authoring mode + its per-item_seq selection are
                    # part of "restoring it whole" too — a failed resume must not silently
                    # drop the chain's ai_direct policy on retry.
                    continuation_instruction_mode=row.get("continuation_instruction_mode"),
                    continuation_auto_approve_item_seqs=row.get("continuation_auto_approve_item_seqs"),
                    continuation_step_timeout_sec=row.get("continuation_step_timeout_sec"),
                    continuation_restart_max_attempts=row.get("continuation_restart_max_attempts"),
                    # 0414: "restore it whole" includes the [검수] selection — a failed resume
                    # must not quietly turn the retry into an unreviewed chain.
                    continuation_review_count_overrides=row.get(
                        "continuation_review_count_overrides"),
                    continuation_reviewer_overrides=row.get("continuation_reviewer_overrides"),
                )
            except Exception:
                logger.warning("paused-row restore failed for %s", group_id, exc_info=True)

        try:
            # Preflight resolved the target before the row was consumed. Re-check only the
            # next item here: if it disappeared in the narrow lookup/delete window, the
            # existing nothing_to_resume self-cleaning contract remains authoritative.
            next_seq = _svc()._next_incomplete_item_seq(row["doc_ref"])
        except Exception:
            _restore_row()
            logger.exception("ai-invoke resume lookup failed for %s", group_id)
            raise _http_error(500, "resume_lookup_failed",
                              "Could not read the workflow sequence to resume. Retry later.")
        if next_seq is None or target_seq is None or int(next_seq) > int(target_seq):
            # Every step at or below the stored target is already complete; the consumed
            # row stays deleted on purpose (self-cleaning, the earlier implementation).
            raise _http_error(409, "nothing_to_resume",
                              "No remaining workflow step to resume.", group_id=group_id)

        # the root of the pause->resume mode-loss bug — this row is the
        # ONLY place the chain's N/T authoring policy survives a pause, and until this fix
        # neither the row schema nor this function read it back: _issue_resume never passed
        # continuation_instruction_mode to advance_workflow at all (silently normalizing to
        # auto_approved), and the start_run call below then hard-coded the literal string
        # "auto_approved". An ai_direct chain that got paused resumed as if the user had
        # never chosen ai_direct — the very selection this whole feature exists to keep.
        resume_instruction_mode = workflow_decision_service.normalize_continuation_instruction_mode(
            row.get("continuation_instruction_mode")
        )
        resume_auto_approve_item_seqs = (
            workflow_decision_service.normalize_continuation_auto_approve_item_seqs(
                db_paused.load_json_list(row.get("continuation_auto_approve_item_seqs"))
            )
        )
        # [edge] reviewer missing on resume: load_json_map degrades corrupt or non-object
        # text to None, so one damaged row loses its selection instead of blocking the resume.
        # A reviewer that has since been switched off is dropped from the map — and ONLY from
        # the map: the review COUNT survives, so that step is still reviewed, by the project
        # default reviewer. A new request would be refused outright (422 reviewer_unavailable);
        # a chain a person parked must never become a card that cannot restart.
        review_count_overrides = db_paused.load_json_map(
            row.get("continuation_review_count_overrides")
        )
        reviewer_overrides = review._resumable_reviewer_overrides(
            project_id, db_paused.load_json_map(row.get("continuation_reviewer_overrides"))
        )
        # Needed by resolve_step_executor if the gate below resolves to a REWORK hop — moved
        # up from the plain "new" path below so both paths read the same resolved values.
        gate_provider_pinned = bool(row.get("continuation_provider_pinned"))
        gate_base_provider_id = (
            row.get("continuation_base_provider_id")
            if gate_provider_pinned
            else _resumable_base_provider(project_id, row.get("continuation_base_provider_id"))
        )
        gate_provider_overrides = db_paused.load_json_map(
            row.get("continuation_provider_overrides")
        )
        # Needed by both the gate-dispatch bundle below and the plain "new" fallback further
        # down — resolved once, here, so the two paths can never drift into two different
        # answers for the same paused row.
        gate_note_overrides = db_paused.load_json_map(row.get("continuation_note_overrides"))
        gate_default_note = (row.get("continuation_default_note") or "").strip() or None
        gate_restart_max_attempts = row.get("continuation_restart_max_attempts")

        # A11: a row parked by REVIEW_NO_VERDICT_STOP_CODE
        # (or a legacy REVIEW_CAP_REACHED_STOP_CODE row that still needs another round) targets
        # a document that is still `pending_review` — `get_effective_head` refuses to advance
        # past it (`head_in_progress`), so the plain "new"-token path below can never resume
        # one. Re-derive the SAME gate `run_review_gate` would and dispatch to the SAME
        # review/rework spawn it uses, cold, exactly the way `resolve_review_gate` already
        # cold-derives everything else — no `last_stage`/`rounds_before` to restore, the DB
        # review-row count IS the round count. A gate that resolves to a plain work step
        # (nothing pending, or count=0) falls through unchanged to the existing "new" path.
        #
        # This bundle is exactly what `run_review_gate`/`_settle_gate_pass`/`_spawn_auto_resume`
        # read from later — a `pass` verdict on the resumed hop settles through THIS SAME
        # dict via the auto-resume queue (§2.9), so every field those callees hard-index
        # (`target_seq`) or silently carry forward (`note_overrides`, `default_note`,
        # `restart_max_attempts`) has to be here now, not just the fields the gate itself
        # reads. Omitting them does not fail loudly at dispatch time — the review/rework hop
        # launches fine — it fails later, either as a `KeyError` in `_spawn_auto_resume` once
        # the verdict lands and the chain tries to advance past this step, or as a silently
        # dropped handoff note / restart budget.
        gate_bundle = {
            "doc_ref": row["doc_ref"],
            "target_seq": target_seq,
            "to_end": row.get("continuation_target_seq") is None,
            "review_count_overrides": review_count_overrides,
            "reviewer_overrides": reviewer_overrides,
            "locale": locale,
            "issued_to": user_id,
            "api_base_url": api_base_url,
            "instruction_mode": resume_instruction_mode,
            "auto_approve_item_seqs": resume_auto_approve_item_seqs,
            "chain_id": row.get("chain_id"),
            "chain_docs_target": row.get("chain_docs_target"),
            "chain_docs_reached": row.get("chain_docs_reached"),
            "step_timeout_sec": row.get("continuation_step_timeout_sec"),
            "provider_overrides": gate_provider_overrides,
            "base_provider_id": gate_base_provider_id,
            # the actual work-hop executor
            # captured at pause/park time. resolve_step_executor already degrades a
            # no-longer-enabled provider to the next tier, so no _resumable_base_provider-
            # style pre-filter is needed here the way gate_base_provider_id needs one.
            "work_executor_provider_id": row.get("continuation_work_executor_provider_id"),
            "requested_ai_group_id": row.get("requested_ai_group_id"),
            "reworker_provider_id": row.get("continuation_reworker_provider_id"),
            "provider_pinned": gate_provider_pinned,
            "note_overrides": gate_note_overrides,
            "default_note": gate_default_note,
            "restart_max_attempts": gate_restart_max_attempts,
            # resume_chain calls resolve_review_gate directly (it does
            # not go through run_review_gate), so it needs the same pre-gate materialize
            # flag _maybe_auto_resume_hop sets — otherwise a WP-backed N/T that was never
            # materialized before the pause is invisible to the gate here too, and the
            # resumed advance_workflow() below re-creates it as pending_review only to hit
            # head_in_progress on the very next hop.
            "materialize_instruction_before_gate": True,
        }
        # review: a chain parked at its hand-off on its own question resumes into
        # the SAME gate that hand-off was about to run -- including a review/rework hop's
        # progress (`_question_park_gate_progress`) and the approve / reject / stop outcomes
        # the plain paths below cannot take (`_settle_question_park_gate`).
        handoff_requester = _question_handoff_requester(row)
        try:
            review._materialize_work_plan_instruction_before_gate(gate_bundle)
            gate_progress = (
                _question_park_gate_progress(gate_bundle, handoff_requester)
                if handoff_requester is not None else {}
            )
            gate = review.resolve_review_gate({**gate_bundle, **gate_progress})
        except Exception:
            _restore_row()
            logger.exception("ai-invoke resume gate lookup failed for %s", group_id)
            raise _http_error(500, "resume_lookup_failed",
                              "Could not read the review gate to resume. Retry later.")
        if handoff_requester is not None:
            settled = _settle_question_park_gate(group_id, gate, gate_bundle, _restore_row)
            if settled is not None:
                return settled
            # an approval this replay just made can expose a reviewed
            # WorkPlan N/T as the next head -- the same re-derivation run_review_gate does
            # after its own settle, so the resume reaches that instruction's review hop
            # instead of dying on head_in_progress in the plain path below.
            gate, settled = _question_park_gate_after_settle(
                group_id, gate, gate_bundle, _restore_row)
            if settled is not None:
                return settled
            if gate.get("stage") == WORK_HOP_KIND:
                waiting = _park_question_resume_on_server_test(
                    group_id, gate_bundle, row, _restore_row, after_release.append)
                if waiting is not None:
                    return waiting
        if gate.get("stage") in (REVIEW_HOP_KIND, REWORK_HOP_KIND):
            queued = {**gate_bundle, "last_stage": gate["stage"]}
            if gate["stage"] == REVIEW_HOP_KIND:
                queued["rounds_before"] = int(gate.get("rounds_used") or 0)
            else:
                queued["revision_before"] = int((gate.get("slot") or {}).get("revision_no") or 0)
            review._queue_gate_bundle(group_id, queued)
            spawn = _svc()._spawn_review_hop if gate["stage"] == REVIEW_HOP_KIND else _svc()._spawn_rework_hop
            try:
                started = spawn(group_id, queued, gate)
                if gate.get("answer_check_item_ids") and isinstance(started, dict):
                    # this review round checks these answers (question trace).
                    started = {**started, "answer_check_item_ids": gate["answer_check_item_ids"]}
                return started
            except HTTPException as exc:
                _svc().clear_auto_resume(group_id)
                _restore_row()
                detail = exc.detail if isinstance(exc.detail, dict) else {}
                if exc.status_code == 409:
                    raise _http_error(
                        409, "resume_launch_failed",
                        str(detail.get("message") or exc.detail or "Resume launch failed."),
                        group_id=group_id, restored=True, resume_stage="gate",
                        cause_code=detail.get("code"),
                    )
                raise
            except Exception:
                _svc().clear_auto_resume(group_id)
                _restore_row()
                logger.exception("ai-invoke resume review-gate spawn failed for %s", group_id)
                raise _http_error(500, "resume_launch_failed",
                                  "Could not relaunch the review gate. Retry later.")

        def _issue_resume(ai_run_id: Optional[str] = None) -> dict:
            # Same advance_workflow path as the continuous first hop / every inbox
            # self-chain hop, so instruction heads (N/T) keep their server-side
            # auto-creation instead of being handed to the AI to write (④).
            adv = workflow_decision_service.advance_workflow(
                doc_id=row["doc_ref"],
                issued_to=user_id,
                api_base_url=api_base_url,
                locale=locale,
                continuous=True,
                continuation_target_seq=target_seq,
                continuation_review_mode=False,
                continuation_instruction_mode=resume_instruction_mode,
                continuation_auto_approve_item_seqs=resume_auto_approve_item_seqs,
                ai_run_id=ai_run_id,      # 
            )
            return {
                "raw_token": adv["token"],
                "token_id": adv["token_id"],
                "scratch_dir": adv["scratch_dir"],
                "mention": adv["mention"],
                # a resumed hop is the same.
                "worker_document_type": adv.get("worker_document_type"),
                "auto_handled_item_seqs": adv.get("auto_handled_item_seqs") or [],
            }

        parts = group_id.split(".")
        module = parts[1] if len(parts) > 2 and parts[1] != "none" else None
        # hand the paused chain's own selections back to start_run. Passing
        # nothing here is what made every resume fall through to the default chain's first
        # (most expensive) provider — the same loss the per-hop re-spawn path already fixed
        # for auto-resume in the earlier implementation.
        # provider_pinned / base_provider_id / provider_overrides were already resolved above
        # (gate_provider_pinned / gate_base_provider_id / gate_provider_overrides), before the
        # gate-dispatch check — this plain "new" path reuses the same values.
        provider_pinned = gate_provider_pinned
        base_provider_id = gate_base_provider_id
        provider_overrides = gate_provider_overrides
        note_overrides = gate_note_overrides
        default_note = gate_default_note
        step_timeout_sec = row.get("continuation_step_timeout_sec")
        restart_max_attempts = gate_restart_max_attempts
        # review_count_overrides / reviewer_overrides were already resolved above, before the
        # gate-dispatch check — this plain "new" path reuses the same values.
        try:
            return _svc().start_run(
                project_id=project_id,
                module=module,
                group_id=group_id,
                doc_ref=row["doc_ref"],
                action_scope="new",
                mode="continuous",
                continuation_target_seq=target_seq,
                continuation_review_mode=False,
                continuation_instruction_mode=resume_instruction_mode,
                continuation_locale=locale,
                issued_to=user_id,
                continuation_to_end=row.get("continuation_target_seq") is None,
                api_base_url=api_base_url,
                mention_builder=lambda _raw, _scratch: None,
                issue_builder=_issue_resume,
                provider_id=base_provider_id,
                requested_ai_group_id=row.get("requested_ai_group_id"),
                continuation_reworker_provider_id=row.get("continuation_reworker_provider_id"),
                provider_pinned=provider_pinned,
                continuation_provider_overrides=provider_overrides,
                continuation_default_note=default_note,
                continuation_note_overrides=note_overrides,
                chain_id=row.get("chain_id"),
                chain_docs_target=row.get("chain_docs_target"),
                chain_docs_reached=row.get("chain_docs_reached"),
                continuation_auto_approve_item_seqs=resume_auto_approve_item_seqs,
                continuation_step_timeout_sec=step_timeout_sec,
                continuation_restart_max_attempts=restart_max_attempts,
                continuation_review_count_overrides=review_count_overrides,
                continuation_reviewer_overrides=reviewer_overrides,
            )
        except HTTPException as exc:
            _restore_row()
            detail = exc.detail if isinstance(exc.detail, dict) else {}
            if exc.status_code == 409:
                raise _http_error(
                    409, "resume_launch_failed",
                    str(detail.get("message") or exc.detail or "Resume launch failed."),
                    group_id=group_id, restored=True, resume_stage="advance_or_start",
                    cause_code=detail.get("code"),
                )
            raise
        except LookupError as exc:
            _restore_row()
            raise _http_error(
                404, "resume_advance_unavailable", str(exc),
                group_id=group_id, restored=True, resume_stage="advance",
            )
        except ValueError as exc:
            _restore_row()
            raise _http_error(
                409, "resume_advance_blocked", str(exc),
                group_id=group_id, restored=True, resume_stage="advance",
            )
