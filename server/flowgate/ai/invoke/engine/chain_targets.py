"""Continuation targets and chain start: the start intent, start_chain_at_instruction_review, continuation-target resolution, the server-test park and the sequence completion state.

Moved out of chain.py as is; chain.py re-exports every name defined here.
"""

from __future__ import annotations

import uuid
from typing import Any, Callable, Optional
from fastapi import HTTPException
from flowgate.workspace.document.repository import documents as db_docs
from flowgate.ai.invoke.repository import group_ai_leases as db_group_ai_leases
from flowgate.flow.workflow.repository import workflow_sequences as db_wfseq
from flowgate.shared import locale as request_locale

from flowgate.ai.invoke.engine import admission
from flowgate.ai.invoke.engine import review
from flowgate.ai.invoke.engine.runtime import group_resume_lock as _group_resume_lock
from flowgate.ai.invoke.engine.runtime import (
    HOP_HANDOFF_STOP_CODE,
    REVIEW_HOP_KIND,
    REWORK_HOP_KIND,
    _auto_resume_lock,
    _http_error,
    _svc,
    logger,
)


def park_for_server_test_run(
    group_id: str, pending: dict, run: dict, *,
    park: Optional[Callable[[str], None]] = None,
    defer: Optional[Callable[[Callable[[], None]], None]] = None,
) -> bool:
    """the next head is a TSR whose server run IS the next step.

    Approving a specification TS queued its run, so no hop starts and no hand-off token is
    issued: the chain is bound to the run (test_run_service.hand_chain_to_server_run) and
    parked on the test gate with the same durable ``test_run_pending`` row a hop that handed
    a TS to the gate leaves. The run's outcome resumes the chain (PASS), sends it to
    failure-origin review (FAIL), resumes it for manual/external entry, or stops it for a
    human. True when the chain was parked here; False starts the ordinary hop.

    ``park`` / ``defer`` are for `resume_chain` replaying a question park's gate (0688
    review): it has no live hop to park, so it puts the row it consumed back on
    ``test_run_pending``, and it holds the group's resume lock, which the resume of a run
    that already ended re-enters -- so that resume waits until the lock is released.
    """
    from flowgate.delivery.verify.runs import service as test_run_service
    from flowgate.ai.invoke.engine.runtime import TEST_RUN_PENDING_STOP_CODE

    doc_ref = pending.get("doc_ref")
    if not doc_ref or not pending.get("issued_to"):
        return False
    try:
        to_end = bool(pending.get("to_end") or pending.get("target_seq") is None)
        target_seq = _resolve_continuation_target(doc_ref, pending.get("target_seq"), to_end=to_end)
        handed = test_run_service.hand_chain_to_server_run(
            doc_ref,
            issued_to=pending["issued_to"],
            api_base_url=pending.get("api_base_url"),
            locale=request_locale.normalize(pending.get("locale")),
            continuation_target_seq=target_seq,
            continuation_review_mode=bool(pending.get("review_mode")),
            continuation_instruction_mode=pending.get("instruction_mode"),
            continuation_auto_approve_item_seqs=pending.get("auto_approve_item_seqs"),
            ai_run_id=run.get("run_id"),
        )
    except Exception:  # noqa: BLE001 -- the ordinary hop is the safe fallback
        logger.warning("server test-run hand-off failed for %s", group_id, exc_info=True)
        return False
    if handed is None:
        return False
    run["test_gate_doc_id"] = handed["ts_doc_id"]
    if park is None:
        _svc()._park_handoff(run, pending, TEST_RUN_PENDING_STOP_CODE)
    else:
        park(TEST_RUN_PENDING_STOP_CODE)
    # This hop already finalized, so the finalize-side resume ran before the row existed.
    # A run that has ended by now (or ended while the chain was being bound) is answered here.
    from flowgate.delivery.verify.repository import ts_runs as db_test_runs
    current = db_test_runs.get_run(handed["run_id"]) or {}
    if handed.get("finished") or current.get("status") not in ("running", "cancelling"):
        def _resume_ended_run() -> None:
            try:
                test_run_service.resume_test_gate_chain_for_hop(
                    handed["ts_doc_id"], api_base_url=pending.get("api_base_url"),
                    locale=request_locale.normalize_stored(pending.get("locale")),
                )
            except Exception:  # noqa: BLE001 -- the parked row stays resumable by hand
                logger.warning("test-gate resume after hand-off failed for %s", group_id,
                               exc_info=True)

        if defer is None:
            _resume_ended_run()
        else:
            defer(_resume_ended_run)
    return True


