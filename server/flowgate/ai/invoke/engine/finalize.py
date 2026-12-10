"""Run finalization (`finalize.py`).

The last boundary of a run lifecycle, in one place: settle-and-judge, the timeout
diagnostics that separate "made no progress" from "hit the absolute ceiling", the stop
code and its human sentence, the durable `ai_invoke_runs` record, the chain-stop row,
the group-lease denial record, the failure notification, and the finished payload the
status API and the miniplayer render.

Every one of those used to be the tail of the worker file, which is why "the run ended"
had six spellings that could drift apart. They now share one module and one set of
constants (`SOURCE_DIRTY_FILES_LIMIT`, the stop-code sets in `runtime`).

The module is split by responsibility into `finalize_workflow` (settle and judge, the reads of the document
workflow), `finalize_steps` (timeout diagnostics, the prepare steps), `finalize_responder` (question-responder
helpers), `finalize_stop` (stop decision and records) and `finalize_persist` (durable record,
failure notification, finished payload). This file keeps `_finalize_run`, the question-responder
dispatch and continuation, and re-exports every name the pieces define, so
`flowgate.ai.invoke.engine.finalize` still answers to each name it always did.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from datetime import datetime, timezone
from typing import Optional

from flowgate.workspace.document.repository import documents as db_docs
from flowgate.ai.invoke.repository import group_ai_leases as db_group_ai_leases
from flowgate.infra.db.connection import now_iso
from flowgate.ai.invoke import run_end_hooks as ai_run_end_hooks
from flowgate.ai.invoke import chat_run_hooks
from flowgate.delivery.gate.merge import review as git_service
from flowgate.delivery.gate.merge.review import GitServiceError
from flowgate.infra.storage import paths as storage_paths

# `oracle` is also a local variable name in this file, so
# that sibling module is imported under an unambiguous alias. `worker` is not imported
# as a sibling: the one name this module used to reach there (`_absolute_cap_sec`) now
# lives on `runtime` (§13's parameter block), which keeps this module from opening a
# path back into worker.py (worker -> ... -> chain -> finalize would otherwise cycle).
from flowgate.ai.invoke.engine import admission
from flowgate.ai.invoke.engine.providers import terminal
from flowgate.ai.invoke.engine import oracle as oracle_module
from flowgate.ai.invoke.engine import review
from flowgate.ai.invoke.engine.runtime import (
    ENGINE_NOTIFY_STOP_CODES,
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
    SOURCE_DIRTY_FILES_LIMIT,
    TEST_GATE_BLOCKED_STOP_CODE,
    TEST_RUN_PENDING_STOP_CODE,
    _absolute_cap_sec,
    _actual_work_executor_provider_id,
    _known_run_prompts,
    _known_run_raw_tokens,
    _mark_scratch_completed,
    _redact_secrets,
    _runs_lock,
    _safe_scratch_log,
    _svc,
    excerpt,
    logger,
)

# The pieces split out of this file. Each one is imported by the names it defines, so every
# name (underscore ones included) still resolves here for the modules that read `finalize.<name>`.
# None of them imports this module, which keeps the package free of an import cycle.
from flowgate.ai.invoke.engine.finalize_workflow import (  # noqa: F401
    _settle_and_judge,
    _judge_hop,
    _conflict_resolved,
    _asking_item_seq,
    _anchor_document,
)
from flowgate.ai.invoke.engine.finalize_steps import (  # noqa: F401
    _TIMEOUT_KINDS,
    _format_span,
    _resolve_timeout_diagnostics,
    previous_timeout_handoff,
    _auto_resume_test_gate_chain,
    _finalize_messages,
    _finalize_stop,
    _verified_success,
    _oracle_hop_fresh,
    _ordered_settlement,
    _submission_settlement,
    _retained_manifest_reason,
    _scratch_audit_log,
    _finalize_scratch,
    _finalize_source,
    _source_access,
    _set_source_spill,
    _record_status_paths,
    record_deferred_source,
    _porcelain_path,
    _finalize_chat_run,
    _finalize_diagnostics,
    _finalize_review_checkpoint,
)
from flowgate.ai.invoke.engine.finalize_responder import (  # noqa: F401
    _json_map,
    _json_list,
    _question_responder_candidates,
    _responder_context_from_run,
    _responder_context_from_paused_row,
    open_questions_raised_by_run,
    responder_failure_of,
    _settle_question_responder_run,
)
from flowgate.ai.invoke.engine.finalize_stop import (  # noqa: F401
    _resolve_stop_code,
    PROVIDER_FAILED_STOP_CODE,
    _PROVIDER_ERROR_EVENT_TYPES,
    _PROVIDER_FAILURE_MESSAGE_MAX,
    _provider_error_message,
    provider_failure_of,
    is_resumable,
    _stop_reason_text,
    stop_reason_text,
    mark_chain_stop,
    LEASE_DENIAL_RECORD_LIMIT,
    mark_group_lease_denied,
    stamp_chain_stop,
    _CHAIN_KEEPING_STOPS,
    _apply_stop_row,
)
from flowgate.ai.invoke.engine.finalize_persist import (  # noqa: F401
    _REMOTE_JOB_RECORD_KEYS,
    _remote_job_record,
    _persist_run_record,
    _persist_register_context_failures,
    _notify_chain_failure_if_needed,
    _failure_error_text,
    finished_payload,
)


def _finalize_run(run: dict) -> None:
    """Prepare diagnostics independently, then use the retryable terminal boundary."""
    if run.get("post_process_recovered"):
        terminal.cleanup(run, reason="post_process_timeout")
        return
    if not terminal.check_owner(run):
        return
    respawn_pending = _svc().peek_auto_resume(run.get("group_id")) is not None
    if run.get("_terminal_abandoned"):
        respawn_pending = False
    steps = (
        ("messages", lambda: _finalize_messages(run)),
        ("stop", lambda: _finalize_stop(run, respawn_pending)),
        ("source", lambda: _finalize_source(run)),
        # chat runs close their open command
        # requests, then record the run change. Chat-only. With no port handler registered
        # the 0670 in-module path (_finalize_chat_run) does the same.
        ("chat_run", lambda: (
            chat_run_hooks.chat_run_finalize(run)
            if chat_run_hooks.registered(chat_run_hooks.ON_CHAT_RUN_FINALIZE)
            else _finalize_chat_run(run)
        )),
        ("diagnostics", lambda: _finalize_diagnostics(run)),
        ("stop_row", lambda: _apply_stop_row(run, respawn_pending)),
        ("review_checkpoint", lambda: _finalize_review_checkpoint(run)),
        ("notify", lambda: _notify_chain_failure_if_needed(run)),
    )
    for name, action in steps:
        if run.get("post_process_recovered"):
            break
        terminal.attempt(run, "prepare_" + name, action)
    # DB-1 S-1~S-3: final prefix save BEFORE any Graph/Q&A successor can be admitted.
    from flowgate.ai.roles import invocations as role_invocations
    role_invocations.finalize(run)
    # the run-end port's mark, before the release (see ``run_ended`` below).
    from flowgate.flow.graph.ports import graph_execution_hooks
    # a Graph execution's report reaches the Graph only while that execution is running with the
    # current lease token and its run / attempt may take it (not stopping, not invalidated); otherwise neither run-end
    # hook follows it (recorded by the Graph). Read before the release below ends the execution.
    if run.get("graph_exec_id") and not run.get("graph_lease_lost"):
        try:
            refused = graph_execution_hooks.call("report_refused", run)
        except Exception:  # noqa: BLE001 — an unjudged report is not handed off
            logger.warning("ai-invoke %s: Graph report check failed", run.get("run_id"), exc_info=True)
            refused = True
        if refused:
            run["graph_lease_lost"] = True
            run["graph_report_refused"] = True
    if not run.get("graph_lease_lost"):
        ai_run_end_hooks.run_ending(run)
    # an owned end of a Graph execution is handed on to its run-end stage below (``run_ended``);
    # until that stage is over the Graph keeps the run working (``graph_run_end_pending``, ``handoff_end``), so the run
    # never goes idle between the execution's ledger end and the stage that follows it.
    graph_exec = bool(run.get("graph_exec_id"))
    if graph_exec and not run.get("graph_lease_lost"):
        run["graph_run_end_pending"] = True
    # Persist the terminal row successfully BEFORE any destructive scratch cleanup.
    run["scratch_retained"] = run.get("scratch_dir")
    terminal.cleanup(run, handoff=respawn_pending, reason="normal_finish")
    if run.get("_record_persisted") and terminal.check_owner(run):
        terminal.attempt(run, "prepare_scratch", lambda: _finalize_scratch(run))
        _svc()._persist_run_record(run)
    # an AI responder POSTs while it still owns this lease, so the answer-path
    # attempt necessarily defers. Retry after finalization/release; human answers and
    # restart recovery already use the same helper directly from register_answer.
    _auto_resume_answered_question_chain(run)
    # a hop that handed a TS to the test gate parks test_run_pending above; if
    # the gate already passed while this worker was still finalizing, the resume could not
    # happen then (the group lease and the live run were still this hop's) — do it now,
    # strictly after the release, the same ordering the question resume relies on.
    _auto_resume_test_gate_chain(run)
    # a finished Q responder settles its own item (answered / failed /
    # user_decision) and, only after a real answer, moves the parked chain's NEXT open
    # question forward -- one item, strictly after this run's own lease release above,
    # and only while the original chain is still parked on question_pending.
    _continue_question_responder_chain(run)
    # proposal 1/2: the responder dispatch below starts a brand-new run through
    # the ordinary admission path, which refuses a second concurrent run for this group
    # (`run_in_progress`) as long as THIS hop's own lease is still held -- so it must run
    # strictly after the release directly above, never before it.
    if run.get("stop_code") == "question_pending":
        _dispatch_question_responder(run)
    # the run-end port (a Graph card's review stage starts here). Like
    # the resumes above it may admit a new run for this group, so it too runs strictly after
    # the release. No handler registered: nothing happens.
    # a Graph execution is handed on, and settled after, only when its end was proven owned to
    # its close (``graph_end_owned``: the lease held to the end, the ledger took the end, not a Stop's or the
    # recovery's late end, not an invalidated attempt's, not a stopping run's). A lost lease (a launcher a Stop
    # cancelled, one refused at launch), a refused report or a failed terminal end hands nothing on and settles
    # nothing — the Flow's run may be one started again since.
    owned = not run.get("graph_lease_lost") and (not graph_exec or bool(run.get("graph_end_owned")))
    try:
        if owned:
            ai_run_end_hooks.run_ended(run)
    finally:
        if graph_exec:
            graph_execution_hooks.call("handoff_end", run)
    if run.get("group_id") and owned:
        graph_execution_hooks.call("settle", run.get("group_id"))


def _auto_resume_answered_question_chain(run: dict) -> None:
    """Best-effort finalization hook for the last-answer continuation.

    The shared q_service helper re-checks the durable system stop and every open Q
    in the group, then enters the ordinary resume_chain CAS path. Calling it for all
    completed runs also closes the narrow race where a human answers while the
    requester itself is still finalizing its question_pending stop.
    """
    doc_ref = run.get("doc_ref")
    api_base_url = run.get("api_base_url")
    if not doc_ref or not api_base_url:
        return
    try:
        from flowgate.workspace.question import q as q_service

        q_service.auto_resume_answered_chain(
            doc_id=doc_ref,
            api_base_url=api_base_url,
            locale=run.get("continuation_locale") or "ko",
            responder_run=run if _is_question_responder_shaped(run) else None,
        )
    except Exception:
        logger.warning(
            "question answer finalization resume failed for %s",
            doc_ref,
            exc_info=True,
        )


# ── Automatic Q responder: dispatch · settle · continue ────────
#
# Safety boundaries ("automatic-execution safety boundaries", which outrank F1~F6):
#   1. a responder is dispatched only for an open item THIS parked chain's own hop
#      registered (asker_kind='ai', asker_ai_run_id == the run that stopped on
#      question_pending) — never for an older Q, a human's Q or another run's Q that
#      merely shares the container;
#   2. the responder is mode="single"/edit and never becomes a continuous run; the parked
#      chain is resumed only by q_service.auto_resume_answered_chain's CAS path;
#   4. one at a time: the next item is dispatched only from the finalization of the
#      previous responder, after its lease release, and an item is claimed durably
#      (question_items.responder_run_id) so a replayed event or a restart cannot start a
#      second responder for the same item while the first is live;
#   5. no loops: an item is auto-dispatched at most once (responder_state must be NULL);
#      a responder that failed, escalated or ended without an answer stops the sequence
#      right there, and a responder cannot register questions of its own
#      (q_tapi_routes.post_add_questions);
#   6. scope: the container is the one the parked chain's spine re-anchors to, and the
#      requester run id comes from that chain's own paused row.


def _is_question_responder_shaped(run: dict) -> bool:
    """The in-memory signature of a `dispatch_answer_run` run (any entrance, auto or
    [AI 답변 요청]): single-mode edit with a caller-supplied completion oracle that is
    not the engine's own scope oracle."""
    return bool(
        run.get("mode") == "single"
        and run.get("action_scope") == "edit"
        and run.get("completion_oracle") is not None
        and not run.get("scope_oracle_run")
    )


