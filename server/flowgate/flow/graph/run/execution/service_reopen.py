"""The reopen of a card's attempt for an explicit command, and the write checks of an execution token.

Split out of ``service.py``: the reopen due check and the command fence, the reopen refusal and the reopen itself,
a no-review card's answer rework loop, a loop's state and the write validation of an execution.
``service`` re-exports every name here.
"""
from __future__ import annotations

import contextlib
import json
import logging

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.workspace.project.repository import groups as db_groups
from flowgate.flow.graph.store import run_store
from flowgate.flow.graph.run.execution import store as ledger, workspace, scheduling, fencing
from flowgate.flow.graph.run import stop, hold, editing, command
from flowgate.flow.graph.run.execution.service_requests import (
    _time_machine,
)

# The logger of ``service.py``, where this code lived: log records keep their logger name.
log = logging.getLogger("flowgate.flow.graph.run.execution.service")

_e = tables.graph_attempt_runs.c
_a = tables.graph_node_attempts.c


def reopen_due(flow_id) -> bool:
    """(L-2, T), outside every guard: an open node of the Flow's paused / idle run would
    be replaced by an explicit command (``REOPEN_NEW_ATTEMPT``). Only a hint for the command's entry (``command_fence``):
    the replacement itself is judged again inside the command's guard. A read that fails answers False (no fence: the
    command then replaces nothing and the next command does)."""
    from flowgate.flow.graph.engine.nodes import dispatch as node_dispatch
    from flowgate.flow.graph.engine.run import apply as run_apply
    try:
        run = run_store.current_run(flow_id)
        if run is None:
            return False
        rows = [r for r in run_store.node_runs(run["run_id"]) if r["status"] in ("open", "review")]
        if not rows:
            return False
        ctx = run_apply.load_context(run, (db_groups.get_by_id(flow_id) or {}).get("project_id"), None, [])
        # A node in review is replaced only to run a rejected server report's test again (``report_rerun``)
        return any(node_dispatch.report_rerun(ctx, r) if r["status"] == "review"
                   else node_dispatch.redispatch_kind(ctx, r) == node_dispatch.REOPEN for r in rows)
    except Exception:  # noqa: BLE001
        log.warning("reopen probe failed flow=%s", flow_id, exc_info=True)
        return False


@contextlib.contextmanager
def command_fence(flow_id):
    """An explicit command's entry, outside its Flow guard. When the command would
    replace an attempt (``reopen_due``), the Flow's Stop gate is taken exclusively first — the lock order every
    attempt replacement keeps (gate, then Flow guard; Stop): every side effect of the old attempt
    in flight (under the gate's shared hold) ends before the replacement commits, and none starts across it. A thread
    already inside a shared hold of the Flow takes no fence (its command replaces nothing). Yields whether it fenced."""
    # Also when the run would put a started card back to pending for its next definition (``release_due``).
    if fencing._held().get(flow_id) or not (reopen_due(flow_id) or _revision().release_due(flow_id)):
        yield False
        return
    with fencing.exclusive(flow_id):
        yield True


def _reopen_refusal(ctx, row, attempt_id, *, automatic=False, rerun=False):
    """Why the node's attempt is not replaced now (judged again inside the command's guard, T §4.5), or None.

    ``rerun``: the node is in review on a rejected server report and its test is run again
    (``node_dispatch.report_rerun``, judged again here). The report it replaces is no refusal; a result being merged
    (``integrating``) or a completion still to be bound is."""
    from flowgate.flow.graph.ports import card_settings_ports
    from flowgate.flow.graph.engine.nodes import dispatch as node_dispatch
    from flowgate.flow.graph.engine.run import result_binder, apply as run_apply
    key = row["node_key"]
    if not fencing.exclusive_held(ctx.flow_id):
        return "not_fenced"                                    # the command's entry did not fence: the next one does
    if rerun:
        if not node_dispatch.report_rerun(ctx, row):
            return "assignment"                                # no rejected server report in review any more
    elif not automatic and node_dispatch.redispatch_kind(ctx, row) != node_dispatch.REOPEN:
        return "assignment"                                    # the current stage assignment (held nodes: NONE)
    if key in frozenset(hold.held(ctx.flow_id) or ()) or key in _discard().discarded(ctx.flow_id):
        return "held"
    if _time_machine().busy(ctx.flow_id):
        return "time_machine_in_progress"
    named = sa.null() if attempt_id is None else _a.attempt_id == attempt_id    # ``== None`` would be IS NULL
    attempt = run_store._one(sa.select(tables.graph_node_attempts).where(named)) or {}
    if rerun:
        if attempt.get("integration_status") == "integrating":
            return "integrating"
    elif row.get("result_doc_id") or attempt.get("result_doc_id") or attempt.get("result_commit"):
        return "result_exists"
    if run_store._one(sa.select(_e.exec_id).where(
            _e.attempt_id == attempt_id, _e.status.in_(["requested", "running"])).limit(1)):
        return "execution_active"
    if card_settings_ports.ai_working(ctx.flow_id, key, None):
        return "ai_running"
    if result_binder.next_missing_event(ctx, run_apply.read_run_state(ctx), key) is not None:
        return "result_exists"                                 # a stored registration whose contact was lost binds
    return None


