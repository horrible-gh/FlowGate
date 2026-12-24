"""Persistent state for document-scoped AI review loops."""
from __future__ import annotations

from typing import Optional

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store, now_iso

_d = tables.ai_invoke_document_review_loops.c

_MUTABLE = frozenset({"round_no", "current_stage", "stop_reason", "stop_detail", "last_hop_kind", "last_hop_outcome", "attempts_used", "updated_at"})

def insert(row: dict) -> dict:
    required = ("run_id","group_id","doc_ref","review_count","reviewer_provider_id","review_criteria","rework_provider_id","rework_timeout_sec","failure_restart_max_attempts","total_timeout_sec","review_baseline_id","baseline_revision_no","starts_with_rework","started_at","deadline_at","current_stage")
    missing = [key for key in required if row.get(key) is None]
    if missing:
        raise ValueError("missing loop fields: " + ", ".join(missing))
    stamp = row.get("created_at") or now_iso()
    values = {key: row[key] for key in required}
    values.update(rework_message=row.get("rework_message", ""), round_no=int(row.get("round_no", 1)),
                  attempts_used=int(row.get("attempts_used", 0)), created_at=stamp,
                  updated_at=row.get("updated_at") or stamp)
    get_store()._execute(sa.insert(tables.ai_invoke_document_review_loops).values(values))
    return get(row["run_id"])

def get(run_id: str) -> Optional[dict]:
    return get_store()._fetch_one(sa.select(tables.ai_invoke_document_review_loops).where(_d.run_id == run_id))

def checkpoint(run_id: str, *, expected_round_no: int, expected_stage: str, expected_updated_at: str, **updates) -> tuple[bool, Optional[dict]]:
    illegal = set(updates) - _MUTABLE
    if illegal:
        raise ValueError("immutable loop fields: " + ", ".join(sorted(illegal)))
    updates["updated_at"] = updates.get("updated_at") or now_iso()
    store = get_store()
    with store.transaction():
        affected = store._execute_affected(
            sa.update(tables.ai_invoke_document_review_loops)
            .where(_d.run_id == run_id, _d.round_no == expected_round_no, _d.current_stage == expected_stage,
                   _d.updated_at == expected_updated_at)
            .values(updates))
        latest = store._fetch_one(sa.select(tables.ai_invoke_document_review_loops).where(_d.run_id == run_id))
        return affected == 1, latest

def list_active_unstopped(limit: Optional[int] = None) -> list[dict]:
    """Active loop candidates, including loops whose last hop already returned its lease."""
    query = (sa.select(tables.ai_invoke_document_review_loops)
             .where(_d.stop_reason.is_(None), _d.current_stage.in_(["review", "rework"]))
             .order_by(_d.updated_at))
    return get_store()._fetch_all(query.limit(limit) if limit is not None else query)


def stop_unowned(run_id: str, *, stop_reason: str, detail: str,
                 expected_updated_at: str, at: Optional[str] = None) -> bool:
    """Close only the still-unprogressed active loop observed by the runtime sweep."""
    if stop_reason not in ("total_timeout", "retry_exhausted"):
        raise ValueError("invalid unowned loop stop reason: " + str(stop_reason))
    return get_store()._execute_affected(
        sa.update(tables.ai_invoke_document_review_loops)
        .where(_d.run_id == run_id, _d.current_stage.in_(["review", "rework"]), _d.stop_reason.is_(None),
               _d.updated_at == expected_updated_at)
        .values(current_stage="stopped", stop_reason=stop_reason, stop_detail=detail, updated_at=at or now_iso())
    ) == 1


def stop_for_restart_orphan(run_id: str, *, at: Optional[str] = None,
                            detail: str = "worker lease orphaned by server restart") -> bool:
    """Terminally stop an active loop whose worker disappeared during restart recovery.

    The stage/reason guards make this a one-way compare-and-swap: a competing recovery
    can win only once, and an already-terminal human or normal outcome is never relabelled.
    Round, hop history fields, and the original timestamps are deliberately untouched.
    """
    stamp = at or now_iso()
    return get_store()._execute_affected(
        sa.update(tables.ai_invoke_document_review_loops)
        .where(_d.run_id == run_id, _d.current_stage.in_(["review", "rework"]), _d.stop_reason.is_(None))
        .values(current_stage="stopped", stop_reason="restart_orphaned",
                stop_detail=detail, updated_at=stamp)
    ) == 1


def stop_for_checkpoint_failure(run_id: str, *, detail: str, at: Optional[str] = None) -> bool:
    """Terminally stop a loop whose hop checkpoint could not be written.

    Same one-way compare-and-swap as stop_for_restart_orphan: only a still-active loop with
    no terminal reason can be closed here, so a human hold or a normal outcome is never
    relabelled and a replay answers False. The reason is the existing `retry_exhausted` --
    the hop really did run out of ways to record itself -- and `stop_detail` carries what
    went wrong, so this needs no new stop_reason value and no new CHECK migration.
    Round, hop history fields and created_at are deliberately untouched.
    """
    stamp = at or now_iso()
    return get_store()._execute_affected(
        sa.update(tables.ai_invoke_document_review_loops)
        .where(_d.run_id == run_id, _d.current_stage.in_(["review", "rework"]), _d.stop_reason.is_(None))
        .values(current_stage="stopped", stop_reason="retry_exhausted",
                stop_detail=detail or "loop checkpoint could not be written", updated_at=stamp)
    ) == 1