def _dispatch_responder_for_chain(ctx: dict, *, trigger: str) -> Optional[dict]:
    """Start ONE responder for the earliest open item the chain in ``ctx`` registered.

    Connects the pieces the review  found already built: the responder priority
    `review.resolve_question_responder_with_source` resolves (F1: runtime override →
    stored sequence reviewer → independent selected/default AI) and the same
    `q_answer_invoke_service.dispatch_answer_run` a human's [AI 답변 요청] click uses.
    No new AI execution engine is built here.

    Returns the start_run payload, or None when nothing was dispatched. An admission
    refusal is recorded on the item by dispatch_answer_run itself (F3) and re-raised to
    the caller, who logs it: a successful stop must never turn into an unhandled error.
    """
    requester = ctx.get("requester_run") or {}
    if not requester and ctx.get("requester_run_id"):
        try:
            requester = _svc().get_run_record(ctx["requester_run_id"]) or {}
            if not requester:
                from flowgate.ai.invoke.repository import ai_invoke_runs
                requester = ai_invoke_runs.get(ctx["requester_run_id"]) or {}
        except Exception:
            requester = {}
    if requester.get("graph_exec_id"):
        return None
    doc_ref = ctx.get("doc_ref")
    requester_run_id = ctx.get("requester_run_id")
    if not doc_ref or not requester_run_id:
        return None
    from flowgate.workspace.question.repository import questions as db_questions
    from flowgate.workspace.question.repository import question_items as db_question_items
    from flowgate.workspace.question import q as q_service
    from flowgate.ai.invoke import q_answer_invoke as q_answer_invoke_service

    # explicit containers (``ctx["anchors"]``) first, then the spine's anchor. A
    # Q-only park has only the latter; a hop parked at its hand-off registered its question
    # before it submitted, so the spine's anchor has since moved onto that submission.
    anchors: list[str] = []
    for candidate_doc in (*(ctx.get("anchors") or ()), q_service.resolve_question_anchor(doc_ref)):
        if candidate_doc and candidate_doc not in anchors:
            anchors.append(candidate_doc)
    anchor: Optional[str] = None
    target: Optional[dict] = None
    open_count = 0
    for candidate_doc in anchors:
        container = db_questions.get_container_by_doc(candidate_doc)
        if container is None or container.get("status") != "pending":
            continue
        unanswered = db_question_items.list_unanswered(container["id"]) or []
        open_count += len(unanswered)
        candidates = _question_responder_candidates(unanswered, requester_run_id)
        if candidates:
            anchor = candidate_doc
            target = min(candidates, key=lambda row: row.get("seq") or 0)
            break
    if anchor is None or target is None:
        if open_count:
            logger.info(
                "question responder (%s): %d open item(s) on %s, none raised by run %s and "
                "still untouched -- not dispatching", trigger, open_count, ", ".join(anchors),
                requester_run_id,
            )
        return None

    doc = db_docs.get_by_id(anchor)
    if doc is None:
        return None
    doc = {**doc, "doc_id": anchor}
    item = q_answer_invoke_service.resolve_item(anchor, target["id"])

    item_seq = ctx.get("item_seq")
    if item_seq is None:
        item_seq = admission.continuation_hop_item_seq(
            doc_ref,
            continuation_instruction_mode=ctx.get("instruction_mode"),
            continuation_auto_approve_item_seqs=ctx.get("auto_approve_item_seqs"),
        )
    provider_id, source = review.resolve_question_responder_with_source(
        ctx.get("reviewer_overrides"),
        item_seq,
        ctx.get("base_provider_id"),
        ctx.get("project_id"),
        doc_ref=doc_ref,
        review_count_overrides=ctx.get("review_count_overrides"),
        asker_provider_id=target.get("asker_actual_provider_id") or ctx.get("asker_provider_id"),
    )
    if provider_id is None:
        q_service.mark_responder_failed(
            target["id"], "no_independent_responder",
            "No independent enabled responder could be established; awaiting a human answer.",
            actor_user_id=ctx.get("issued_to"),
        )
        return None
    started = q_answer_invoke_service.dispatch_answer_run(
        doc=doc, item=item, issued_to=ctx.get("issued_to"),
        api_base_url=ctx.get("api_base_url"), provider_id=provider_id,
        provider_source=source, actor_user_id=ctx.get("issued_to"),
        # Keep 0110's reviewer -> selected header -> enabled defaults ordering
        # for startup fallback too, after the resolved head fails (0111 T-A3).
        responder_candidates=[(ctx.get("base_provider_id"), review.QUESTION_RESPONDER_SOURCE_HEADER)],
    )
    logger.info(
        "question responder (%s) dispatched run=%s item=%s seq=%s provider=%s (%s) for "
        "requester=%s", trigger, (started or {}).get("run_id"), target.get("id"),
        target.get("seq"), provider_id, source, requester_run_id,
    )
    return started


