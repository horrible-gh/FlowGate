"""The integration states of an approved attempt's result and the reads and writes around them.

Split out of ``merge.py`` (see its docstring for the whole integration): the status constants, the run's
integration reads (waiting / in progress / held / blocked), the integration hold of a run, the row update of one
attempt (``_set``), the wake-up and start of one integration (``_runnable``,
``_wake``, ``_begin``) and the group worktree / line branch an attempt merges into (``_group_root``,
``_session_blocks``). ``merge`` re-exports every name here.
"""
from __future__ import annotations

import contextlib
import logging
from pathlib import Path
from typing import Optional

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.workspace.project.repository import groups as db_groups
from flowgate.delivery.gate.repository import git_integration as db_git
from flowgate.flow.graph.model.run_policies import policies_of
from flowgate.flow.graph.store import run_store, subflow_store
from flowgate.flow.graph.canvas.flow_guard import with_flow_guard
from flowgate.delivery.gate.merge import review as git
from flowgate.flow.graph.ports import graph_source_hooks as port
from flowgate.flow.graph.run.execution import fencing, lines, workspace

# The logger of ``merge.py``, where this code lived: log records keep their logger name.
log = logging.getLogger("flowgate.flow.graph.run.result.merge")


NONE, PENDING, INTEGRATING = "none", "pending", "integrating"
INTEGRATED, CONFLICT, FAILED = "integrated", "conflict", "failed"
WAITING = (PENDING, INTEGRATING, CONFLICT, FAILED)       # approved, not done yet
IN_PROGRESS = (PENDING, INTEGRATING)                       # the run is working
HELD = (CONFLICT, FAILED)                                  # waits for a person / the next command
SESSION_KIND = db_git.SESSION_KIND_GRAPH_ATTEMPT_MERGE
HOLDER = "graph_attempt_merge"
SESSION_REASON = "merge_session:"
# graph_run_events admits only the run / node status events (migration 144): the record is a run status event with
# the status unchanged, told by its cause (as ``workspace.CAUSE``).
CAUSE = "attempt_integration"
SKIPPED = "skipped"
RUNNING, IDLE, STOPPING = "running", "idle", "stopping"
# The integration hold: a run status event (running -> running, or idle -> running when an idle run wakes) whose
# reason is the hold's kind — ``idle`` or the command that waits (``resume`` / ``command:<mode>``).
HOLD_CAUSE, HOLD_END_CAUSE = "integration_hold", "integration_hold_end"
HOLD_FAILED_CAUSE = "integration_hold_failed"            # a hold released by ``_release_hold``
HOLD_IDLE, HOLD_RESUME, HOLD_COMMAND = "idle", "resume", "command:"
# Legacy deferred conflicts remain readable and manually resumable. New integrations keep
# a session and run the bounded card_merge.auto_resolve coordinator. Explicit human resolution
# uses RESOLVE_REQUESTED and never restarts the automatic budget.
CONFLICT_DEFERRED = "conflict_deferred"
RESOLVE_REQUESTED = "resolve_requested"
DEFERRED = "deferred"                                       # a ``_merge`` outcome only, never recorded
# A test card's waiting merge dropped (``_drop_test_merge``): its integration goes back to ``none`` with this
# reason, and ``_finish`` tells it by this outcome (never recorded as a status).
TEST_CARD_NO_MERGE = "test_card_no_merge"
MERGE_SKIPPED = "merge_skipped"

_a = tables.graph_node_attempts.c
_v = tables.graph_run_events.c


def _equals(column, value):
    """As in SQL text, a missing value matches no row; ``== None`` would be IS NULL."""
    return sa.null() if value is None else column == value


def _status(row: Optional[dict]) -> str:
    return str((row or {}).get("integration_status") or NONE)


def needs_integration(row: dict) -> bool:
    """The attempt worked in its own Git worktree: its approval waits for the merge. Document-only and
    never-prepared attempts have nothing to merge."""
    record = workspace._mode(row)
    return bool(record and record.get("mode") == "worktree" and row.get("input_commit"))


