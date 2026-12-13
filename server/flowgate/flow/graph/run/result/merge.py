"""an approved code node is done only once its attempt's result is merged into the Flow's branch.

A card's approval (``review_approved``, the card approved as a whole, 0056) of a node whose active attempt worked in
a Git worktree is held back (``defer_done``, inside the approval's Flow guard): the node stays in review, its
attempt's ``integration_status`` becomes ``pending`` and the integration is requested after the commit (the step's
jobs). A gate, a node with no attempt, an attempt never prepared and a document-only attempt are done at once.
F172-27: so is a test card's attempt (``_test_card``): it runs a scenario and writes a report, it has no code result
to merge, so it never becomes ``pending`` and shows no merge row; its ended worktree is removed after the approval's
commit (``workspace.cleanup_ended``, the same D-1a-0 check). A test card's attempt approved before and still waiting
(``pending`` / ``failed`` / ``conflict``) is done by the Flow's drain with no merge (``_drop_test_merge``): its merge
session, if one is open, is aborted first as a Stop's is (``merge --abort`` under G, never ``reset --hard``), its
integration goes back to ``none`` (``test_card_no_merge``) and its held approval is applied; its own commits and files
stay in its tree / ref, which the cleanup keeps when it cannot prove them kept elsewhere. An ``integrating`` one (a
merge in flight under G) goes on to its end first.

F116-3 (lines): "the group branch / worktree" below is the branch of the attempt's line. An attempt whose workspace
record names a line branch (line N >= 2, ``execution.lines``) is merged into ``<Flow branch>_0N`` in that line's own
worktree; any other (line 1, prepared before F116-3) into the Flow branch in the group worktree, as before. The merge
queue is the line branch (line 1 keeps the order-free drain it had, ``lines.queue_key``): the drain takes the merges
of one line in attempt order, one at a time. An earlier merge of the
line that is not done -- whether it still waits after its turn in the pass or the pass does not ask it at all (a
conflict with or without a session, an integrating one, a failed one a pending-only drain leaves, one this drain
aborted) -- holds the later merges of that line, never another line's (``_unfinished``, ``_queue_of``). G
stays the group's lock and one open session per group stays (DB0007 I3); a ``graph_attempt_merge`` session of one
line's worktree does not hold a clean merge into another line (``_session_blocks``), and a conflict there waits for
the session as before. A conflict session of a line names its branch (``line_branch``), and the conflict screen works
in that line's worktree (``conflict._session_context``).

F116-4 (join card): a join card's attempt is integrated here too, its own way (``result.join``): opening the card
requests it (``pending`` / ``join``), the drain merges its incoming line branches into its own line's branch (--no-ff,
one line at a time under G), a conflict keeps the merge as the group's session with no automatic AI resolution (the
join stops; the screen resolves it), and its end makes the card done by ``join_merged`` (no approval, no result
document) and closes the merged lines.

Every integration of a Flow runs in that Flow's one drain (``retry``: in attempt order, one at a time), outside every
Flow guard and DB transaction (``integrate``):

(a) only while the run is running / paused / idle and the attempt active and ``pending`` — a stopping run starts
    none. An idle run (a person's approval on it) goes running first (``_wake``: the integration hold ``idle``), so
    the run is working, locked and may be stopped while its integration waits or runs. 0083 WP-3 rework (the earlier implementation
    revision): a person's approval whose propagation an idle run admits at once (``command.approval_wakes``) wakes the run
    in its own guard (``run_apply.apply_decision``, cause ``work_resumed``) before this, so no idle hold is taken and
    (e) opens the next cards with no further resume; the idle hold is left to the integrations no approval woke for
    (a step's, the next command's drain, the server start);
(b) the attempt's result commit (``result_commit.commit_result``, reused when it exists); v02gui.0015 T4: a result
    that changed its input is then checked (``result_verify.check``: the ``.py`` / ``.json`` files the attempt broke) —
    a failure leaves it ``failed`` (``verification_failed``) with nothing merged, whichever approval it had (a
    person's or the automatic one); a Stop then opens a new attempt;
(c) a result equal to its input (no source change) already in the group branch goes to (e) with no merge (the earlier implementation: a
    Join's merged input is not, and is merged as any result so the branch keeps it);
(d) ``integrating``, then the group's G (``commit._acquire_group_lock``, no wait) for one merge only: the result is
    merged into the group worktree with a merge commit (``branches.merge_no_ff``, --no-ff), so the result commit
    stays a parent on the group branch;
(e) once G is released, in one Flow guard: ``integrated_commit``, ``integrated``, the held approval applied (the
    node done, its attempt ended, the candidates recomputed and the free slots refilled — the earlier implementation / the earlier implementation); then, outside
    the guard, the ended attempt's worktree and branch are removed (``workspace.cleanup_ended``).

The integration hold (a run status event of the cause ``integration_hold``; it ends with ``integration_hold_end`` or
with the run leaving running): while a command's or an idle run's waiting integrations go first, a running run opens,
refills and dispatches nothing (``settle.settle_plan``) and a result's propagation waits as on a paused run
(``propagation_held``). The hold of an idle run ends once none of its integrations is pending / integrating: the run
goes idle again and the done's propagation waits for the next command. The hold of a step / full / resume
command (``hold_command``) ends once the drain has asked every waiting integration in attempt order: the command then
re-dispatches, drains what waits and opens its candidates from the state of that moment (``run_service.go_on_command``).

A conflict keeps the merge in flight as the group's conflict session (``conflict.open_tr_conflict_session``, kind
``graph_attempt_merge``, the group ``conflict``): the attempt is ``conflict``, its node stays in review and nothing
below it opens; other branches go on. One open session per group (DB0007 I3): another session open, or G busy, leaves
the integration ``pending`` (``session_busy`` / ``git_busy``) — no error.

Every session close of a group (a commit or abort on the screen, the TTL sweep, an orphan close, a finalize / branch
merge / group update session, a Stop) reaches ``session_closed`` through the one close notice of the session table
(``db_git.on_session_closed``), once the closing thread holds no Git lock and no transaction: the attempt of a
``graph_attempt_merge`` session goes on — its result in the group branch -> (e) with no second merge, else ``failed``
(``conflict_aborted``) — even when the session closed before its ``conflict`` was recorded; then the waiting
integrations are asked again (the aborted attempt not in that drain).

Git lock releases also retry pending integrations and deferred Stops, after the releasing thread's last lock and
current drain / Stop have ended. W/M releases cover their project; G releases cover their group. Failed integrations
are not explicitly requested by this trigger. Self-generated releases are coalesced to avoid recursive retry loops.

Retries (no scheduler, no thread): when a session closes, when another attempt's integration ends (the drain's next
pass), and on a step / full / resume command (before it opens anything), the ``pending`` / ``failed`` integrations
are asked again in attempt order. ``pending`` / ``integrating`` keep a running / paused run working; only
``conflict`` / ``failed`` left and nothing else working, the run is idle (``merge_conflict``). An integration takes
no execution slot.

Stop: no integration starts once the run is stopping; one ``integrating`` goes on to its end (done stays done)
and the Stop's idle (stopped) follows it. The run's ``graph_attempt_merge`` sessions are aborted first (the abort
under G, ``conflict.abort_tr_conflict``); while one stays open the Stop does nothing more and stays stopping (a
repeated Stop and the server start retry the abort). ``pending`` / ``failed`` attempts are invalidated and their nodes
pending as any other. Server start: an ``integrating`` attempt whose result is in the group branch is finished, any
other goes back to ``pending``.
"""
from __future__ import annotations

import contextlib
import logging
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Optional

from flowgate.workspace.document.repository import documents
from flowgate.workspace.project.repository import groups as db_groups
from flowgate.delivery.gate.repository import git_integration as db_git
from flowgate.delivery.report.repository import tr_commit_ledger
from flowgate.infra.db.connection import in_transaction
from flowgate.flow.graph.model.frontier import RunEvent, resolve
from flowgate.flow.graph.model.run_policies import policies_of
from flowgate.flow.graph.store import run_store
from flowgate.flow.graph.canvas.flow_guard import with_flow_guard
from flowgate.delivery.gate.merge import review as git
from flowgate.flow.graph.ports import graph_source_hooks as port
from flowgate.delivery.report.commit import commit as tr_commit_service
from flowgate.delivery.gate.merge.branches import catalog as branches
from flowgate.delivery.gate.merge import commit as git_commit, conflict
from flowgate.infra.git.locks import manager as lock_manager
from flowgate.infra.git.credentials import GitServiceError
from flowgate.flow.graph.run.execution import fencing, lines, workspace
from flowgate.flow.graph.run.result import commit as result_commit, verify as result_verify
from flowgate.delivery.report.reflection import record as reflection