def reopen_attempt(ctx, row, *, automatic=False, rerun=False):
    """(L-2 ``REOPEN_NEW_ATTEMPT``), inside the explicit command's Flow guard, entered under
    the Flow's exclusive Stop gate (``command_fence``): the node's attempt (an assigned one waiting for a setting, an
    unavailable AI, or failed) is invalidated with its tokens, the node reset and opened again as a new attempt, then
    dispatched as any opening is (its stages resolved anew). the earlier implementation the earlier implementation B-6: also a waiting write stage — a person's
    manual write, an AI setup or an unavailable AI's wait — whose role changed (``reinterpret_wait``, invalidated as
    ``stage_reinterpret``: its documents stay the card's); an unchanged wait is never replaced. The
    replacement is judged again here (T §4.5): the fence
    held, the current stage assignment, Hold, Time Machine, no result (a lost registration binds first), no execution
    or AI working. A node in review is never reopened (its result stays) — but for ``rerun``: a TEST card in
    review whose server report was rejected (nobody can rewrite that report) is replaced the same way, invalidated as
    ``report_rerun`` (its scenario and report stay the card's): the new attempt reuses the approved scenario, runs the
    test again and its review judges the new report. Late contacts of the old attempt find it
    invalidated (``fencing``) and touch nothing of the new one."""
    from flowgate.flow.graph.ports import card_settings_ports
    from flowgate.flow.graph.engine.nodes import dispatch as node_dispatch
    from flowgate.flow.graph.engine.run import apply as run_apply
    current = next((r for r in run_store.node_runs(ctx.run_id) if r["node_key"] == row["node_key"]), None)
    if current is None or current["status"] != ("review" if rerun else "open"):
        return None
    attempt_id = run_store.active_attempt_id(ctx.run_id, row["node_key"])
    if not attempt_id:
        return None
    why = _reopen_refusal(ctx, current, attempt_id, automatic=automatic, rerun=rerun)
    if why is not None:
        log.info("attempt not replaced run=%s node=%s: %s", ctx.run_id, row["node_key"], why)
        return None
    # B-6: a waiting stage whose role changed is resolved again as a new attempt — the old attempt's tokens
    # are revoked (a person's write permission of the old assignment), its documents stay the card's
    # (``run_store.REINTERPRET_REASON``)
    verdict = card_settings_ports.stage_needs_dispatch(ctx, current)
    reason = (run_store.REPORT_RERUN_REASON if rerun else
              "answer_new_attempt" if automatic else
              run_store.REINTERPRET_REASON if verdict == "reinterpret_wait" else
              run_store.APPROVED_INSTRUCTION_REASON if verdict == "reopen_kept_instruction" else "stage_reopen")
    if not stop.invalidate_attempt(attempt_id, reason):
        return None
    current = next((r for r in run_store.node_runs(ctx.run_id) if r["node_key"] == row["node_key"]), current)
    if not stop.reset_node(ctx, current, reason):
        return None
    run_store.open_attempt(ctx.run_id, row["node_key"], int(ctx.run["revision_no"]))
    dispatch = node_dispatch.dispatch(ctx, row["node_key"])
    if run_store.open_node_run(ctx.run_id, row["node_key"], dispatch) != 1:
        raise AssertionError("graph run write missed its row: reopen " + row["node_key"])
    run_apply.emit_node_state(ctx, row["node_key"], "pending", "open", "opened", None, dispatch)
    if attempt_id:
        ctx.jobs.append(lambda: workspace.cleanup(attempt_id))
    return dispatch


def answer_rework_only(exec_id):
    """the loop execution ``exec_id`` was requested as a writer's answer rework on a
    card with no review (``fields.answer_rework_loop``): its gate ends it passed after the rework, never a review.
    Read from the execution's own request, whatever its status; False when it cannot tell."""
    if not exec_id:
        return False
    row = ledger.get(exec_id)
    if not row:
        return False
    try:
        payload = json.loads(row["request_json"])
    except (TypeError, ValueError):
        return False
    return payload.get("type") == "loop" and bool((payload.get("loop") or {}).get("answer_rework_only"))


def loop_state(exec_id):
    """Internal replay data, never taken from an HTTP caller's loop settings."""
    if not exec_id:
        return None
    row = ledger.get(exec_id)
    if not row or row["status"] != "requested":
        raise ledger.LeaseLost("review loop request is no longer available")
    payload = json.loads(row["request_json"])
    if payload.get("type") != "loop":
        return None
    return {"loop": dict(payload["loop"]), "review_run_ids": list(payload.get("review_run_ids") or [])}


def validate_write(job):
    exec_id = job.get("graph_exec_id")
    if not exec_id:
        raise ledger.LeaseLost("Graph write has no durable execution")
    row = ledger.get(exec_id)
    if not row or row["run_id"] != job["run_id"]:
        raise ledger.LeaseLost("Graph write no longer belongs to the open attempt")
    # no token for a stopping run's write, nor for an execution or attempt that no longer owns the node. Inside
    # the mapping guard: the refusal is recorded once it rolled back (``start_failed``).
    if row["status"] not in ("requested", "running"):
        raise fencing.refuse(row["attempt_id"], "validate_write", "execution_" + str(row["status"]), exec_id=exec_id)
    active = run_store.active_attempt_id(job["run_id"], job["node_key"])
    if row["attempt_id"] != active:
        raise fencing.refuse(row["attempt_id"], "validate_write", "attempt_superseded", exec_id=exec_id,
                             active_attempt_id=active)
    fencing.check(row["attempt_id"], "validate_write")


def _discard():
    from flowgate.flow.graph.run import discard
    return discard


def _revision():
    from flowgate.flow.graph.run import revision
    return revision


def _subflow_tree():
    from flowgate.flow.graph.canvas import subflow_tree
    return subflow_tree


def _draft_restore():
    from flowgate.flow.graph.run.recovery import draft_restore
    return draft_restore