# A chain start's queued intent carries its own identity: the bundle is
# copied into the queue, so "is it still mine" cannot be an object-identity check, and
# equality is not ownership either (see _pop_auto_resume_if_same).
START_INTENT_KEY = "start_intent_id"


def _start_intent_row(group_id: str, queued: dict) -> Optional[dict]:
    """The durable row request_auto_resume just wrote for a chain start's intent, or None.

    A start queues before any run of its own exists, so that row's stop_run_id (and
    chain_id) is NULL -- which neither _clear_handoff_row nor delete_system_stop will ever
    match. A failed launch therefore takes it back by its exact identity instead
    (_withdraw_start_intent). Read under the group lock right after the queue and before
    the launch: only a system `hop_handoff` row for this chain's doc_ref and issuer with no
    stop run is this start's own; anything else is left to whoever wrote it. Best effort,
    like the write it reads back.
    """
    try:
        from flowgate.ai.invoke.repository import ai_invoke_paused_chains as db_paused

        row = db_paused.get_by_group(group_id)
    except Exception:  # noqa: BLE001
        logger.warning("ai-invoke chain-start intent row read failed for %s", group_id,
                       exc_info=True)
        return None
    if (
        row is None
        or (row.get("stop_kind") or "user") != "system"
        or row.get("stop_code") != HOP_HANDOFF_STOP_CODE
        or row.get("stop_run_id") is not None
        or row.get("doc_ref") != queued.get("doc_ref")
        or row.get("paused_by") != queued.get("issued_to")
    ):
        return None
    return row


def _withdraw_start_intent(
    group_id: str, intent_id: str, owned_row: Optional[dict],
) -> None:
    """Take back exactly what a failed chain start queued.

    Memory: the queue entry is popped only while it still carries this start's intent id --
    never a bare clear_auto_resume(group_id), which would also take a queue another owner
    wrote meanwhile. Durable: release_owned compare-and-swaps on the snapshot
    _start_intent_row read, so a newer row (a user pause, another owner's hand-off) is
    ReleaseSuperseded and survives. Without this the NULL-stop_run_id row outlived the
    failed launch, and every retry of the same start fell back on the paused-row probe to
    the ordinary first hop, which dies on head_in_progress at the pending_review T.
    """
    with _auto_resume_lock:
        current = _svc()._auto_resume.get(group_id)
        if current is not None and current.get(START_INTENT_KEY) == intent_id:
            _svc()._auto_resume.pop(group_id, None)
    if owned_row is None:
        return
    try:
        from flowgate.ai.invoke.repository import ai_invoke_paused_chains as db_paused

        released = db_paused.release_owned(
            group_id,
            paused_by=owned_row.get("paused_by"),
            paused_at=owned_row.get("paused_at"),
            stop_kind=owned_row.get("stop_kind"),
            stop_run_id=owned_row.get("stop_run_id"),
        )
    except Exception:  # noqa: BLE001
        logger.warning("ai-invoke chain-start intent row cleanup failed for %s", group_id,
                       exc_info=True)
        return
    if isinstance(released, db_paused.ReleaseSuperseded):
        logger.info("ai-invoke chain start on %s left a newer paused row in place", group_id)