log = logging.getLogger(__name__)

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
# F172-27: a test card's waiting merge dropped (``_drop_test_merge``): its integration goes back to ``none`` with this
# reason, and ``_finish`` tells it by this outcome (never recorded as a status).
TEST_CARD_NO_MERGE = "test_card_no_merge"
MERGE_SKIPPED = "merge_skipped"


def _status(row: Optional[dict]) -> str:
    return str((row or {}).get("integration_status") or NONE)


def needs_integration(row: dict) -> bool:
    """The attempt worked in its own Git worktree: its approval waits for the merge. Document-only and
    never-prepared attempts have nothing to merge."""
    record = workspace._mode(row)
    return bool(record and record.get("mode") == "worktree" and row.get("input_commit"))


def _test_card(ctx, key: str) -> bool:
    """F172-27: a test card (TS: scenario and test report, ``slots.is_test_card``) changes no source, so its attempt
    has nothing to merge even when it worked in a worktree: its approval is never held for a merge."""
    from flowgate.flow.card.documents import slots
    node = ctx.node_rows.get(key) or {}
    return slots.is_test_card(node.get("node_type"), node.get("doc_type"))


# ── reads (inside a guard or not) ─────────────────────────────────────────────

def _active(run_id: str, node_key: str) -> Optional[dict]:
    return run_store._one("SELECT attempt_id, integration_status, integration_reason FROM graph_node_attempts "
                          "WHERE run_id = ? AND node_key = ? AND status = 'active'", [run_id, node_key])


def integration_waiting(run_id: str, node_key: str) -> bool:
    """The node's card is approved and its merge is not done: the node stays in review."""
    return _status(_active(run_id, node_key)) in WAITING


def _any(run_id: str, statuses) -> bool:
    marks = ", ".join("?" for _ in statuses)
    return bool(run_store._one(
        f"SELECT 1 AS present FROM graph_node_attempts WHERE run_id = ? AND status = 'active' "
        f"AND integration_status IN ({marks}) LIMIT 1", [run_id, *statuses]))


def in_progress(run_id: str) -> bool:
    from flowgate.flow.card.merge import auto_resolve
    return _any(run_id, IN_PROGRESS) or auto_resolve.working(run_id)


def held(run_id: str) -> bool:
    return _any(run_id, HELD)


def waiting(run_id: str) -> bool:
    return _any(run_id, WAITING)


def integration_wire(attempt_id: Optional[str]) -> dict:
    row = run_store._one("SELECT run_id, node_key, integration_status, integration_reason FROM graph_node_attempts "
                         "WHERE attempt_id = ?", [attempt_id]) if attempt_id else None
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
            # F116-3: a session of another line's worktree does not hold this merge (``_session_blocks``)
            if key and key != row["node_key"] and _session_blocks_row(session, row):
                return str(key)
        other = run_store._one(
            "SELECT node_key FROM graph_node_attempts WHERE run_id = ? AND status = 'active' "
            "AND integration_status = 'integrating' AND node_key <> ? ORDER BY created_at, attempt_id LIMIT 1",
            [row["run_id"], row["node_key"]])
        return str(other["node_key"]) if other else None
    except Exception:  # noqa: BLE001
        log.warning("Graph integration could not tell what %s waits for", row.get("node_key"), exc_info=True)
        return None


def _session_blocks_row(session: dict, row: dict) -> bool:
    """``_session_blocks`` for the node run ``row`` (its active attempt's merge target); a target that cannot be read
    counts as held, as before F116-3."""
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
        "SELECT cause, reason FROM graph_run_events WHERE run_id = ? AND event_type = ? AND (cause IN (?, ?) "
        "OR (to_status <> 'running' AND COALESCE(from_status, '') <> to_status)) ORDER BY event_seq DESC LIMIT 1",
        [run_id, run_events.RUN_STATUS, HOLD_CAUSE, HOLD_END_CAUSE])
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
        "SELECT attempt_id, integration_reason FROM graph_node_attempts WHERE run_id = ? AND status = 'active' "
        "AND integration_status = 'conflict' ORDER BY created_at, attempt_id", [run_id])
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
                "UPDATE graph_node_attempts SET integration_status = ?, integration_reason = ? "
                "WHERE attempt_id = ? AND status = 'active' AND COALESCE(integration_status, 'none') = ?",
                [status, reason, attempt_id, before]) != 1:
            raise AssertionError("attempt integration changed while recording")
        _note(current, status, reason, **(extra or {}))
        return True
    return with_flow_guard(row["group_id"], body)


def defer_done(ctx, d) -> bool:
    """``run_apply.apply_decision``, inside the step's guard: an approval that may not make its node done yet holds
    the whole decision back (its propagation and openings follow the node's done). A first approval asks the Flow's
    drain after the commit; one already waiting just waits."""
    keys = [t.node for t in d.node_transitions if t.cause == "review_approved" and t.to_status == "done"]
    deferred = requested = False
    for key in keys:
        attempt_id = run_store.active_attempt_id(ctx.run_id, key)
        row = workspace.attempt(attempt_id) if attempt_id else None
        if not row or _status(row) == INTEGRATED or not needs_integration(row):
            continue
        if _test_card(ctx, key):
            if _status(row) == NONE:
                # F172-27: a test card has nothing to merge, its approval makes it done at once; its ended worktree
                # goes after the commit (the attempt ends in this decision; ``cleanup_ended`` checks it did)
                ctx.jobs.append(lambda a=attempt_id: workspace.cleanup_ended(a))
                continue
            # one approved before F172-27 still waits for a merge: the drain ends it with no merge (``_drop_test_merge``)
            deferred = requested = True
            continue
        deferred = True
        if _status(row) == NONE and run_store._affected(
                "UPDATE graph_node_attempts SET integration_status = 'pending', integration_reason = 'approved' "
                "WHERE attempt_id = ? AND status = 'active' AND COALESCE(integration_status, 'none') = 'none'",
                [attempt_id]) == 1:
            requested = True
    if requested:
        ctx.jobs.append(lambda flow_id=ctx.flow_id: request(flow_id))
    return deferred