def _dispatch_question_responder(run: dict) -> None:
    """Auto-dispatch the AI responder for a `question_pending` stop.

    Only the earliest open item THIS hop registered is dispatched: one AI run answers
    exactly one item, the group lease permits one run per group, and the
    following items are reached one by one from each responder's own finalization
    (`_continue_question_responder_chain`). Every failure is swallowed and logged -- and,
    since 0661, left on the item as a 'failed' state a human can see and re-dispatch.
    """
    if run.get("graph_exec_id"):
        return
    doc_ref = run.get("doc_ref")
    if not doc_ref:
        return
    try:
        _dispatch_responder_for_chain(_responder_context_from_run(run), trigger="question_pending")
    except Exception:
        logger.warning(
            "question responder auto-dispatch failed for %s", doc_ref, exc_info=True,
        )


# ── the earlier implementation: a question left open by a hop that DID produce its document ───────────────
#
# everything above starts from a hop that stopped WITHOUT its document
# (`stop_code == "question_pending"`, set by worker._retry_eligible's `outcome != "complete"`
# probe). A worker that followed the help text -- register the Q, state the assumption,
# submit -- completed, handed off, and its question reached nobody but a person. The chain
# side (chain._park_on_own_open_question) now parks such a hop at its hand-off; these two
# helpers are its question half, built on the same boundaries 1-6 as the Q-only park.