def start_chain_at_instruction_review(
    *,
    project_id: str,
    group_id: str,
    doc_ref: str,
    target_seq: Optional[int],
    issued_to: str,
    api_base_url: str,
    locale: str = "ko",
    instruction_mode: Optional[str] = None,
    auto_approve_item_seqs: Optional[list] = None,
    review_count_overrides: Optional[dict] = None,
    reviewer_overrides: Optional[dict] = None,
    provider_overrides: Optional[dict] = None,
    base_provider_id: Optional[str] = None,
    provider_pinned: bool = False,
    note_overrides: Optional[dict] = None,
    default_note: Optional[str] = None,
    step_timeout_sec: Optional[int] = None,
    restart_max_attempts: Optional[int] = None,
) -> Optional[dict]:
    """Start a continuous chain whose head is a reviewed WorkPlan N/T at its review hop
.

    The first hop of continuous work goes through advance_workflow, which materializes a WorkPlan
    N/T head and -- when the step has a review count -- leaves it `pending_review` for the
    gate, then refuses to issue past it (head_in_progress): the start rolled back and the
    instruction was never reviewed (S0/S1). A hand-off reaches that review through
    run_review_gate; a start has no previous hop, so it derives the gate here, cold, the way
    resume_chain does, and launches the same review/rework hop through the same queue-then-
    launch order. Its verdict then continues the chain through the ordinary hand-off.

    Returns the started hop's result, or None when there is no such instruction waiting --
    then the caller starts the ordinary first hop exactly as before. A group with a live run,
    a lease or a paused row is left to that ordinary path too, so nothing is materialized
    behind another owner's back.
    """
    from flowgate.ai.invoke.repository import ai_invoke_paused_chains as db_paused
    from flowgate.flow.workflow.decision import service as workflow_decision_service

    if not doc_ref or not issued_to or target_seq is None or int(target_seq) < 1:
        return None
    # probe -> queue -> launch is ONE critical section, under the same group
    # lock resume_chain holds around its own queue-then-launch. Two starts that both passed a
    # bare read-only probe each queued an intent for this group; admission's atomic lease let
    # only one review hop start, and the refused start (run_in_progress) then took the
    # WINNER's queue back with it -- the T's verdict found nothing to hand off to and the
    # chain stopped again. Serialized, the second start probes after the first launched,
    # sees its run (and its intent row) and is left to the ordinary path, which refuses it
    # without touching the winner's intent.
    with _group_resume_lock(group_id):
        try:
            # Read-only probes. Any doubt falls back to the ordinary first hop, which reports
            # the same facts through its own admission checks.
            seq = db_wfseq.get_sequence_for_member_doc(doc_ref)
            head = db_wfseq.get_effective_head(seq["id"]) if seq is not None else None
            if (
                not head
                or (head.get("type") or "").upper()
                not in workflow_decision_service.INSTRUCTION_AUTO_TYPES
                or (
                    head.get("item_seq") is not None
                    and int(head["item_seq"]) > int(target_seq)
                )
            ):
                return None
            if _svc()._active_run_for_group(group_id) is not None:
                return None
            if (
                db_group_ai_leases.get_active(group_id)
                or db_paused.get_by_group(group_id) is not None
            ):
                return None
            chain_docs_target = admission._continuation_docs_target(
                doc_ref, int(target_seq),
                continuation_instruction_mode=instruction_mode,
                continuation_auto_approve_item_seqs=auto_approve_item_seqs,
            )
        except Exception:  # noqa: BLE001
            logger.warning("ai-invoke chain-start instruction probe failed for %s", group_id,
                           exc_info=True)
            return None
        if not chain_docs_target or chain_docs_target <= 0:
            return None
        bundle = {
            "doc_ref": doc_ref,
            "target_seq": int(target_seq),
            "to_end": False,
            "review_count_overrides": review_count_overrides,
            "reviewer_overrides": reviewer_overrides,
            "locale": locale,
            "issued_to": issued_to,
            "api_base_url": api_base_url,
            "instruction_mode": (
                workflow_decision_service.normalize_continuation_instruction_mode(
                    instruction_mode)
            ),
            "auto_approve_item_seqs": auto_approve_item_seqs,
            "chain_id": None,
            "chain_docs_target": chain_docs_target,
            "chain_docs_reached": 0,
            "step_timeout_sec": step_timeout_sec,
            "provider_overrides": provider_overrides,
            "base_provider_id": base_provider_id,
            "provider_pinned": bool(provider_pinned),
            "note_overrides": note_overrides,
            "default_note": default_note,
            "restart_max_attempts": restart_max_attempts,
            "materialize_instruction_before_gate": True,
        }
        review._materialize_work_plan_instruction_before_gate(bundle)
        gate = review.resolve_review_gate(bundle)
        stage = gate.get("stage")
        slot = gate.get("slot") or {}
        if (
            stage not in (REVIEW_HOP_KIND, REWORK_HOP_KIND)
            or (slot.get("doc_type") or "").upper()
            not in workflow_decision_service.INSTRUCTION_AUTO_TYPES
        ):
            return None
        if gate.get("reject_first"):
            result = _svc()._auto_reject(slot, review._latest_review_of(slot), bundle)
            if not result.get("ok"):
                raise _http_error(409, result.get("stop_code") or "review_reject_failed",
                                  result.get("detail") or "The automatic rejection failed.",
                                  group_id=group_id, doc_id=slot.get("doc_id"))
        queued = {**bundle, "last_stage": stage, START_INTENT_KEY: uuid.uuid4().hex}
        if stage == REVIEW_HOP_KIND:
            queued["rounds_before"] = int(gate.get("rounds_used") or 0)
        else:
            queued["revision_before"] = int(slot.get("revision_no") or 0)
        logger.info(
            "ai-invoke chain start on %s: head %s (item_seq %s) waits on its %s hop",
            group_id, slot.get("doc_id"), slot.get("item_seq"), stage,
        )
        review._queue_gate_bundle(group_id, queued)
        # The durable half of the intent, read back before the launch can overwrite it.
        owned_row = _start_intent_row(group_id, queued)
        spawn = (
            _svc()._spawn_review_hop if stage == REVIEW_HOP_KIND else _svc()._spawn_rework_hop
        )
        try:
            return spawn(group_id, queued, gate)
        except Exception:
            # The intent must not outlive the failed launch -- neither half of it, and only
            # THIS start's: a retry must find no row in its way, and another owner keeps
            # its own.
            _withdraw_start_intent(group_id, queued[START_INTENT_KEY], owned_row)
            raise


