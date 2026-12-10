"""Run finalization, the reads of the document workflow (`finalize_workflow.py`).

The settle-and-judge step that decides what an attempt produced (the workflow-decide scope reads the
decided sequence), the conflict-resolution probe, the item a question was asked on, and the anchor
document of a run. They are the finalization code that reads the workflow sequence, so the import of
that repository lives in this one module.

Moved out of finalize.py as is; finalize.py re-exports every name defined here.
"""

from __future__ import annotations

import time
from typing import Optional

from flowgate.workspace.document.repository import documents as db_docs
from flowgate.flow.workflow.repository import workflow_sequences as db_wfseq
from flowgate.delivery.gate.merge import review as git_service
from flowgate.delivery.gate.merge.review import GitServiceError
from flowgate.ai.invoke.engine import admission
from flowgate.ai.invoke.engine.runtime import (
    _svc,
    logger,
)


def _settle_and_judge(run: dict) -> None:
    """Judge, then finalize — the pre-0359 shape, kept for every caller that wants both.

    split these two apart so the no-output retry has somewhere to stand:
    _worker now calls _judge_hop once per ATTEMPT and _finalize_run once per HOP.
    """
    _svc()._judge_hop(run)
    _svc()._finalize_run(run)


def _judge_hop(run: dict) -> None:
    """Decide what this attempt produced. Exactly once per attempt — never twice
    for one attempt, and never by merging two attempts' verdicts. docs_reached is always
    measured from the hop's baseline_seq, so a later attempt's document is simply the answer.

    Judgment content is unchanged from the pre-0359 _settle_and_judge; only the finalize call
    that used to be welded to each branch has been lifted out.
    """
    # A user-cancelled attempt skips the late-commit wait (F175-4).
    cancel_event = run.get("cancel_event")
    if not ((cancel_event is not None and cancel_event.is_set())
            or run.get("end_reason") == "cancelled"):
        time.sleep(_svc().ORACLE_SETTLE_SEC)
    if run.get("action_scope") == "resolve_conflict":
        resolved = _conflict_resolved(run)
        run["docs_reached"] = 0
        run["reached_doc_ids"] = []
        run["outcome"] = "complete" if resolved else "none"
        return

    oracle = run.get("completion_oracle")
    if oracle is not None:
        # The run's product is not a document (a Q&A answer row, an in-place revision, a
        # review row), so the document-reach oracle would judge every such run 'none'. Ask
        # the scoped judge instead — the scope default from `_SCOPE_PROBES` or
        # the caller's `completion_oracle` override.
        try:
            satisfied = bool(oracle())
        except Exception:
            logger.warning("ai-invoke scoped oracle failed for %s", run["run_id"], exc_info=True)
            satisfied = False
        run["docs_reached"] = 0
        run["reached_doc_ids"] = []
        run["outcome"] = "complete" if satisfied else "none"
        # Same "exited cleanly but produced nothing" signal the document oracle raises —
        # here it means the worker returned without ever writing its scope's row.
        run["oracle_mismatch"] = bool(
            not satisfied
            and run.get("end_reason") == "exited"
            and not run.get("register_errors")
            and not run.get("tool_call_misses")
            and not run.get("turn_limit_exhausted")
        )
        return

    new_docs: list[dict] = []
    try:
        new_docs = _svc()._oracle_new_docs(run)
    except Exception:
        logger.warning("ai-invoke oracle query failed for %s", run["run_id"], exc_info=True)

    workflow_decided = False
    if run.get("action_scope") == "workflow_decide":
        try:
            sequence = db_wfseq.get_sequence_by_doc_id(run["doc_ref"])
            workflow_decided = sequence is not None
            if workflow_decided and run.get("target_to_end"):
                # to-end scope = every worker item of the decided
                # sequence (item_seq space), not a group doc seq subtraction.
                resolved = admission._continuation_docs_target(
                    run["doc_ref"],
                    None,
                    pending_only=False,
                    continuation_instruction_mode=run["continuation_instruction_mode"],
                    continuation_auto_approve_item_seqs=run.get("continuation_auto_approve_item_seqs"),
                )
                if resolved is not None:
                    run["docs_target"] = resolved
                    if run.get("chain_docs_target", 0) <= 0:
                        run["chain_docs_target"] = resolved
        except Exception:
            logger.warning("ai-invoke workflow oracle failed for %s", run["run_id"], exc_info=True)

    # no min clamp — an overrun (more docs than the target) stays
    # visible in docs_reached/docs_target instead of being normalized away at the end.
    docs_reached = len(new_docs)
    run["docs_reached"] = docs_reached
    run["reached_doc_ids"] = [d["doc_id"] for d in new_docs]
    # (Q153 opt-1): under per-hop re-spawn each continuous hop delivers ONE
    # document and then hands the chain off (the self-chain withheld next_token and queued
    # the next hop). Judge such a hop against 1, not the whole remaining chain target, so an
    # intermediate hop settles "complete" (scratch cleaned) instead of a misleading "partial".
    hop_target = run["docs_target"]
    if run["mode"] == "continuous" and _svc().peek_auto_resume(run.get("group_id")) is not None:
        hop_target = 1
    if run.get("action_scope") == "workflow_decide" and run["mode"] == "single":
        run["outcome"] = "complete" if workflow_decided else "none"
    elif run.get("action_scope") == "workflow_decide" and not workflow_decided:
        # Pre-decision continuous run that never decided: no resolved target to satisfy.
        run["outcome"] = "partial" if docs_reached >= 1 else "none"
    elif docs_reached >= hop_target:
        run["outcome"] = "complete"
    elif docs_reached >= 1:
        run["outcome"] = "partial"
    else:
        run["outcome"] = "none"

    run["oracle_mismatch"] = bool(
        run["outcome"] == "none"
        and run.get("end_reason") == "exited"
        and not run.get("register_errors")
        and not run.get("tool_call_misses")
        and not run.get("turn_limit_exhausted")
    )