def dispatch_responder_for_open_questions(
    run: dict, open_items: list[dict], *, item_seq: Optional[int] = None,
    base_provider_id: Optional[str] = None, reviewer_overrides: Optional[dict] = None,
    review_count_overrides: Optional[dict] = None,
) -> Optional[dict]:
    """Start ONE responder for a hop parked at its hand-off on its own open question.

    The same dispatch the Q-only park uses (`_dispatch_responder_for_chain`: reviewer of
    the asking step first, then the header pick, then the default chain), pointed at the
    containers the run's questions actually live on and at the step that asked. The
    following items are reached one by one from each responder's own finalization
    (`_continue_question_responder_chain`), unchanged. Never raises: an admission refusal
    is already recorded on the item by dispatch_answer_run (F3), and the chain stays
    parked for a person exactly as a failed Q-only dispatch leaves it.

    ``item_seq`` / ``base_provider_id`` / ``reviewer_overrides`` / ``review_count_overrides``
    are given for a gate-owned review/rework hop (single-mode, so none of them is on the
    run): the slot it worked on, the chain's header pick and the run's [검수] picks from the
    queued bundle (chain._gate_hop_responder_scope). A work hop reads them off its own run.
    """
    anchors = list(dict.fromkeys(
        item["anchor_doc_id"] for item in open_items or () if item.get("anchor_doc_id")
    ))
    ctx = {
        **_responder_context_from_run(run),
        "anchors": anchors,
        "item_seq": item_seq if item_seq is not None else run.get("hop_item_seq"),
    }
    if base_provider_id is not None:
        ctx["base_provider_id"] = base_provider_id
    if reviewer_overrides is not None:
        ctx["reviewer_overrides"] = reviewer_overrides
    if review_count_overrides is not None:
        ctx["review_count_overrides"] = review_count_overrides
    try:
        return _dispatch_responder_for_chain(ctx, trigger="question_pending_handoff")
    except Exception:
        logger.warning(
            "question responder auto-dispatch failed for %s", run.get("doc_ref"), exc_info=True,
        )
        return None


