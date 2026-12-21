"""Spec run constants and the run-row helpers both admission and the worktree hold use.

Moved out of ``spec_execution`` unchanged; ``spec_execution`` re-exports every name, so
``spec_execution.<name>`` keeps working.
"""
from __future__ import annotations

import json

from flowgate.delivery.verify.repository import ts_runs as db_test_runs
from flowgate.delivery.verify.runs import spec as test_spec_service


RUN_KIND = "spec_execution"
ADMISSION_APPROVAL = "approval"
ADMISSION_REQUEST = "request"

# a TEST card's code run (``flow.card.settings.ts_code_first``): the card it is bound to, in result_meta, and the
# fence operation its source is judged under.
GRAPH_CODE_RUN = "graph_code_run"
GRAPH_CODE_RUN_OPERATION = "test_code_run"

# Run phases, kept in result_meta.phase; "queued" is a running row not yet picked.
PHASE_QUEUED = "queued"
# admitted while the Group has no worktree; held off the worker until it is made.
PHASE_WORKTREE = "preparing_worktree"
PHASE_PREPARING = "preparing"
PHASE_EXECUTING = "executing"
PHASE_FINALIZING = "finalizing"
PHASE_FINISHED = "finished"


ATTEMPT_WORKTREE_PREPARE_FAILED = "attempt_worktree_prepare_failed"


def run_availability(doc: dict, execution_token: dict | None = None, *, prepare: bool = False) -> dict:
    """Use Self-check's managed tree resolver, without its TR/settings restrictions.

    ``prepare`` (a TEST card's code run on its attempt token): an attempt no AI of it has started in yet -- a two-stage
    card whose scenario a person wrote, or a new attempt handed the approved scenario -- has no attempt tree, since an
    AI's execution makes it when it starts and the code run now comes before any AI. It is made first, as that
    execution would make it (``graph_source_hooks.prepare``; an attempt already prepared: nothing). A preparation that
    fails is ``attempt_worktree_prepare_failed`` with its cause in ``run_block_detail``."""
    from flowgate.delivery.report.self_check import service as self_check
    from flowgate.flow.graph.ports import graph_source_hooks
    target = doc
    try:
        if execution_token and prepare:
            try:
                graph_source_hooks.prepare(execution_token, project_id=doc["project_id"], group_id=doc["group_id"])
            except graph_source_hooks.GraphSourceError as exc:
                details = exc.details if isinstance(exc.details, dict) else {}
                return {"run_available": False, "run_block_reason": ATTEMPT_WORKTREE_PREPARE_FAILED,
                        "run_block_detail": details.get("reason") or exc.code}
        if execution_token:
            scope = graph_source_hooks.attempt_scope(
                execution_token, project_id=doc["project_id"], group_id=doc["group_id"])
            if scope:
                target = {**doc, "attempt_id": scope["attempt_id"],
                          "input_commit": scope["input_commit"], "attempt_token": execution_token}
        self_check._worktree(target)
    except (self_check.SelfCheckError, graph_source_hooks.GraphSourceError):
        return {"run_available": False, "run_block_reason": "managed_worktree_missing"}
    return {"run_available": True, "run_block_reason": None}


def merge_run_meta(run_id: str, **updates) -> dict:
    """Read-modify-write of one run's result_meta under the admission lock.

    The worker, a chain attaching to the run and the report bookkeeping all write here;
    merging keeps one writer from dropping another's keys (the chain context above all).
    """
    from flowgate.delivery.verify.runs import service as runner
    with runner._admission_lock:
        current = db_test_runs.get_run(run_id) or {}
        meta = test_spec_service.load_result_meta(current.get("result_meta"))
        meta.update(updates)
        db_test_runs.set_run_result_meta(run_id, json.dumps(meta, ensure_ascii=False))
    return meta


def _stop_chain_without_result(doc: dict, run_id: str) -> None:
    """A run that ended without recording a result still answers its chain.

    A prepare refusal or an execution error records no result, so the result path never
    reaches the test gate. A chain riding this run would wait forever: tell the human why it
    stopped and let the gate relabel the parked chain as blocked.
    """
    from flowgate.delivery.verify.runs import service as runner
    finished = db_test_runs.get_run(run_id) or {"run_id": run_id}
    if not test_spec_service.load_result_meta(finished.get("result_meta")).get("chain"):
        return
    try:
        runner._maybe_notify_chain_failure(doc, {**finished, "triggered_via": "token"})
        runner.continue_chain_after_test_gate(doc, None)
    except Exception:  # noqa: BLE001 -- the run's terminal state is already written
        runner.logger.warning("chain stop after %s failed", run_id, exc_info=True)