def _test_card(ctx, key: str) -> bool:
    """A test card (TS: scenario and test report, ``slots.is_test_card``) changes no source, so its attempt
    has nothing to merge even when it worked in a worktree: its approval is never held for a merge."""
    from flowgate.flow.card.documents import slots
    node = ctx.node_rows.get(key) or {}
    return slots.is_test_card(node.get("node_type"), node.get("doc_type"))


# ── reads (inside a guard or not) ─────────────────────────────────────────────

def _active(run_id: str, node_key: str) -> Optional[dict]:
    return run_store._one(
        sa.select(_a.attempt_id, _a.integration_status, _a.integration_reason)
        .where(_a.run_id == run_id, _a.node_key == node_key, _a.status == "active"))


def integration_waiting(run_id: str, node_key: str) -> bool:
    """The node's card is approved and its merge is not done: the node stays in review."""
    return _status(_active(run_id, node_key)) in WAITING


def integrating(run_id: str, node_key: str) -> bool:
    """The merge of the node's approved result is requested or going on."""
    return _status(_active(run_id, node_key)) in IN_PROGRESS


def _any(run_id: str, statuses) -> bool:
    return bool(run_store._one(
        sa.select(_a.run_id)
        .where(_a.run_id == run_id, _a.status == "active", _a.integration_status.in_(list(statuses))).limit(1)))


def in_progress(run_id: str) -> bool:
    from flowgate.flow.card.merge import auto_resolve
    return _any(run_id, IN_PROGRESS) or auto_resolve.working(run_id)


def held(run_id: str) -> bool:
    return _any(run_id, HELD)


def waiting(run_id: str) -> bool:
    return _any(run_id, WAITING)


def integration_wire(attempt_id: Optional[str]) -> dict:
    row = run_store._one(
        sa.select(_a.run_id, _a.node_key, _a.integration_status, _a.integration_reason)
        .where(_a.attempt_id == attempt_id)) if attempt_id else None
    return {"integration_status": (row or {}).get("integration_status"),
            "integration_reason": (row or {}).get("integration_reason"),
            "integration_blocked_by": blocked_by(row)}


def blocked_by(row: Optional[dict]) -> Optional[str]:
    """the card a ``pending`` integration waits behind (its node key), or None — the node of
    the group's open ``graph_attempt_merge`` session, else another card of the run whose merge is in progress. Never
    guessed: anything else (a busy G of another kind, a gate reservation, an unreadable session) is None. Never
    raises (a run read goes on)."""
    if not row or _status(row) != PENDING:
        return None
    try:
        run = run_store.run_by_id(row["run_id"])
        session = db_git.get_open_session_by_group(run["group_id"]) if run else None
        if session is not None and db_git.session_kind(session) == SESSION_KIND:
            key = db_git.session_context(session).get("node_key")
            # A session of another line's worktree does not hold this merge (``_session_blocks``)
            if key and key != row["node_key"] and _session_blocks_row(session, row):
                return str(key)
        # ``!= None`` would be IS NOT NULL and match every card: a missing key matches no row.
        another = sa.null() if row["node_key"] is None else _a.node_key != row["node_key"]
        other = run_store._one(
            sa.select(_a.node_key)
            .where(_a.run_id == row["run_id"], _a.status == "active", _a.integration_status == "integrating", another)
            .order_by(_a.created_at, _a.attempt_id).limit(1))
        return str(other["node_key"]) if other else None
    except Exception:  # noqa: BLE001
        log.warning("Graph integration could not tell what %s waits for", row.get("node_key"), exc_info=True)
        return None