def _conflict_resolved(run: dict) -> bool:
    merge_id = run.get("merge_id")
    if merge_id is None:
        return False
    # a branch merge's run carries only the synthetic project-scoped key, so
    # its session is addressed by project instead of by group.
    owner_group, owner_project = git_service.merge_session_owner_args(merge_id, run["group_id"])
    try:
        conflicts = git_service.list_conflicts(
            owner_group, int(merge_id), **({"project_id": owner_project} if owner_project else {}),
        )
    except GitServiceError as exc:
        # A successful complete=true resolve closes the merge session; list_conflicts
        # then returns not_found. Treat closed/missing as terminal for this scoped oracle.
        return exc.status == 404
    except Exception:
        logger.warning("ai-invoke conflict oracle failed for %s", run["run_id"], exc_info=True)
        return False
    files = conflicts.get("files") or []
    return sum(int(f.get("conflict_count") or 0) for f in files) == 0


def _asking_item_seq(requester: Optional[dict]) -> Optional[int]:
    """The workflow step that asked, when the asking hop had already filled it.

    Only a hop that completed (a hand-off park) needs this: its slot is filled, so the
    spine's current hop -- what ``admission.continuation_hop_item_seq`` reads -- is already
    the NEXT step. A Q-only hop has not moved the spine, and keeps that reading unchanged.
    """
    if not requester or requester.get("outcome") != "complete":
        return None
    try:
        if requester.get("hop_item_seq") is not None:
            return int(requester["hop_item_seq"])
    except (TypeError, ValueError):
        return None
    if requester.get("mode") != "single" or not requester.get("doc_ref"):
        return None
    # A gate-owned review/rework hop (single-mode: no hop_item_seq) asked about the slot
    # whose document it worked on (review).
    try:
        seq = db_wfseq.get_sequence_for_member_doc(requester["doc_ref"])
        items = db_wfseq.get_sequence_items(seq["id"]) if seq is not None else []
    except Exception:  # noqa: BLE001 -- the spine's current step is the old fallback
        logger.warning("question responder: asking-slot lookup failed for %s",
                       requester.get("doc_ref"), exc_info=True)
        return None
    for item in items or ():
        if item.get("result_doc_id") == requester["doc_ref"] and item.get("item_seq") is not None:
            return int(item["item_seq"])
    return None


def _anchor_document(run: dict) -> tuple[Optional[int], Optional[str]]:
    """Where the notification lands when a human clicks it.

    A dead hop has no document of its own to point at, so it points at the last place the chain
    actually reached — "this much got done" — and falls back to the chain's spine document. An
    anchorless notification still beats a notification nobody gets.
    """
    candidates: list[str] = []
    reached = run.get("reached_doc_ids") or []
    if reached:
        candidates.append(reached[-1])
    hop_seq = run.get("hop_item_seq")
    try:
        seq = db_wfseq.get_sequence_for_member_doc(run["doc_ref"])
        items = db_wfseq.get_sequence_items(seq["id"]) if seq is not None else []
        previous = [
            item for item in items or []
            if item.get("result_doc_id")
            and item.get("result_doc_review_status") == "approved"
            and (hop_seq is None or (item.get("item_seq") or 0) < int(hop_seq))
        ]
        if previous:
            candidates.append(
                max(previous, key=lambda item: item.get("item_seq") or 0)["result_doc_id"]
            )
    except Exception:
        logger.warning("ai-invoke anchor lookup failed for %s", run["run_id"], exc_info=True)
    candidates.append(run["doc_ref"])
    for doc_id in candidates:
        try:
            doc = db_docs.get_by_id(doc_id) or {}
        except Exception:
            continue
        if doc.get("id") is not None:
            return int(doc["id"]), doc_id
    return None, None