def _resolve_continuation_target(
    doc_ref: str,
    target_seq: Optional[int],
    *,
    to_end: bool = False,
    _sequence: Optional[dict] = None,
    _items: Optional[list[dict]] = None,
) -> int:
    """Resolve run-to-end against the sequence at the hop boundary."""
    if not to_end and target_seq is not None:
        return int(target_seq)
    sequence = _sequence if _sequence is not None else db_wfseq.get_sequence_for_member_doc(doc_ref)
    items = (
        _items
        if _items is not None
        else (db_wfseq.get_sequence_items(sequence["id"]) if sequence is not None else [])
    )
    resolved = max(
        (item["item_seq"] for item in items or [] if item.get("item_seq") is not None),
        default=None,
    )
    if resolved is None:
        raise HTTPException(status_code=409, detail={
            "code": "sequence_changed",
            "message": "The workflow sequence has no continuation target.",
        })
    if _items is None:
        head = _next_incomplete_item_seq(doc_ref)
    else:
        head = next((
            item.get("item_seq")
            for item in sorted(items, key=lambda candidate: candidate.get("item_seq") or 0)
            if item.get("result_doc_id") is None
            or item.get("result_doc_review_status") != "approved"
        ), None)
    if head is not None and resolved < head:
        raise HTTPException(status_code=409, detail={
            "code": "sequence_changed",
            "message": "The rebased continuation target precedes the workflow head.",
        })
    return int(resolved)