def _session_blocks_row(session: dict, row: dict) -> bool:
    """``_session_blocks`` for the node run ``row`` (its active attempt's merge target); a target that cannot be read
    counts as held."""
    try:
        active = _active(row["run_id"], row["node_key"])
        current = workspace.attempt(active["attempt_id"]) if active else None
        target = _group_root(current)[2] if current else None
    except Exception:  # noqa: BLE001 -- a read only
        target = None
    return _session_blocks(session, target)


def hold_of(run_id: str) -> Optional[str]:
    """The run's integration hold (its kind), or None: the last hold event, unless the run left running after it."""
    from flowgate.flow.graph.engine.run import events as run_events
    row = run_store._one(
        sa.select(_v.cause, _v.reason)
        .where(_v.run_id == run_id, _v.event_type == run_events.RUN_STATUS,
               sa.or_(_v.cause.in_([HOLD_CAUSE, HOLD_END_CAUSE]),
                      sa.and_(_v.to_status != "running", sa.func.coalesce(_v.from_status, "") != _v.to_status)))
        .order_by(_v.event_seq.desc()).limit(1))
    if not row or row.get("cause") != HOLD_CAUSE:
        return None
    return str(row.get("reason") or HOLD_IDLE)


def holding(run_id: str) -> bool:
    """A running run whose waiting integrations go first: it opens, refills and dispatches nothing."""
    run = run_store.run_by_id(run_id)
    return bool(run) and run["status"] == RUNNING and hold_of(run_id) is not None


def propagation_held(run_id: str) -> bool:
    """``run_apply.read_run_state``: while a run holds for its integrations, a result's propagation waits."""
    return holding(run_id)


def _node(row: dict) -> Optional[dict]:
    return next((n for n in run_store.node_runs(row["run_id"]) if n["node_key"] == row["node_key"]), None)


def _merge_id(row: dict) -> Optional[int]:
    reason = str(row.get("integration_reason") or "")
    if not reason.startswith(SESSION_REASON):
        return None
    try:
        return int(reason[len(SESSION_REASON):])
    except ValueError:
        return None


def _session_open(merge_id: Optional[int]) -> bool:
    session = db_git.get_session(merge_id) if merge_id else None
    return session is not None and session.get("status") == "open"


def session_pending(run_id: str) -> list[str]:
    """The run's ``conflict`` attempts whose merge session is still open (a Stop waits for their abort)."""
    return [r["attempt_id"] for r in run_store._all(
        sa.select(_a.attempt_id, _a.integration_reason)
        .where(_a.run_id == run_id, _a.status == "active", _a.integration_status == "conflict")
        .order_by(_a.created_at, _a.attempt_id))
        if _session_open(_merge_id(r))]


def _project_of(flow_id: str) -> Optional[str]:
    return (db_groups.get_by_id(flow_id) or {}).get("project_id")


# ── writes ────────────────────────────────────────────────────────────────────

def _note(row: dict, status: str, reason: Optional[str], **extra) -> None:
    """Inside a guard, before any run context of that guard is loaded: the run event of the change."""
    from flowgate.flow.graph.engine.run import events as run_events
    run = run_store.run_by_id(row["run_id"])
    seq = int(run["last_event_seq"]) + 1
    payload = {"kind": CAUSE, "flow_id": run["group_id"], "run_id": run["run_id"],
               "revision_no": run.get("revision_no"), "event_seq": seq, "from": run["status"], "to": run["status"],
               "cause": CAUSE, "reason": status, "attempt_id": row["attempt_id"], "node_key": row["node_key"],
               "integration_status": status, "integration_reason": reason, **extra}
    inside = subflow_store.subflow_of(run["group_id"], int(row["revision_no"]), row["node_key"])
    if inside is not None:                     # the subflow card on the main canvas shows this card's change
        payload["subflow_key"] = inside
    run_store.append_event(row["run_id"], seq, run_events.RUN_STATUS, payload, node_key=None,
                           from_status=run["status"], to_status=run["status"], cause=CAUSE, result_doc_id=None,
                           canvas_state=None, actor_user_id=None, reason=status)
    run_events.queue(_project_of(run["group_id"]), run["group_id"], run_events.RUN_STATUS, payload)


