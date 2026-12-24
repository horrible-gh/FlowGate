"""Deletion protection for live work, never for completed history (0116 C-1)."""
import sqlalchemy as sa

from flowgate.ai.evaluation.repository import ai_evaluations
from flowgate.infra.db import tables


def active_run_provider_ids() -> set[str]:
    # Called with the lifecycle guard, before opening the settings transaction.
    # Finishing/removing a run can race harmlessly; new registration needs guard.
    from flowgate.ai.invoke.engine import runtime
    service = runtime._svc()
    with service._runs_lock:
        ids = set()
        for run in service._runs.values():
            if run.get("status") == "finished":
                continue
            ids.update(run.get("chain_provider_ids") or [])
            ids.add((run.get("provider") or {}).get("id"))
            ids.add(run.get("provider_id"))
        ids.discard(None)
        return ids


def deletion_reason(store, ids: list[str], active_ids: set[str]) -> str | None:
    if not ids:
        return None
    loops = tables.ai_invoke_document_review_loops.c
    if store._fetch_one(
        sa.select(loops.run_id)
        .where(loops.current_stage.in_(["rework", "review"]), loops.stop_reason.is_(None),
               sa.or_(loops.reviewer_provider_id.in_(ids), loops.rework_provider_id.in_(ids)))
        .limit(1)
    ):
        return "active_loop"
    if active_ids.intersection(ids):
        return "active_run"
    # Leases have no provider column. Only a token attached to a live lease is a
    # supporting marker: historical/unleased tokens must not prevent deletion.
    leases, tokens = tables.group_ai_leases.c, tables.tokens.c
    if store._fetch_one(
        sa.select(leases.run_id)
        .select_from(tables.group_ai_leases)
        .join(tables.tokens, tokens.token_id == leases.token_id)
        .where(leases.state.in_(["acquiring", "active", "releasing"]), tokens.provider_id.in_(ids))
        .limit(1)
    ):
        return "active_run"
    if ai_evaluations.active_for_providers(ids, store=store):
        return "active_evaluation"
    return None