def _continue_question_responder_chain(run: dict) -> None:
    """After a Q responder finishes: settle its item, then dispatch the parked chain's
    next open question -- one item, only after a real answer.

    Best-effort and fully guarded: it only acts for a responder-shaped run that durably
    owns an item, and only while the group's paused row is still the system
    `question_pending` park of the ORIGINAL chain (a user pause, a cancel or an already
    resumed chain leave it untouched). The next item must have been registered by that
    chain's own stop run and never dispatched before.
    """
    if not _is_question_responder_shaped(run) or not run.get("run_id"):
        return
    try:
        from flowgate.workspace.question.repository import question_items as db_question_items
        from flowgate.ai.invoke.repository import ai_invoke_paused_chains as db_paused

        items = db_question_items.list_by_responder_run(run["run_id"])
        if not items:
            return
        outcome = _settle_question_responder_run(run, items)
        if outcome != db_question_items.RESPONDER_ANSWERED:
            logger.info(
                "question responder run %s ended as %s -- the question sequence stops here",
                run.get("run_id"), outcome,
            )
            return
        group_id = run.get("group_id")
        row = db_paused.get_by_group(group_id) if group_id else None
        if (
            row is None
            or (row.get("stop_kind") or "user") != "system"
            or row.get("stop_code") != "question_pending"
            or not row.get("stop_run_id")
        ):
            return
        _dispatch_responder_for_chain(
            _responder_context_from_paused_row(row, run), trigger="next_question",
        )
    except Exception:
        logger.warning(
            "question responder continuation failed after %s", run.get("run_id"), exc_info=True,
        )


# ── Stop classification ─────────────────────────────