def _set(attempt_id: str, status: str, reason: Optional[str], expect, extra: Optional[dict] = None) -> bool:
    """One guarded conditional move of an active attempt's integration from one of ``expect`` (``extra``: more fields
    of its run event)."""
    row = workspace.attempt(attempt_id)
    if not row:
        return False

    def body() -> bool:
        current = workspace.attempt(attempt_id)
        before = _status(current)
        if not current or current["status"] != "active" or before not in expect:
            return False
        if run_store._affected(
                sa.update(tables.graph_node_attempts)
                .where(_equals(_a.attempt_id, attempt_id), _a.status == "active",
                       sa.func.coalesce(_a.integration_status, "none") == before)
                .values(integration_status=status, integration_reason=reason)) != 1:
            raise AssertionError("attempt integration changed while recording")
        _note(current, status, reason, **(extra or {}))
        return True
    return with_flow_guard(row["group_id"], body)


def hold_command(ctx, command: Optional[str]) -> None:
    """``run_service._go_on``, in the command's guard once the run is running: the command waits for the drain
    (its re-dispatch, drain and openings follow in ``_end_hold``)."""
    from flowgate.flow.graph.engine.run import apply as run_apply
    kind = HOLD_RESUME if command is None else HOLD_COMMAND + str(command)
    run_apply.emit_run_status(ctx, RUNNING, RUNNING, HOLD_CAUSE, kind)


# ── the integration ───────────────────────────────────────────────────────────

def _time_machine_busy(flow_id: str) -> bool:
    """a Flow with an unfinished Graph Time Machine operation (it keeps the run idle; its Git step holds the
    group's G and reverts on the group branch, and its DB step needs the run idle) has no integration woken or started,
    whatever its run's status; a pending integration waits for the next command's drain."""
    from flowgate.flow.graph.time_machine.operation import busy
    return busy(flow_id)


def _runnable(attempt_id: str) -> bool:
    """(a): the run running / paused / idle (never stopping), the attempt active and pending; no Time Machine
    operation of the Flow unfinished, whatever the run's status."""
    row = workspace.attempt(attempt_id)
    if not row or row["status"] != "active" or _status(row) != PENDING:
        return False
    run = run_store.run_by_id(row["run_id"])
    if not run or fencing._status(run["status"]) not in fencing.OPENING:
        return False
    return not _time_machine_busy(row["group_id"])


def _wake(attempt_id: str) -> None:
    """(a) an idle run's pending integration: the run goes running under the hold ``idle`` before anything of the
    integration happens (working, locked, Stop-able); its propagation keeps waiting for the next command."""
    from flowgate.flow.graph.engine.run import apply as run_apply
    row = workspace.attempt(attempt_id)
    if not row:
        return

    def body() -> None:
        current = workspace.attempt(attempt_id)
        if not current or current["status"] != "active" or _status(current) != PENDING:
            return
        run = run_store.run_by_id(current["run_id"])
        if run is None or fencing._status(run["status"]) != IDLE or _time_machine_busy(run["group_id"]):
            return
        ctx = run_apply.load_context(run, _project_of(run["group_id"]), None)
        if run_store.set_run_status(run["run_id"], IDLE, RUNNING) != 1:
            raise AssertionError("integration wake missed its run")
        ctx.run["idle_reason"] = None
        run_apply.emit_run_status(ctx, IDLE, RUNNING, HOLD_CAUSE, HOLD_IDLE)
    with_flow_guard(row["group_id"], body)