def retry_integrations(ctx) -> bool:
    """``run_service._go_on``, inside a command's guard after its reconcile and before anything opens: the Flow's
    drain (pending and failed integrations) is asked after the commit. True when an integration waits (pending /
    integrating / failed): the command then holds (``hold_command``) until the drain has asked each of them. A failed
    one becomes pending only when the drain takes it (``_requeue``)."""
    if not _any(ctx.run_id, (PENDING, INTEGRATING, FAILED)):
        return False
    ctx.jobs.insert(0, lambda flow_id=ctx.flow_id: request(flow_id, failed=True))
    return True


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
    """(a): the run running / paused / idle (never stopping), the attempt active and pending; the earlier implementation: no Time Machine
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
                "UPDATE graph_node_attempts SET integration_status = 'integrating', integration_reason = NULL "
                "WHERE attempt_id = ? AND status = 'active' AND integration_status = 'pending'",
                [attempt_id]) != 1:
            return False
        _note(current, INTEGRATING, None)
        return True
    return with_flow_guard(flow_id, body)


def _join_card(row: Optional[dict]) -> bool:
    """F116-4: the attempt is a join card's (``join.is_join``); its merge, target and end are ``join``'s."""
    from flowgate.flow.graph.run.result import join as join_card
    return join_card.is_join(row)


def _group_root(row: dict) -> tuple[Optional[str], Optional[Path], Optional[str]]:
    """(project_id, the worktree the attempt's result is merged in, its branch) or Nones. F116-3: the attempt's line
    branch and worktree when its workspace record names one (``lines.merge_branch``), else the group worktree and
    branch (line 1, an attempt prepared before F116-3). A record naming another Flow's branch merges nowhere.
    F116-4: a join card's attempt merges its incoming lines into its own line's branch and worktree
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
    """F116-3: ``target_branch`` is the line branch (N >= 2) the attempt's workspace record names, not the group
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
    """One open session per group (DB0007 I3) stays; F116-3: a ``graph_attempt_merge`` session of another line's
    worktree does not hold a merge into this branch (each line merges in its own worktree). Any other session, or one
    whose target cannot be told, holds it as before."""
    if session is None:
        return False
    if db_git.session_kind(session) != SESSION_KIND:
        return True
    other = _session_target(session)
    return not other or not target_branch or other == target_branch


def _in_group(row: dict) -> bool:
    """(c) the earlier implementation: the result is already on the group branch (a run base or a predecessor's result). A Join's merged
    input is not: it is merged, else the ended attempt's branch removal would leave it unreferenced."""
    _project_id, root, _branch = _group_root(row)
    return root is not None and git._is_ancestor(root, row["result_commit"], "HEAD")


def _trailer(row: dict) -> str:
    return f"FlowGate-Attempt: {row['attempt_id']}\nFlowGate-Result: {row['result_commit']}"


# a confirm accepted with a publish job holds the group branch until its job pinned the
# snapshot - an integration then waits (``pending``, retried by the release of the job's G like any busy one), so a
# result integrated after the acceptance never enters that decision's snapshot; it is the next confirm's.
GATE_SNAPSHOT_RESERVED = "gate_snapshot_reserved"


def _gate_snapshot_reserved(flow_id: str) -> bool:
    from flowgate.delivery.gate.decisions import repository as gate_decisions
    return bool(gate_decisions.snapshot_reservations(flow_id))


# The merge session an ``integrating`` attempt opened in this process (its ``conflict`` not recorded yet): a close
# of exactly that session is the attempt's, however early it comes.
_opened: dict[str, int] = {}
_opened_lock = threading.Lock()
# (D2-b, S-D2-5): the session an ``integrate`` opened whose ``conflict`` it could not record (the attempt left
# ``integrating``; attempt -> (Flow, merge_id)), kept by that ``integrate`` itself before its drain lets the Flow go. A
# close of that session, whenever it comes and whoever takes it, is the attempt's (``_settle_closed``: a person's abort
# -> ``failed`` / ``conflict_aborted``, a commit -> (e)) - never a reason to merge it again, even when it closes while a
# recovery judges the attempt (``_closed_meanwhile``). Dropped at the attempt's next ``_begin`` and once a recovery
# took it.
_left_open: dict[str, tuple[str, int]] = {}


def _merge(row: dict, keep_session: bool = False, *, automatic: bool = False) -> tuple[str, object]:
    """(d) under G: ``(INTEGRATED, merge commit)``, ``(DEFERRED, files)``, ``(CONFLICT, merge_id)``, ``(PENDING,
    reason)`` or ``(FAILED, reason)``. The lock is held for this one merge only. the earlier change: a conflict is
    undone and deferred (no session, ``CONFLICT_DEFERRED``) unless ``keep_session`` (a person asked for its
    resolution, ``RESOLVE_REQUESTED``): only then is it kept as the group's session."""
    project_id, root, group_branch = _group_root(row)
    if root is None:
        return FAILED, "no_group_worktree"
    flow_id, result = row["group_id"], row["result_commit"]
    lock = git_commit._acquire_group_lock(project_id, flow_id, HOLDER, no_wait=True)
    if lock is None:
        return PENDING, "git_busy"
    try:
        if _session_blocks(git.db_git.get_open_session_by_group(flow_id), group_branch):
            return PENDING, "session_busy"
        if git.get_branch_merge_group_claim(flow_id) is not None:
            return PENDING, "git_busy"
        if _gate_snapshot_reserved(flow_id):
            return PENDING, GATE_SNAPSHOT_RESERVED
        line = _line_target(row, group_branch)
        if line and not root.is_dir():
            # F116-3: a line worktree the run's end let go comes back on its branch (G is held)
            try:
                lines.reattach(project_id, flow_id, group_branch)
            except port.GraphSourceError as exc:
                why = (getattr(exc, "details", None) or {}).get("reason")
                return FAILED, str(why or "line_worktree_unavailable")
        if not root.is_dir():
            return FAILED, "no_group_worktree"
        if branches.check_git_operation_in_progress(root):
            return PENDING, "session_busy"
        if git._is_ancestor(root, result, "HEAD"):
            return INTEGRATED, _merge_commit_of(root, result)     # already merged (a retried integration)
        if git._dirty(root, include_untracked=False):
            return FAILED, "group_worktree_dirty"
        _directory, _root, attempt_branch = workspace.location(row, project_id)
        # the result commit is merged by its SHA in either layout; a ref-layout attempt has no branch to name.
        attempt_ref = workspace.attempt_head(row, project_id)
        if attempt_ref:
            attempt_branch = attempt_ref
            subject = f"Merge attempt ref '{attempt_ref}' into {group_branch}"
        else:
            subject = f"Merge branch '{attempt_branch}' into {group_branch}"
        try:
            files = branches.merge_no_ff(root, result, subject + "\n\n" + _trailer(row),
                                         attempt_branch, group_branch)
        except GitServiceError as exc:
            return FAILED, exc.code
        if not files:
            head = git._rev_parse(root, "HEAD")
            if not head or not git._is_ancestor(root, result, head):
                return FAILED, "merge_verification_failed"
            return INTEGRATED, head
        if not keep_session:
            # undone at once — the group stays free for the other cards' merges. How each file
            # overlaps (both changed it / one side deleted it) is read first: the card's tab says it per file.
            kinds = conflict_kinds(root)
            proc = git._abort_merge(root)
            if proc.returncode != 0 or git._rev_parse(root, "MERGE_HEAD") is not None:
                return FAILED, "merge_abort_failed"          # the merge state stays: a person must clear it
            paths = sorted(files)
            return DEFERRED, {"files": paths, "file_kinds": {p: kinds.get(p, KIND_BOTH) for p in paths}}
        doc = documents.get_by_id((_node(row) or {}).get("result_doc_id")) or {}
        ledger = tr_commit_ledger.by_attempt(row["attempt_id"]) or {}
        session = conflict.open_tr_conflict_session(
            {"wt_path": root}, kind=SESSION_KIND, group_id=flow_id, ledger_row_id=int(ledger.get("id") or 0),
            doc_id=doc.get("doc_id") or "", doc_code=tr_commit_service.doc_code(doc) if doc else "",
            target_sha=result, original_sha=None, subject=subject, body=_trailer(row),
            extra_context={"attempt_id": row["attempt_id"], "node_key": row["node_key"], "run_id": row["run_id"],
                           "result_commit": result, "auto_resolve_requested": automatic,
                           # F116-3: the session's files live in the line worktree (``conflict._session_context``)
                           **({"line_branch": group_branch} if line else {})})
        if session is None:
            proc = git._abort_merge(root)
            if proc.returncode != 0 or git._rev_parse(root, "MERGE_HEAD") is not None:
                return FAILED, "merge_abort_failed"          # the merge state stays: a person must clear it
            return PENDING, "session_busy"
        with _opened_lock:
            _opened[row["attempt_id"]] = int(session["merge_id"])
        return CONFLICT, int(session["merge_id"])
    finally:
        git_commit._release_group_lock(lock)


def _merge_commit_of(root: Path, result: str) -> Optional[str]:
    """The first commit of the group branch that took ``result`` as a parent, else HEAD."""
    proc = git._run_git(["rev-list", "--reverse", "--ancestry-path", "--parents", f"{result}..HEAD"], cwd=root)
    for line in (proc.stdout or "").splitlines() if proc.returncode == 0 else []:
        shas = line.split()
        if result in shas[1:]:
            return shas[0]
    return git._rev_parse(root, "HEAD")


def _finish(attempt_id: str, integrated: Optional[str], expect, *, merge_skipped: bool = False) -> str:
    """(e) in one Flow guard: integrated, the held approval applied (done, the attempt ended, the run settled). A
    run holding for its integrations keeps the done's propagation waiting and opens nothing. F116-4: a join card's
    attempt ends its own way (``join.finish``: its next line, else done by ``join_merged``). F172-27
    (``merge_skipped``, a test card's waiting merge dropped with no merge in flight): the integration goes back to
    ``none`` (``TEST_CARD_NO_MERGE``, no merge commit) instead, only while the run may open (never on a stopping
    run: its Stop invalidates the attempt), and the outcome is ``MERGE_SKIPPED``."""
    from flowgate.flow.graph.engine.run import apply as run_apply, service as run_service
    row = workspace.attempt(attempt_id)
    if not row:
        return SKIPPED
    if merge_skipped:
        to_status, to_reason, done, integrated = NONE, TEST_CARD_NO_MERGE, MERGE_SKIPPED, None
    else:
        to_status, to_reason, done = INTEGRATED, None, INTEGRATED
    if _join_card(row) and not merge_skipped:
        from flowgate.flow.graph.run.result import join as join_card
        return join_card.finish(attempt_id, integrated, expect)
    if integrated:
        # F99-2: the card's merge commit (none when the result was already on the branch) is recorded before the
        # integration, the done and its propagation are stored below, so the card is never seen done without its
        # merge's reflection — or its unrecorded row / journal entry when the reflection failed. The merge commit
        # is already in the group branch, so it is recorded even when the finish below is skipped. Never raises.
        reflection.record_merge_commit(group_id=row["group_id"], node_key=row["node_key"], merge_sha=integrated,
                                       result_sha=row.get("result_commit"), attempt_id=attempt_id,
                                       doc_id=(_node(row) or {}).get("result_doc_id"))
    jobs: list = []

    def body() -> str:
        current = workspace.attempt(attempt_id)
        before = _status(current)
        if not current or current["status"] != "active" or before not in expect:
            return SKIPPED
        run = run_store.run_by_id(current["run_id"])
        # A merge in progress or kept as a session goes on to its end on a stopping run (done stays done); an
        # integration with no merge yet (pending) finishes only while the run may start one.
        allowed = fencing.OPENING if before == PENDING or merge_skipped else (*fencing.OPENING, STOPPING)
        if run is None or fencing._status(run["status"]) not in allowed:
            return SKIPPED
        if run_store._affected(
                "UPDATE graph_node_attempts SET integration_status = ?, integration_reason = ?, "
                "integrated_commit = ? WHERE attempt_id = ? AND status = 'active' "
                "AND COALESCE(integration_status, 'none') = ?",
                [to_status, to_reason, integrated, attempt_id, before]) != 1:
            raise AssertionError("attempt integration changed while finishing")
        _note(current, to_status, to_reason, **({} if merge_skipped else {"integrated_commit": integrated}))
        ctx = run_apply.load_context(run_store.run_by_id(current["run_id"]), workspace._project(current), None, jobs)
        node = _node(current)
        if node and node["status"] == "review" and node.get("result_doc_id") and not _completed(ctx, node):
            # (P1): integrated stays integrated; the node stays in review until its card is
            # complete (its instruction approved again, its review ended) — the reconciliation then makes it done once
            log.warning("Graph integration found the node not complete yet attempt=%s node=%s", attempt_id,
                        current["node_key"])
            run_apply.settle_run(ctx)
            return done
        if node and node["status"] == "review" and node.get("result_doc_id"):
            event = RunEvent("review_approved", current["node_key"], doc_id=node["result_doc_id"])
            d = resolve(ctx.revision, run_apply.read_run_state(ctx), event,
                        policies_of(run_store.policy_entries(ctx.run_id)))
            if not d.ignored:
                run_apply.apply_decision(ctx, d)
                return done
        log.warning("Graph integration found no approval to apply attempt=%s node=%s", attempt_id,
                    current["node_key"])
        run_apply.settle_run(ctx)
        return done
    outcome = with_flow_guard(row["group_id"], body)
    run_service.run_jobs(jobs)
    if outcome == done:
        workspace.cleanup_ended(attempt_id)          # only once the attempt ended (the approval applied)
    return outcome


def _completed(ctx, node: dict) -> bool:
    """(T-1): the held approval is applied only for the node's completion record (an existing
    run's approved result counts, ``card_completion_ports.completion_of``). the earlier change the earlier implementation rework
    (rej_01M6DQW6YF0SCQ5D P1): and only on the one completion condition every ``review_approved`` asks
    (``result_binder.completion_ready``), judged here in the same Flow guard right before the done — the card's required
    outputs (an instruction put back in review while the merge waited or its conflict was resolved holds the node) and no
    review of the result waiting; the merge itself is done (``merged``)."""
    from flowgate.flow.graph.engine.run import result_binder
    doc = documents.get_by_id(node["result_doc_id"])
    return doc is not None and result_binder.completion_ready(ctx, node["node_key"], doc, merged=True)


def _settle_closed(row: dict, expect) -> str:
    """The attempt's merge session is closed: its result in the group branch -> (e) with no second merge (the
    resolution's commit, or one made outside), else ``failed`` (``conflict_aborted``)."""
    _project_id, root, _branch = _group_root(row)
    result = row.get("result_commit")
    if root is not None and result and git._is_ancestor(root, result, "HEAD"):
        return _finish(row["attempt_id"], _merge_commit_of(root, result), expect)
    return FAILED if _set(row["attempt_id"], FAILED, "conflict_aborted", expect) else SKIPPED


def _drop_test_merge(attempt_id: str) -> str:
    """F172-27: a test card's attempt approved before F172-27 and still waiting for a merge it never needs is done with
    no merge. ``pending`` / ``failed`` and a conflict with no session (``conflict_deferred``) hold no merge in flight:
    the integration goes back to ``none`` and the held approval is applied (``_finish``, ``merge_skipped``). A conflict
    whose session is open has it aborted first as a Stop's is (its automatic resolution stopped, then
    ``conflict.abort_tr_conflict`` under G, no wait: ``merge --abort``, never ``reset --hard`` / ``git clean``); a
    session it cannot abort (G busy, the abort refused) stays open and the attempt waits for the next pass, and a
    person's commit that closed it first ends the attempt as that merge (``_settle_closed``). An ``integrating`` one
    (a merge in flight under G) is left to its end. The attempt's own commits and files stay on its ref / in its tree;
    its worktree is removed only by the D-1a-0 check (``workspace.cleanup_ended``). Returns ``MERGE_SKIPPED``,
    ``INTEGRATED`` (that commit) or ``SKIPPED``."""
    row = workspace.attempt(attempt_id)
    if not row or row["status"] != "active" or _join_card(row) or not workspace.test_card_attempt(row):
        return SKIPPED
    status = _status(row)
    if status not in (PENDING, CONFLICT, FAILED):
        return SKIPPED          # integrating: its merge under G goes on to its end; none / integrated: nothing waits
    if status == CONFLICT:
        merge_id = _merge_id(row)
        if _session_open(merge_id):
            from flowgate.flow.card.merge import auto_resolve
            try:
                auto_resolve.stop_by_person(merge_id)
                conflict.abort_tr_conflict(row["group_id"], merge_id, no_wait=True)
            except Exception:  # noqa: BLE001 — the session stays open; the next drain pass tries again
                log.warning("Graph test card merge session %s of attempt %s not aborted yet", merge_id, attempt_id,
                            exc_info=True)
            if _session_open(merge_id):
                return SKIPPED
        row = workspace.attempt(attempt_id)
        if not row or row["status"] != "active" or _status(row) != CONFLICT:
            return SKIPPED
        _project_id, root, _branch = _group_root(row)
        result = row.get("result_commit")
        if root is not None and result and git._is_ancestor(root, result, "HEAD"):
            return _settle_closed(row, (CONFLICT,))         # its session's commit won: merged, done as any merge
    return _finish(attempt_id, None, (status,), merge_skipped=True)


def _drop_test_merges(flow_id: str) -> bool:
    """F172-27, at each drain pass start (``retry``, the drain owner): every test card attempt of the run still waiting
    for a merge goes through ``_drop_test_merge``, in attempt order, before any merge is asked — so it never holds its
    line's later merges either. True when one ended (the pass repeats)."""
    run = run_store.active_run(flow_id)
    if run is None or fencing._status(run["status"]) not in fencing.OPENING:
        return False
    ended = False
    for r in run_store._all(
            "SELECT attempt_id FROM graph_node_attempts WHERE run_id = ? AND status = 'active' "
            "AND integration_status IN ('pending', 'conflict', 'failed') ORDER BY created_at, attempt_id",
            [run["run_id"]]):
        try:
            outcome = _drop_test_merge(r["attempt_id"])
        except Exception:  # noqa: BLE001 — it keeps waiting; the next pass tries again
            log.exception("Graph test card merge could not be dropped attempt=%s", r["attempt_id"])
            continue
        if outcome in (MERGE_SKIPPED, INTEGRATED):
            ended = True
            _after(r["attempt_id"])
    return ended


_local = threading.local()


@contextmanager
def defer_lock_retries():
    """Finish the current drain / Stop before consuming its own lock release notices."""
    _local.retry_depth = getattr(_local, "retry_depth", 0) + 1
    try:
        yield
    finally:
        _local.retry_depth -= 1
        _dispatch()


def _quiet() -> bool:
    """A Stop's own abort (``abort_for_stop``): the Stop goes on by itself, the session's end does not call it."""
    return bool(getattr(_local, "quiet", False))


def _after(attempt_id: str) -> None:
    """After an integration's end: a Stop waiting for it goes on; a hold may end; any other run is judged again."""
    from flowgate.flow.graph.run.execution import service as execution
    from flowgate.flow.graph.run import stop
    row = workspace.attempt(attempt_id)
    run = run_store.run_by_id(row["run_id"]) if row else None
    if run is None:
        return
    if run["status"] == STOPPING:
        if not _quiet():
            stop.advance(run["group_id"], run["run_id"])
        return
    _end_hold(run["group_id"], drained=False)
    execution.settle(run["group_id"])


def integrate(attempt_id: str) -> str:
    """(a)~(e) for one pending integration, inside the Flow's drain. Returns its outcome (``integrated`` /
    ``pending`` / ``conflict`` / ``failed`` / ``skipped``). Outside every Flow guard and DB transaction."""
    _wake(attempt_id)
    if not _runnable(attempt_id):
        return SKIPPED
    row = workspace.attempt(attempt_id)
    if _join_card(row):
        # F116-4: a join card's merge is its incoming lines into its own line (``join.integrate``), never a result
        from flowgate.flow.graph.run.result import join as join_card
        status = join_card.integrate(attempt_id)
        _after(attempt_id)
        return status
    node = _node(row)
    if not node or node["status"] != "review" or not node.get("result_doc_id"):
        return SKIPPED
    try:
        outcome = result_commit.commit_result(attempt_id, node["result_doc_id"])             # (b)
    except port.GraphAttemptInactive as exc:
        why = (exc.details or {}).get("reason")
        if why == "document_attempt_mismatch":
            _set(attempt_id, FAILED, "result_commit:" + why, (PENDING,))
            _after(attempt_id)
            return FAILED
        return SKIPPED
    if outcome.get("skipped_reason") == "document_only":
        status = _finish(attempt_id, None, (PENDING,))
    elif not outcome.get("result_commit"):
        reason = str(outcome.get("skipped_reason") or "commit_failed")
        status = PENDING if reason == "git_busy" else FAILED
        _set(attempt_id, status, "result_commit:" + reason, (PENDING,))
    else:
        row = workspace.attempt(attempt_id)
        if row["result_commit"] == row["input_commit"] and _in_group(row):
            status = _finish(attempt_id, row["result_commit"], (PENDING,))                  # (c)
        elif (refused := _verification_refused(row)) is not None:                          # v02gui.0015 T4
            status = refused
        elif not _begin(attempt_id, row["group_id"]):
            return SKIPPED
        else:
            automatic = row.get("integration_reason") != RESOLVE_REQUESTED
            keep_session = True  # card conflicts now keep a session for bounded automatic resolution
            with _opened_lock:
                _left_open.pop(attempt_id, None)                # a new integration: no earlier session is its
            recorded = False
            try:
                status, value = _merge(workspace.attempt(attempt_id), keep_session, automatic=automatic)         # (d)
            except Exception as exc:  # noqa: BLE001 — the merge ends as failed, never stays integrating
                log.exception("Graph attempt merge failed attempt=%s", attempt_id)
                status, value = FAILED, type(exc).__name__
            try:
                if status == INTEGRATED:
                    status = _finish(attempt_id, value, (INTEGRATING,))                     # (e)
                elif status == CONFLICT:
                    _set(attempt_id, CONFLICT, SESSION_REASON + str(value), (INTEGRATING,))
                    recorded = True
                    if automatic and _session_open(int(value)):
                        from flowgate.flow.card.merge import auto_resolve
                        auto_resolve.start(workspace.attempt(attempt_id), int(value))
                    # A session closed before its conflict was recorded: its close found the attempt integrating
                    # (``session_closed``); one closed in between is settled here. Never lost, never twice.
                    current = workspace.attempt(attempt_id)
                    if _status(current) == CONFLICT and _merge_id(current) == int(value) and \
                            not _session_open(int(value)):
                        _settle_closed(current, (CONFLICT,))
                elif status == DEFERRED:
                    status = CONFLICT if _set(attempt_id, CONFLICT, CONFLICT_DEFERRED, (INTEGRATING,),
                                              dict(value)) else SKIPPED
                else:
                    _set(attempt_id, status, str(value), (INTEGRATING,))
            finally:
                with _opened_lock:
                    merge_id = _opened.pop(attempt_id, None)
                    if merge_id is not None and not recorded:      # its conflict's record raised: the session stays its
                        _left_open[attempt_id] = (row["group_id"], merge_id)
    _after(attempt_id)
    return status


def _verification_refused(row: dict) -> Optional[str]:
    """v02gui.0015 T4 (NR), after (b): the result commit's syntax check (``result_verify.check``) before any
    merge. A failure: ``failed`` / ``verification_failed`` (the failed files on the run event) and None merged — the
    outcome (``failed``, or ``skipped`` when the attempt moved meanwhile). None: the integration goes on (passed, or
    the commits unreadable or the check itself raising — never a reason to block). A requeued integration (the next
    command) is checked again; the result commit stays, so only a new attempt (a Stop, then a run) carries a new
    result."""
    try:
        _project_id, root, _branch = _group_root(row)
        verdict = result_verify.check(root, row.get("input_commit"), row.get("result_commit"))
    except Exception:  # noqa: BLE001 — the check never stops an integration by raising
        log.exception("Graph result verification raised attempt=%s", row["attempt_id"])
        return None
    if verdict["status"] == result_verify.UNAVAILABLE:
        log.warning("Graph result verification could not read the result attempt=%s", row["attempt_id"])
        return None
    if verdict["status"] != result_verify.FAILED:
        return None
    log.warning("Graph result verification failed attempt=%s files=%s", row["attempt_id"],
                [f["path"] for f in verdict["failures"]])
    recorded = _set(row["attempt_id"], FAILED, result_verify.REASON, (PENDING,), {"verification": verdict})
    return FAILED if recorded else SKIPPED


# how a conflicting file overlaps, as the card's tab says it. The group branch is ``ours``
# (HEAD, the latest code) and the card's result ``theirs`` (MERGE_HEAD).
KIND_BOTH, KIND_DELETED_LATEST, KIND_DELETED_CARD = "both", "deleted_latest", "deleted_card"
_KIND_OF_XY = {"DU": KIND_DELETED_LATEST, "UD": KIND_DELETED_CARD}


def conflict_kinds(root) -> dict[str, str]:
    """The unmerged paths of the merge in progress in ``root`` -> their kind (``KIND_*``). {} when unreadable."""
    try:
        proc = git._run_git(["status", "--porcelain=v1", "--untracked-files=no"], cwd=root)
    except Exception:  # noqa: BLE001 — a label only
        return {}
    if proc.returncode != 0:
        return {}
    out = proc.stdout.decode("utf-8", "replace") if isinstance(proc.stdout, bytes) else (proc.stdout or "")
    kinds: dict[str, str] = {}
    for line in out.splitlines():
        xy, path = line[:2], line[3:].strip().strip('"')
        if path and xy in ("DD", "AU", "UD", "UA", "DU", "AA", "UU"):
            kinds[path] = _KIND_OF_XY.get(xy, KIND_BOTH)
    return kinds


def deferred_conflict(attempt_id: str) -> tuple[list[str], dict[str, str]]:
    """the overlapping files of the attempt's latest deferred conflict (its run event) and
    their kinds, or ([], {})."""
    row = workspace.attempt(attempt_id) if attempt_id else None
    if not row:
        return [], {}
    import json
    for event in run_store._all(
            "SELECT payload_json FROM graph_run_events WHERE run_id = ? AND cause = ? AND reason = ? "
            "ORDER BY event_seq DESC LIMIT 50", [row["run_id"], CAUSE, CONFLICT]):
        try:
            payload = json.loads(event.get("payload_json") or "{}")
        except (TypeError, ValueError):
            continue
        if payload.get("attempt_id") == attempt_id and payload.get("integration_reason") == CONFLICT_DEFERRED:
            kinds = payload.get("file_kinds") if isinstance(payload.get("file_kinds"), dict) else {}
            return [str(p) for p in payload.get("files") or []], {str(k): str(v) for k, v in kinds.items()}
    return [], {}


def deferred_files(attempt_id: str) -> list[str]:
    """the overlapping files of the attempt's latest deferred conflict (its run event), or."""
    return deferred_conflict(attempt_id)[0]


def request_resolution(attempt_id: str) -> str:
    """a person's choice on a card whose conflict waits with no session (``conflict_deferred``):
    the attempt goes ``pending`` (``RESOLVE_REQUESTED``) and the Flow's drain merges it again, now keeping a conflict
    as the group's session (the resolution then goes as before). Returns the attempt's integration status after the
    drain: ``conflict`` (its session open), ``integrated`` (it merged cleanly meanwhile), ``pending`` (the group busy,
    or a drain of another thread takes it), anything else as it is."""
    row = workspace.attempt(attempt_id)
    if not row or row.get("integration_reason") != CONFLICT_DEFERRED:
        return _status(row)
    if _set(attempt_id, PENDING, RESOLVE_REQUESTED, (CONFLICT,)):
        request(row["group_id"])
    return _status(workspace.attempt(attempt_id))


def request(flow_id: str, failed: bool = False) -> None:
    """A post-commit job (an approval's, a command's): the Flow's drain. Never raises (the approval stands)."""
    try:
        retry(flow_id, failed=failed)
    except Exception:  # noqa: BLE001
        log.exception("Graph attempt integration failed flow=%s", flow_id)


# ── the drain and the hold's end ──────────────────────────────────────────────

_drain_lock = threading.Lock()
_draining: set[str] = set()
_again: dict[str, bool] = {}                     # flow -> one more pass asked (failed integrations too)
_skips: dict[str, set] = {}                      # flow -> attempts aborted by a close this drain took


def _waiting(flow_id: str, skip, statuses) -> list[str]:
    run = run_store.active_run(flow_id)
    if run is None or fencing._status(run["status"]) not in fencing.OPENING:
        return []
    marks = ", ".join("?" for _ in statuses)
    return [r["attempt_id"] for r in run_store._all(
        f"SELECT attempt_id FROM graph_node_attempts WHERE run_id = ? AND status = 'active' "
        f"AND integration_status IN ({marks}) ORDER BY created_at, attempt_id", [run["run_id"], *statuses])
        if r["attempt_id"] not in skip]


def _closed_conflicts(flow_id: str) -> set[str]:
    """``conflict`` attempts whose session closed with no notice taken (a close before a restart, a lost notice):
    settled as ``session_closed`` would. Returns the aborted ones (not asked again in this drain)."""
    run = run_store.active_run(flow_id)
    aborted: set[str] = set()
    if run is None:
        return aborted
    for r in run_store._all("SELECT attempt_id FROM graph_node_attempts WHERE run_id = ? AND status = 'active' "
                            "AND integration_status = 'conflict' ORDER BY created_at, attempt_id", [run["run_id"]]):
        row = workspace.attempt(r["attempt_id"])
        if row and row.get("integration_reason") != CONFLICT_DEFERRED and not _session_open(_merge_id(row)):
            outcome = _settle_closed(row, (CONFLICT,))
            if outcome == FAILED:
                aborted.add(row["attempt_id"])
            if outcome in (FAILED, INTEGRATED):
                _after(row["attempt_id"])
    return aborted


def _queue_of(attempt_id: str):
    """F116-3: the merge queue of an attempt -- its line (``lines.queue_key``). The drain takes each queue in attempt
    order and one merge at a time; an earlier merge of the line that is not done holds the later merges of its line,
    never another line's (``_unfinished``)."""
    row = workspace.attempt(attempt_id)
    return lines.queue_key(attempt_id, workspace._mode(row) if row else None)


def _unfinished(flow_id: str) -> list[str]:
    """F116-3: every approved attempt of the run whose merge is not done (``WAITING``: pending, integrating, conflict,
    failed), in attempt order -- the order a line's merges keep. One the pass does not ask (a conflict with or without
    a session, an integrating one, a failed one of a pending-only drain, one this drain aborted) still holds the later
    merges of its line."""
    return _waiting(flow_id, (), WAITING)


def _requeue(attempt_id: str) -> bool:
    return _status(workspace.attempt(attempt_id)) == PENDING or _set(attempt_id, PENDING, "retry", (FAILED,))


@defer_lock_retries()
def retry(flow_id: str, skip=(), *, failed: bool = True) -> None:
    """The Flow's drain: its pending / failed integrations (``failed=False``: pending only), in attempt order, one
    at a time. A retry asked while one runs in this process is taken by it (one more pass); a pass repeats while an
    integration succeeded (another attempt's integration ended). The attempts aborted by a session close this drain
    took (``skip``) are not merged again before the drain ends. When it ends, a hold that waited for it ends
    (``_end_hold``). F116-3: the merges of one line keep attempt order -- a merge is asked only once every earlier
    merge of its line is done; an earlier one not done (asked in the pass or not) holds it, never another line."""
    with _drain_lock:
        _skips.setdefault(flow_id, set()).update(skip)
        if flow_id in _draining:
            _again[flow_id] = _again.get(flow_id, False) or failed
            return
        _draining.add(flow_id)
    try:
        while True:
            with _drain_lock:
                _again.pop(flow_id, None)
            reclaim_integrating(flow_id, drain_owner=True)     # (D2): the integrating ones a failure left
            aborted = _closed_conflicts(flow_id)
            progressed = _drop_test_merges(flow_id)          # F172-27: a test card's waiting merge, never merged
            with _drain_lock:
                _skips[flow_id] |= aborted
                skip = set(_skips[flow_id])
            asked = set(_waiting(flow_id, skip, (PENDING, FAILED) if failed else (PENDING,)))
            held_queues: set = set()
            for attempt_id in _unfinished(flow_id):
                queue = _queue_of(attempt_id)
                if queue in held_queues:
                    continue                     # F116-3: an earlier merge of its line is not done
                if attempt_id not in asked:
                    held_queues.add(queue)       # not asked in this pass, not done: its line waits behind it
                    continue
                if _requeue(attempt_id) and integrate(attempt_id) == INTEGRATED:
                    progressed = True
                elif _status(workspace.attempt(attempt_id)) in WAITING:
                    held_queues.add(queue)
            with _drain_lock:
                more = _again.get(flow_id)
                if not progressed and more is None:
                    _draining.discard(flow_id)
                    _skips.pop(flow_id, None)
                    break
            failed = True if more is None else (failed or more)
    except BaseException as exc:
        with _drain_lock:
            _draining.discard(flow_id)
            _again.pop(flow_id, None)
            _skips.pop(flow_id, None)
        if isinstance(exc, Exception):
            _release_hold(flow_id)             # the drain failed (a Flow lock timeout, ...): no hold stays
        raise
    _end_hold(flow_id, drained=True)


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


# ── the session close notice ──────────────────────────────────────────────────

def _groups_of(session: Optional[dict]) -> list[str]:
    """The Flows a closed session kept busy: its group, or the target group a branch merge claimed."""
    if not session:
        return []
    groups = [session.get("group_id")]
    if db_git.is_branch_merge_session(session):
        from flowgate.delivery.gate.merge.branches import merge as branch_merge
        from flowgate.delivery.gate.merge.finalize import target as merge_target
        context = db_git.session_context(session)
        groups += [(context.get(merge_target.TARGET_RECORD_KEY) or {}).get("target_group_id"),
                   (context.get(branch_merge.BRANCH_MERGE_KEY) or {}).get("target_group_id")]
    return [g for g in dict.fromkeys(groups) if g]


def on_session_closed(merge_id: int, _status_: str) -> None:
    """``db_git.close_session``'s notice (every close: a commit, an abort, the TTL sweep, an orphan close, a
    finalize / branch merge / group update end). Taken at once when the closing thread holds no Git lock and no
    transaction, else when that thread releases its last Git lock (a close inside a transaction waits for it too, never
    for the commit: a Flow guard's lock is still held there). A notice never taken is made up by the next drain of the
    Flow (``_closed_conflicts``). Never raises."""
    try:
        groups = _groups_of(db_git.get_session(merge_id))
    except Exception:  # noqa: BLE001
        log.warning("Graph integration could not read closed session %s", merge_id, exc_info=True)
        return
    if not groups:
        return
    queue = _local.__dict__.setdefault("closed", [])
    queue.extend((g, int(merge_id)) for g in groups)
    _dispatch()


def on_lock_released(held) -> None:
    """Reuse the post-release dispatch for pending integrations and deferred Stops."""
    if held.domain in ("G", "W", "M"):
        scopes = _local.__dict__.setdefault("released", set())
        scopes.add((held.project_id, held.group_id if held.domain == "G" else None))
    _dispatch()


def _retry_released(project_id: str, group_id: Optional[str], seen: set[str]) -> None:
    from flowgate.flow.graph.run import stop
    if not run_store.available():
        return
    sql = ("SELECT run_id, group_id, status FROM graph_runs WHERE "
           "(status = 'stopping' OR (status IN ('running', 'paused', 'idle') AND EXISTS "
           "(SELECT 1 FROM graph_node_attempts a WHERE a.run_id = graph_runs.run_id "
           "AND a.status = 'active' AND a.integration_status IN ('pending', 'integrating'))))")
    args = []
    if group_id:
        sql += " AND group_id = ?"
        args.append(group_id)
    runs = run_store._all(sql, args)
    # Q3: a lost close notice must not require a server restart.
    # Keep open sessions untouched; only the existing drain settles closed conflicts.
    conflict_sql = ("SELECT r.run_id, r.group_id, r.status, a.integration_reason "
                    "FROM graph_runs r JOIN graph_node_attempts a ON a.run_id = r.run_id "
                    "WHERE r.status IN ('running', 'paused', 'idle') AND a.status = 'active' "
                    "AND a.integration_status = 'conflict'")
    for run in run_store._all(conflict_sql + (" AND r.group_id = ?" if group_id else ""), args):
        if run.get("integration_reason") != CONFLICT_DEFERRED and not _session_open(_merge_id(run)):
            runs.append(run)
    # (D3 ⓓ): a running run left holding (its hold's end and release both failed) with no pending /
    # integrating attempt — the server start's choice (``recover``): its drain ends the hold (a command's hold asks the
    # failed ones again, as its command's drain does).
    hold_sql = "SELECT run_id, group_id, status FROM graph_runs WHERE status = 'running'"
    for run in run_store._all(hold_sql + (" AND group_id = ?" if group_id else ""), args):
        kind = hold_of(run["run_id"])
        if kind is not None:
            runs.append({**run, "hold": kind})
    for run in runs:
        flow_id = run["group_id"]
        if flow_id in seen or _project_of(flow_id) != project_id:
            continue
        seen.add(flow_id)
        try:
            if run["status"] == STOPPING:
                stop.advance(flow_id, run["run_id"])
            else:
                request(flow_id, failed=run.get("hold") not in (None, HOLD_IDLE))
        except Exception:  # noqa: BLE001 — a release must not fail its original operation
            log.exception("Graph retry after Git lock release failed flow=%s", flow_id)


def _dispatch() -> None:
    if getattr(_local, "dispatching", False) or getattr(_local, "retry_depth", 0) or in_transaction():
        return
    if lock_manager.current_thread_holds_locks():
        return
    queue = _local.__dict__.setdefault("closed", [])
    scopes = _local.__dict__.setdefault("released", set())
    seen: set[str] = set()
    line_seen: set[str] = set()
    _local.dispatching = True
    try:
        while queue or scopes:
            while queue:
                group_id, merge_id = queue.pop(0)
                try:
                    session_closed(group_id, merge_id)
                except Exception:  # noqa: BLE001
                    log.exception("Graph integration after session %s failed for %s", merge_id, group_id)
            if scopes:
                project_id, group_id = scopes.pop()
                try:
                    # A retry may release G/W/M even if Git fails. Retry each Flow only
                    # once per dispatch so these self-generated notices cannot spin.
                    _retry_released(project_id, group_id, seen)
                except Exception:  # noqa: BLE001
                    log.exception("Graph retry could not read released scope %s/%s", project_id, group_id)
                # F116-3: a run's end that found G / M busy settles its lines now (each Flow once per dispatch)
                lines.after_release(project_id, group_id, line_seen)
    finally:
        _local.dispatching = False


_installed = False


def install() -> None:
    """Once, from the composition root (``execution.register``)."""
    global _installed
    if _installed:
        return
    _installed = True
    db_git.on_session_closed(on_session_closed)
    lock_manager.on_released(on_lock_released)


def session_closed(group_id: str, merge_id: int) -> None:
    """A group's session closed: the attempt of a ``graph_attempt_merge`` session goes on — committed (its result in
    the group branch) -> (e), else ``failed`` (``conflict_aborted``) — whether its ``conflict`` was recorded yet or
    not (the session it opened while ``integrating``); then the waiting integrations are asked again, the aborted
    attempt not in this drain."""
    session = db_git.get_session(merge_id)
    skip: set[str] = set()
    if session is not None and session.get("status") != "open" and db_git.session_kind(session) == SESSION_KIND \
            and session.get("group_id") == group_id:
        context = db_git.session_context(session)
        attempt_id = context.get("attempt_id")
        row = workspace.attempt(attempt_id) if attempt_id else None
        with _opened_lock:
            opened = _opened.get(attempt_id) if attempt_id else None
            left = _left_open.get(attempt_id) if attempt_id else None
        if row and row["status"] == "active" and row.get("result_commit") == context.get("result_commit") and (
                (_status(row) == CONFLICT and _merge_id(row) == int(merge_id))
                or (_status(row) == INTEGRATING and opened == int(merge_id))):
            if _settle_closed(row, (INTEGRATING, CONFLICT)) == FAILED:
                skip.add(attempt_id)
            _after(attempt_id)
        elif row and row["status"] == "active" and _status(row) == INTEGRATING and opened is None and \
                left == (group_id, int(merge_id)):
            # (D2-b, S-D2-5): the session an integration opened and left ``integrating`` (its conflict's
            # record raised, ``_left_open``) closed — a person's abort / commit. Its end, judged as the drain owner (no
            # ``integrate`` of the Flow holds the attempt). A drain owning the Flow meanwhile (the failed one not out
            # yet, another pass) leaves it: ``_left_open`` keeps the close's meaning past that drain (even a failed
            # one's cleanup), and the next recovery (``reclaim_integrating``: the drain's pass start, a Stop) settles it
            # the same way — never ``_recover_one``'s ``pending`` and a second merge (the abort lost).
            settled: dict = {}

            def orphan() -> None:
                current = workspace.attempt(attempt_id)
                with _opened_lock:
                    busy = attempt_id in _opened or _left_open.get(attempt_id) != (group_id, int(merge_id))
                if busy or not current or current["status"] != "active" or _status(current) != INTEGRATING or \
                        current.get("result_commit") != context.get("result_commit") or \
                        db_git.get_open_session_by_group(group_id) is not None:
                    return
                settled["outcome"] = _settle_closed(current, (INTEGRATING,))
                with _opened_lock:
                    _left_open.pop(attempt_id, None)
                if settled["outcome"] == FAILED:
                    with _drain_lock:
                        _skips.setdefault(group_id, set()).add(attempt_id)

            _as_drain_owner(group_id, orphan)
            if "outcome" in settled:
                if settled["outcome"] == FAILED:
                    skip.add(attempt_id)
                _after(attempt_id)
    retry(group_id, skip)


# ── Stop and the server start ─────────────────────────────────────────────────

def abort_for_stop(flow_id: str, run_id: str) -> list[str]:
    """Stop, outside every guard: the run's open ``graph_attempt_merge`` sessions are aborted (the abort under G,
    which checks the session is still open and its merge the one in flight); their attempts fail and the Stop then
    invalidates them and returns their nodes to pending. A session a person committed first finishes its attempt
    (done stays done). Returns the attempts whose session is still open (lock busy, Git failed): the Stop does
    nothing more and stays stopping until a repeated Stop or the server start aborts them."""
    left: list[str] = []
    _local.quiet = True
    try:
        for r in run_store._all("SELECT attempt_id FROM graph_node_attempts WHERE run_id = ? AND status = 'active' "
                                "AND integration_status = 'conflict' ORDER BY created_at, attempt_id", [run_id]):
            row = workspace.attempt(r["attempt_id"])
            merge_id = _merge_id(row) if row else None
            if _session_open(merge_id):
                try:
                    conflict.abort_tr_conflict(flow_id, merge_id)
                except Exception:  # noqa: BLE001 — the session stays; the Stop stays stopping and retries
                    log.warning("Graph stop could not abort the merge session %s of attempt %s", merge_id,
                                r["attempt_id"], exc_info=True)
            if _session_open(merge_id):
                left.append(r["attempt_id"])
                continue
            row = workspace.attempt(r["attempt_id"])
            if row and _status(row) == CONFLICT:
                _settle_closed(row, (CONFLICT,))
    finally:
        _local.quiet = False
    return left


def integrating(run_id: str) -> list[dict]:
    """The run's attempts whose merge is in progress: a Stop leaves them to their end."""
    return run_store._all("SELECT attempt_id, node_key FROM graph_node_attempts WHERE run_id = ? "
                          "AND status = 'active' AND integration_status = 'integrating'", [run_id])


def _recover_one(row: dict) -> None:
    project_id, root, _branch = _group_root(row)
    open_session = git.db_git.get_open_session_by_group(row["group_id"])
    if open_session is not None and db_git.session_kind(open_session) == SESSION_KIND and \
            db_git.session_context(open_session).get("attempt_id") == row["attempt_id"]:
        _set(row["attempt_id"], CONFLICT, SESSION_REASON + str(open_session["merge_id"]), (INTEGRATING,))
        return
    result = row.get("result_commit")
    if root is not None and result and git._is_ancestor(root, result, "HEAD"):
        _finish(row["attempt_id"], _merge_commit_of(root, result), (INTEGRATING,))
        return
    if root is not None and result and open_session is None and git._rev_parse(root, "MERGE_HEAD") == result:
        # The merge was left in flight with no session: it is undone before the integration is asked again.
        lock = git_commit._acquire_group_lock(project_id, row["group_id"], HOLDER, no_wait=True)
        if lock is None:
            return                                   # stays integrating: the next start recovers it
        try:
            proc = git._abort_merge(root)
            if proc.returncode != 0 or git._rev_parse(root, "MERGE_HEAD") is not None:
                log.warning("Graph integration recovery could not undo the merge of %s", row["attempt_id"])
                return                               # stays integrating: the next start recovers it
        finally:
            git_commit._release_group_lock(lock)
    _set(row["attempt_id"], PENDING, "recovered", (INTEGRATING,))


def _as_drain_owner(flow_id: str, body) -> bool:
    """``body`` run as the Flow's drain owner (``_draining``), so no ``integrate`` of the Flow starts or runs
    meanwhile in this process; False (``body`` not run) when a drain owns the Flow already. A drain asked meanwhile
    (``retry`` found the Flow owned and left ``_again`` / ``_skips``) runs right after, as it would have. Single process
    (``FLOWGATE_WORKERS`` = 1, SSE): the ownership is this process's."""
    with _drain_lock:
        if flow_id in _draining:
            return False
        _draining.add(flow_id)
    try:
        body()
    finally:
        with _drain_lock:
            _draining.discard(flow_id)
            again = _again.pop(flow_id, None)
            skips = _skips.pop(flow_id, set())
        if again is not None:
            try:
                retry(flow_id, skips, failed=again)
            except Exception:  # noqa: BLE001
                log.exception("Graph attempt integration failed flow=%s", flow_id)
    return True


def _closed_meanwhile(flow_id: str, attempt_id: str, merge_id: int) -> None:
    """(S-D2-5, the earlier implementation review): the recovery read the attempt's own session (``_left_open``) open and
    let ``_recover_one`` judge it, and that session closed in between - a person's abort / commit whose notice found
    the Flow owned and left the close to this recovery. The close stays the attempt's (``_settle_closed``, as
    ``session_closed`` would have judged it) before the pass retries anything: ``_recover_one``'s ``pending``
    (``recovered``: it found no session) or its ``conflict`` of the closed session never merges the result again."""
    if _session_open(merge_id):
        return
    current = workspace.attempt(attempt_id)
    if not current or current["status"] != "active":
        return
    status = _status(current)
    if status == PENDING and current.get("integration_reason") == "recovered":
        outcome = _settle_closed(current, (PENDING,))
    elif status == CONFLICT and _merge_id(current) == int(merge_id):
        outcome = _settle_closed(current, (CONFLICT,))
    else:
        return
    if outcome == FAILED:
        with _drain_lock:
            _skips.setdefault(flow_id, set()).add(attempt_id)


def reclaim_integrating(flow_id: str, *, drain_owner: bool = False) -> None:
    """(D2): the runtime recovery of an ``integrating`` attempt no ``integrate`` holds any more (its end —
    ``_finish`` / ``_set`` — raised: a Flow lock timeout, ...), by the server start's own rule (``_recover_one``: its
    open session -> ``conflict``, its result in the group branch -> (e) with no second merge, its merge left in flight
    -> undone under G, else ``pending`` again). Called at each drain pass start (``retry``, ``drain_owner``: the
    calling thread owns the Flow's drain and has not started this pass's ``integrate``) and at a Stop's ``advance``
    (outside the drain: only when no drain owns the Flow, and owning it meanwhile). An attempt whose session an
    ``integrate`` just opened (``_opened``) is never taken. Ownership is per process: the deployment runs one worker
    (``FLOWGATE_WORKERS`` = 1, ``config.py``; SSE is in-process). Never raises: a failed recovery is logged and left to
    the next trigger (the drain / Stop / server start). An attempt whose own session (``_left_open``) closed is that
    close's (``_settle_closed``, as ``session_closed`` would have judged it — its notice may have found the Flow owned),
    also when it closes while ``_recover_one`` judges the attempt (``_closed_meanwhile``)."""
    def body() -> None:
        try:
            rows = run_store._all(
                "SELECT a.attempt_id FROM graph_node_attempts a JOIN graph_runs g ON g.run_id = a.run_id "
                "WHERE g.group_id = ? AND a.status = 'active' AND a.integration_status = 'integrating' "
                "ORDER BY a.created_at, a.attempt_id", [flow_id])
        except Exception:  # noqa: BLE001
            log.exception("Graph integration reclaim failed flow=%s", flow_id)
            return
        ids = {r["attempt_id"] for r in rows}
        with _opened_lock:                     # the Flow's attempts no longer integrating keep nothing
            for gone in [a for a, (f, _m) in _left_open.items() if f == flow_id and a not in ids]:
                del _left_open[gone]
        for r in rows:
            attempt_id = r["attempt_id"]
            with _opened_lock:
                if attempt_id in _opened:
                    continue
                left = _left_open.get(attempt_id)
            try:
                row = workspace.attempt(attempt_id)
                if not row or row["status"] != "active" or _status(row) != INTEGRATING:
                    continue
                if left is not None and not _session_open(left[1]):
                    # its own session closed (a person's abort / commit): that close's end, never a second merge
                    if _settle_closed(row, (INTEGRATING,)) == FAILED:
                        with _drain_lock:
                            _skips.setdefault(flow_id, set()).add(attempt_id)
                else:
                    _recover_one(row)
                    if left is not None:     # its own session closed while it was judged: still that close's
                        _closed_meanwhile(flow_id, attempt_id, left[1])
                with _opened_lock:
                    _left_open.pop(attempt_id, None)
                if drain_owner:
                    _after(attempt_id)       # as an integration's end: a waiting Stop goes on, a hold may end
            except Exception:  # noqa: BLE001
                log.exception("Graph integration reclaim failed for %s", attempt_id)

    if drain_owner:
        body()
    else:
        _as_drain_owner(flow_id, body)


def recover() -> None:
    """Server start, before the Stop recovery: every ``integrating`` attempt is finished (its result in the group
    branch) or pending again; then the drain of every run that is not stopping and has a waiting integration or a
    hold (pending ones only: a failed one waits for its trigger), which ends the hold it finds."""
    if not run_store.available():
        return
    from flowgate.flow.card.merge import auto_resolve
    auto_resolve.recover()
    for r in run_store._all("SELECT a.attempt_id FROM graph_node_attempts a WHERE a.status = 'active' "
                            "AND a.integration_status = 'integrating' ORDER BY a.created_at, a.attempt_id", []):
        try:
            row = workspace.attempt(r["attempt_id"])
            if row:
                _recover_one(row)
        except Exception:  # noqa: BLE001
            log.exception("Graph integration recovery failed for %s", r["attempt_id"])
    flows = [r["group_id"] for r in run_store._all(
        "SELECT DISTINCT g.group_id FROM graph_node_attempts a JOIN graph_runs g ON g.run_id = a.run_id "
        "WHERE a.status = 'active' AND g.status IN ('running', 'paused', 'idle') "
        "AND a.integration_status IN ('pending', 'failed', 'conflict')", [])]
    flows += [r["group_id"] for r in run_store._all("SELECT run_id, group_id FROM graph_runs WHERE status = 'running'",
                                                    []) if hold_of(r["run_id"]) is not None]
    for flow_id in dict.fromkeys(flows):
        try:
            retry(flow_id, failed=False)
        except Exception:  # noqa: BLE001
            log.exception("Graph integration retry at start failed for %s", flow_id)