def stop_for_abandoned_run(run_id: str, *, detail: str, at: Optional[str] = None) -> bool:
    """Terminally stop the loop of a run the post-process recovery abandoned.

    The worker's post-process recovery (worker._start_post_process_recovery) marks the run
    finished, discards any late classify/judge result and releases the group lease, so no
    hop of this run will ever checkpoint the loop again. Without this the row kept
    `current_stage IN (review, rework)` and `review_loop_active` reported the document as
    still under review (the card stayed locked) with no lease left for restart recovery to
    find. Same one-way compare-and-swap and the same existing `retry_exhausted` reason as
    stop_for_checkpoint_failure, `stop_detail` naming the cause: a human hold or a normal
    outcome is never relabelled, a replay answers False, no new CHECK migration.
    """
    stamp = at or now_iso()
    return get_store()._execute_affected(
        sa.update(tables.ai_invoke_document_review_loops)
        .where(_d.run_id == run_id, _d.current_stage.in_(["review", "rework"]), _d.stop_reason.is_(None))
        .values(current_stage="stopped", stop_reason="retry_exhausted",
                stop_detail=detail or "run abandoned by post-process recovery", updated_at=stamp)
    ) == 1


QUESTION_WAIT_HANDED_ON_DETAIL = "question_wait_handed_on"


def stop_for_question_wait_handoff(run_id: str, *, successor_run_id: str, at: Optional[str] = None) -> bool:
    """Close the loop row of a run parked for its questions once its successor run took the loop over.

    (A1): a parked loop keeps ``current_stage IN (review, rework)`` while it waits, so the
    card stays locked and its assignment reads as active. When the resumed execution's run is admitted it carries the
    loop on in a row of its own; this one is closed with the same one-way compare-and-swap and the existing
    ``retry_exhausted`` reason as the other safety stops (no new stop_reason, no CHECK migration). ``stop_detail``
    starts with ``question_wait_handed_on`` so no consumer reads it as the loop's verdict
    (``question_loop_wait.handed_on``).
    """
    stamp = at or now_iso()
    return get_store()._execute_affected(
        sa.update(tables.ai_invoke_document_review_loops)
        .where(_d.run_id == run_id, _d.current_stage.in_(["review", "rework"]), _d.stop_reason.is_(None))
        .values(current_stage="stopped", stop_reason="retry_exhausted",
                stop_detail=f"{QUESTION_WAIT_HANDED_ON_DETAIL}: {successor_run_id}"[:480], updated_at=stamp)
    ) == 1


QUESTION_WAIT_UNCONFIRMED_DETAIL = "question_wait_unconfirmed"


def stop_for_question_wait_unconfirmed(run_id: str, *, detail: str, at: Optional[str] = None) -> bool:
    """Stop a loop held at its hop boundary because its run's questions could not be confirmed.

    (A1): the question read failed, or open questions were found but their wait could not
    be stored (``question_loop_wait.hold``) — the next hop is never started on that. Same one-way compare-and-swap and
    the existing ``retry_exhausted`` reason as the other safety stops (no new stop_reason, no CHECK migration);
    ``stop_detail`` starts with ``question_wait_unconfirmed`` and names the cause. Round, hop history fields and
    created_at are untouched.
    """
    stamp = at or now_iso()
    return get_store()._execute_affected(
        sa.update(tables.ai_invoke_document_review_loops)
        .where(_d.run_id == run_id, _d.current_stage.in_(["review", "rework"]), _d.stop_reason.is_(None))
        .values(current_stage="stopped", stop_reason="retry_exhausted",
                stop_detail=(detail or QUESTION_WAIT_UNCONFIRMED_DETAIL)[:480], updated_at=stamp)
    ) == 1


def dismiss_card(run_id: str, *, at: Optional[str] = None) -> bool:
    """Mark this loop's MONITOR CARD as removed by its owner.

    Not a delete: the loop row and every round it recorded stay readable through the
    run detail and the run list. Only `ai_invoke_runs.list_review_loops_by_user` -- the
    one query /ai-invoke/active-all rebuilds bootstrap cards from -- skips it afterwards.

    The `card_dismissed_at IS NULL` guard makes this a compare-and-swap rather than a
    blind UPDATE, so the caller can tell a first removal (True) from a replay of one
    that already happened (False) instead of reporting success twice for one card.
    """
    return get_store()._execute_affected(
        sa.update(tables.ai_invoke_document_review_loops)
        .where(_d.run_id == run_id, _d.card_dismissed_at.is_(None))
        .values(card_dismissed_at=at or now_iso())
    ) == 1

def list_by_group(group_id: str, limit: int = 50) -> list[dict]:
    return get_store()._fetch_all(sa.select(tables.ai_invoke_document_review_loops).where(_d.group_id == group_id)
                                  .order_by(_d.updated_at.desc()).limit(limit))

def list_by_document(doc_ref: str, limit: int = 50) -> list[dict]:
    return get_store()._fetch_all(sa.select(tables.ai_invoke_document_review_loops).where(_d.doc_ref == doc_ref)
                                  .order_by(_d.updated_at.desc()).limit(limit))