def _begin(attempt_id: str, flow_id: str) -> bool:
    """(d) pending -> integrating, in the Flow guard: a Stop's ``stopping`` commits before (none starts) or after
    (this one goes on to its end, and the Stop waits for it)."""
    def body() -> bool:
        if not _runnable(attempt_id):
            return False
        current = workspace.attempt(attempt_id)
        if not current.get("result_commit") or run_store._affected(
                sa.update(tables.graph_node_attempts)
                .where(_equals(_a.attempt_id, attempt_id), _a.status == "active", _a.integration_status == "pending")
                .values(integration_status="integrating", integration_reason=None)) != 1:
            return False
        _note(current, INTEGRATING, None)
        return True
    return with_flow_guard(flow_id, body)


def _join_card(row: Optional[dict]) -> bool:
    """The attempt is a join card's (``join.is_join``); its merge, target and end are ``join``'s."""
    from flowgate.flow.graph.run.result import join as join_card
    return join_card.is_join(row)


def _group_root(row: dict) -> tuple[Optional[str], Optional[Path], Optional[str]]:
    """(project_id, the worktree the attempt's result is merged in, its branch) or Nones. The attempt's line
    branch and worktree when its workspace record names one (``lines.merge_branch``), else the group worktree and
    branch (line 1, an attempt without a recorded line branch). A record naming another Flow's branch merges nowhere.
    A join card's attempt merges its incoming lines into its own line's branch and worktree
    (``join.target_root``)."""
    if _join_card(row):
        from flowgate.flow.graph.run.result import join as join_card
        return join_card.target_root(row)
    try:
        project_id = workspace._project(row)
    except port.GraphSourceError:
        return None, None, None
    state = git.db_git.get_state(row["group_id"]) or {}
    name = git._project_name(project_id)
    if not state.get("worktree_registered") or not state.get("branch") or not name:
        return project_id, None, None
    try:
        line_branch = lines.merge_branch(workspace._mode(row), state["branch"])
    except port.GraphSourceError:
        log.warning("Graph integration found a line branch of another Flow attempt=%s", row.get("attempt_id"))
        return project_id, None, None
    if line_branch:
        return project_id, git.src_root(name, line_branch), line_branch
    return project_id, git.src_root(name, state["branch"]), state["branch"]


def _line_target(row: dict, target_branch: Optional[str]) -> bool:
    """``target_branch`` is the line branch (N >= 2) the attempt's workspace record names, not the group
    branch. An unreadable record is the group branch, as before."""
    try:
        number, branch = lines.recorded(workspace._mode(row))
    except Exception:  # noqa: BLE001 -- a read only
        return False
    return number > lines.FIRST_LINE and bool(target_branch) and branch == target_branch


def _session_target(session: dict) -> Optional[str]:
    """The branch an open ``graph_attempt_merge`` session merges into: its line branch, else the group branch."""
    context = db_git.session_context(session) or {}
    return context.get("line_branch") or context.get("branch")


def _session_blocks(session: Optional[dict], target_branch: Optional[str]) -> bool:
    """One open session per group stays; a ``graph_attempt_merge`` session of another line's
    worktree does not hold a merge into this branch (each line merges in its own worktree). Any other session, or one
    whose target cannot be told, holds it as before."""
    if session is None:
        return False
    if db_git.session_kind(session) != SESSION_KIND:
        return True
    other = _session_target(session)
    return not other or not target_branch or other == target_branch


def _in_group(row: dict) -> bool:
    """(c) the result is already on the group branch (a run base, the Flow branch HEAD or a predecessor's result). A
    Join's merged input is not: it is merged, else the ended attempt's branch removal would leave it unreferenced."""
    _project_id, root, _branch = _group_root(row)
    return root is not None and git._is_ancestor(root, row["result_commit"], "HEAD")


def _trailer(row: dict) -> str:
    return f"FlowGate-Attempt: {row['attempt_id']}\nFlowGate-Result: {row['result_commit']}"