def resolve_continuation_target(
    doc_ref: str, target_seq: Optional[int], *, to_end: bool = False,
) -> int:
    """Public entry point for _resolve_continuation_target (task 2).

    Used by inbox_routes._continuation_self_chain / settle_completed_step and by
    review._settle_gate_pass — every "next hop is about to be issued/decided" point that
    lives outside this module — so a WP or human/worker sequence expansion is picked up
    the moment it matters instead of only when the chain happens to pause and resume.
    """
    return _resolve_continuation_target(doc_ref, target_seq, to_end=to_end)


def rebase_active_to_end(group_id: Optional[str], doc_ref: str) -> Optional[int]:
    """Eagerly refresh a live run-to-end target after WP expansion.

    Paused/handoff rows intentionally remain None: that is their durable run-to-end marker
    and resume resolves it through _resolve_continuation_target.
    """
    if not group_id:
        return None
    run = _svc()._active_run_for_group(group_id)
    if (
        run is None
        or run.get("mode") != "continuous"
        or not run.get("target_to_end")
        or run.get("doc_ref") != doc_ref
    ):
        return None
    resolved = _resolve_continuation_target(doc_ref, None, to_end=True)
    run["continuation_target_seq"] = resolved
    return resolved


_NO_SEQUENCE_SNAPSHOT = object()  # "no snapshot given" -- distinct from a read (None, [])


def _sequence_completion_state(
    doc_ref: Optional[str],
    *,
    _snapshot: Any = _NO_SEQUENCE_SNAPSHOT,
) -> tuple[bool, Optional[int]]:
    """``(a sequence was read, first incomplete item_seq)`` — the earlier implementation

    ``_next_incomplete_item_seq`` collapses two very different facts into one ``None``:
    "every slot is done" and "there is no sequence to look at". Resuming may treat both as
    "nothing to resume", but DELETING a stopped chain's card may not — a missing or
    unreadable sequence is no evidence at all. So the two facts are separated here and the
    old name keeps its single-value contract on top.

    ``_snapshot``, when given, is a caller's already-read ``(sequence, items)`` pair —
    e.g. active_all()'s ``get_sequence_snapshots_for_member_docs`` batch — and is used
    instead of a fresh DB read (the earlier implementation rework: the system-stop staleness check used
    to re-read the same sequence active_all() had already batched).

    Raises whatever the DB layer raises; callers that must not fail decide what an
    unreadable sequence means to them.
    """
    if not doc_ref:
        return False, None
    if _snapshot is not _NO_SEQUENCE_SNAPSHOT:
        seq, items = _snapshot
    else:
        seq = db_wfseq.get_sequence_for_member_doc(doc_ref)
        items = db_wfseq.get_sequence_items(seq["id"]) if seq is not None else None
    if seq is None:
        return False, None
    items = items or []
    if not items:
        return False, None          # a sequence with no slots proves nothing was finished
    for item in sorted(items, key=lambda i: i.get("item_seq") or 0):
        if item.get("result_doc_id") is None or item.get("result_doc_review_status") != "approved":
            return True, item.get("item_seq")
    return True, None


def _next_incomplete_item_seq(doc_ref: str) -> Optional[int]:
    """First workflow slot that is not complete. Completion uses the
    existing slot definition — result document exists AND is approved — exactly as
    ai_invoke_routes._continuation_target_error judges it."""
    return _sequence_completion_state(doc_ref)[1]


def _group_workflow_finished(group_id: Optional[str]) -> bool:
    """Did this whole group already reach final approval?

    The same DB reading git_service's finalize state and the dashboard's terminal-group
    filter use — R/B root at ``wf_done`` — reached through the public db.documents helper
    rather than another service's private function. Never raises: a probe that cannot read
    the table answers "not finished", which preserves the row.
    """
    if not group_id:
        return False
    try:
        return bool(db_docs.group_root_wf_done(group_id))
    except Exception:  # noqa: BLE001
        logger.warning("group wf_done probe failed for %s", group_id, exc_info=True)
        return False