def _end_hold(flow_id: str, *, drained: bool) -> None:
    """A hold ends: an idle run's once none of its integrations is pending / integrating (the run goes idle again,
    the done's propagation waiting for the next command); a command's once the drain has asked every waiting one
    (``drained``: the command goes on from the state of that moment). Never raises."""
    from flowgate.flow.graph.engine.run import apply as run_apply, service as run_service
    from flowgate.flow.graph.run.execution import store as execution_store, settle
    jobs: list = []

    def body() -> None:
        run = run_store.active_run(flow_id)
        if run is None or run["status"] != RUNNING:
            return
        kind = hold_of(run["run_id"])
        if kind is None or (kind == HOLD_IDLE and in_progress(run["run_id"])) or (kind != HOLD_IDLE and not drained):
            return
        ctx = run_apply.load_context(run, _project_of(flow_id), None, jobs)
        run_apply.emit_run_status(ctx, RUNNING, RUNNING, HOLD_END_CAUSE, kind)
        if kind != HOLD_IDLE:
            command = None if kind == HOLD_RESUME else kind[len(HOLD_COMMAND):] or None
            run_service.go_on_command(ctx, command, policies_of(run_store.policy_entries(ctx.run_id)))
            return
        if execution_store.working(ctx.run_id):
            run_apply.settle_run(ctx)               # an explicit review request took the run meanwhile
            return
        rows = run_store.node_runs(ctx.run_id)
        reason = settle.idle_reason(ctx, rows, run_apply.read_run_state(ctx))
        if run_store.set_run_status(ctx.run_id, RUNNING, IDLE, reason) != 1:
            raise AssertionError("integration hold end missed its run")
        ctx.run["idle_reason"] = reason
        run_apply.emit_run_status(ctx, RUNNING, IDLE,
                                  settle.CAUSE_COMPLETED if reason == settle.IDLE_COMPLETED else settle.CAUSE_IDLE)

    try:
        # (T): the held command's re-dispatch may replace an attempt — its fence first, as at its entry
        from flowgate.flow.graph.run.execution import service as execution
        with (execution.command_fence(flow_id) if drained else contextlib.nullcontext()):
            with_flow_guard(flow_id, body)
        run_service.run_jobs(jobs)
    except Exception:  # noqa: BLE001 — rolled back: at the drain's end the hold is released instead
        log.exception("Graph integration hold could not end flow=%s", flow_id)
        if drained:                            # an ``_after`` inside the drain: the drain's own end follows
            _release_hold(flow_id)


def _release_hold(flow_id: str) -> None:
    """A hold whose end or drain failed (``go_on_command`` raised — ``root_binding_lost``, a dispatch error —, a Flow
    lock timeout, ...) never stays, else the running run opens nothing until a pause or a restart. In its own guard,
    after the failed one rolled back: a command's hold -> paused (open nodes keep their work, the Flow stays locked; a
    resume asks the waiting integrations again and goes on with the same command, refused as any command when it
    cannot), an idle run's hold -> idle (``error``), as its end would have left it. Never raises: failing again, the
    hold stays for the next drain or the server start."""
    from flowgate.flow.graph.engine.run import apply as run_apply, service as run_service
    from flowgate.flow.graph.run.execution import settle
    jobs: list = []

    def body() -> None:
        run = run_store.active_run(flow_id)
        if run is None or run["status"] != RUNNING:
            return
        kind = hold_of(run["run_id"])
        if kind is None:
            return
        ctx = run_apply.load_context(run, _project_of(flow_id), None, jobs)
        to, reason = (IDLE, settle.IDLE_ERROR) if kind == HOLD_IDLE else (run_store.PAUSED, None)
        if run_store.set_run_status(ctx.run_id, RUNNING, to, reason) != 1:
            raise AssertionError("integration hold release missed its run")
        ctx.run["idle_reason"] = reason
        run_apply.emit_run_status(ctx, RUNNING, to, HOLD_FAILED_CAUSE, kind)

    try:
        with_flow_guard(flow_id, body)
        run_service.run_jobs(jobs)
    except Exception:  # noqa: BLE001 — the hold stays; the next drain or the server start ends it
        log.exception("Graph integration hold could not be released flow=%s", flow_id)
