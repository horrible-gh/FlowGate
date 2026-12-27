"""an approved code node is done only once its attempt's result is merged into the Flow's branch.

A card's approval (``review_approved``, the card approved as a whole) of a node whose active attempt worked in
a Git worktree is held back (``defer_done``, inside the approval's Flow guard): the node stays in review, its
attempt's ``integration_status`` becomes ``pending`` and the integration is requested after the commit (the step's
jobs). A gate, a node with no attempt, an attempt never prepared and a document-only attempt are done at once.
So is a test card's attempt (``_test_card``): it runs a scenario and writes a report, it has no code result
to merge, so it never becomes ``pending`` and shows no merge row; its ended worktree is removed after the approval's
commit (``workspace.cleanup_ended``, the same source-preservation check). A test card's attempt approved before and still waiting
(``pending`` / ``failed`` / ``conflict``) is done by the Flow's drain with no merge (``_drop_test_merge``): its merge
session, if one is open, is aborted first as a Stop's is (``merge --abort`` under G, never ``reset --hard``), its
integration goes back to ``none`` (``test_card_no_merge``) and its held approval is applied; its own commits and files
stay in its tree / ref, which the cleanup keeps when it cannot prove them kept elsewhere. An ``integrating`` one (a
merge in flight under G) goes on to its end first.

(lines): "the group branch / worktree" below is the branch of the attempt's line. An attempt whose workspace
record names a line branch (line N >= 2, ``execution.lines``) is merged into ``<Flow branch>_0N`` in that line's own
worktree; any other (line 1 or an attempt without a recorded line branch) into the Flow branch in the group worktree, as before. The merge
queue is the line branch (line 1 keeps the order-free drain it had, ``lines.queue_key``): the drain takes the merges
of one line in attempt order, one at a time. An earlier merge of the
line that is not done -- whether it still waits after its turn in the pass or the pass does not ask it at all (a
conflict with or without a session, an integrating one, a failed one a pending-only drain leaves, one this drain
aborted) -- holds the later merges of that line, never another line's (``_unfinished``, ``_queue_of``). G
stays the group's lock and one open session per group stays; a ``graph_attempt_merge`` session of one
line's worktree does not hold a clean merge into another line (``_session_blocks``), and a conflict there waits for
the session as before. A conflict session of a line names its branch (``line_branch``), and the conflict screen works
in that line's worktree (``conflict._session_context``).

(join card): a join card's attempt is integrated here too, its own way (``result.join``): opening the card
requests it (``pending`` / ``join``), the drain merges its incoming line branches into its own line's branch (--no-ff,
one line at a time under G), a conflict keeps the merge as the group's session with no automatic AI resolution (the
join stops; the screen resolves it), and its end makes the card done by ``join_merged`` (no approval, no result
document) and closes the merged lines.

(source card): the card of a chat's work or of a pull, open again after a rewind, is integrated here too, its own way
(``source_card.rerun``): the drain puts its commits into the Flow branch again, or pulls the upstream branch, and the
card is done by ``source_put_in`` (no approval, no result document).

Every integration of a Flow runs in that Flow's one drain (``retry``: in attempt order, one at a time), outside every
Flow guard and DB transaction (``integrate``):

(a) only while the run is running / paused / idle and the attempt active and ``pending`` — a stopping run starts
    none. An idle run (a person's approval on it) goes running first (``_wake``: the integration hold ``idle``), so
    the run is working, locked and may be stopped while its integration waits or runs. A person's approval whose propagation an idle run admits at once (``command.approval_wakes``) wakes the run
    in its own guard (``run_apply.apply_decision``, cause ``work_resumed``) before this, so no idle hold is taken and
    (e) opens the next cards with no further resume; the idle hold is left to the integrations no approval woke for
    (a step's, the next command's drain, the server start);
(b) the attempt's result commit (``result_commit.commit_result``, reused when it exists); a result
    that changed its input is then checked (``result_verify.check``: the ``.py`` / ``.json`` files the attempt broke) —
    a failure leaves it ``failed`` (``verification_failed``) with nothing merged, whichever approval it had (a
    person's or the automatic one); a Stop then opens a new attempt;
(c) a result equal to its input (no source change) already in the group branch goes to (e) with no merge (a
    Join's merged input is not, and is merged as any result so the branch keeps it);
(d) ``integrating``, then the group's G (``commit._acquire_group_lock``, no wait) for one merge only: the result is
    merged into the group worktree with a merge commit (``branches.merge_no_ff``, --no-ff), so the result commit
    stays a parent on the group branch;
(e) once G is released, in one Flow guard: ``integrated_commit``, ``integrated``, the held approval applied (the
    node done, its attempt ended, the candidates recomputed and the free slots refilled); then, outside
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
below it opens; other branches go on. One open session per group: another session open, or G busy, leaves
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

import sqlalchemy as sa

from flowgate.workspace.document.repository import documents
from flowgate.workspace.project.repository import groups as db_groups
from flowgate.delivery.gate.repository import git_integration as db_git
from flowgate.delivery.report.repository import tr_commit_ledger
from flowgate.infra.db import tables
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

# Moved out of this module; re-exported so ``merge.<name>`` keeps working for callers and tests.
from flowgate.flow.graph.run.result.integration_state import (
    CAUSE, CONFLICT, CONFLICT_DEFERRED, DEFERRED, FAILED, HELD, HOLDER, HOLD_CAUSE, HOLD_COMMAND, HOLD_END_CAUSE,
    HOLD_FAILED_CAUSE, HOLD_IDLE, HOLD_RESUME, IDLE, INTEGRATED, INTEGRATING, IN_PROGRESS, MERGE_SKIPPED, NONE,
    PENDING, RESOLVE_REQUESTED, RUNNING, SESSION_KIND, SESSION_REASON, SKIPPED, STOPPING, TEST_CARD_NO_MERGE,
    WAITING, _active, _any, _begin, _end_hold, _equals, _group_root, _in_group, _join_card, _line_target, _merge_id,
    _node, _note, _project_of, _release_hold, _runnable, _session_blocks, _session_blocks_row, _session_open,
    _session_target, _set, _status, _test_card, _time_machine_busy, _trailer, _wake, blocked_by, held, hold_command,
    hold_of, holding, in_progress, integration_waiting, integration_wire, needs_integration, propagation_held,
    session_pending, waiting,
)
from flowgate.flow.graph.run.result.integration_merge import (
    GATE_SNAPSHOT_RESERVED, KIND_BOTH, KIND_DELETED_CARD, KIND_DELETED_LATEST, _KIND_OF_XY, _completed,
    _drop_test_merge, _finish, _gate_snapshot_reserved, _groups_of, _left_open, _merge, _merge_commit_of, _opened,
    _opened_lock, _queue_of, _recover_one, _settle_closed, _unfinished, _verification_refused, _waiting,
    conflict_kinds, deferred_conflict, deferred_files, integrating,
)

log = logging.getLogger(__name__)

_a = tables.graph_node_attempts.c
_r = tables.graph_runs.c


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
                # A test card has nothing to merge, its approval makes it done at once; its ended worktree
                # goes after the commit (the attempt ends in this decision; ``cleanup_ended`` checks it did)
                ctx.jobs.append(lambda a=attempt_id: workspace.cleanup_ended(a))
                continue
            # an attempt with a previously recorded merge wait: the drain ends it with no merge (``_drop_test_merge``)
            deferred = requested = True
            continue
        deferred = True
        if _status(row) == NONE and run_store._affected(
                sa.update(tables.graph_node_attempts)
                .where(_equals(_a.attempt_id, attempt_id), _a.status == "active",
                       sa.func.coalesce(_a.integration_status, "none") == "none")
                .values(integration_status="pending", integration_reason="approved")) == 1:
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


def _drop_test_merges(flow_id: str) -> bool:
    """At each drain pass start (``retry``, the drain owner): every test card attempt of the run still waiting
    for a merge goes through ``_drop_test_merge``, in attempt order, before any merge is asked — so it never holds its
    line's later merges either. True when one ended (the pass repeats)."""
    run = run_store.active_run(flow_id)
    if run is None or fencing._status(run["status"]) not in fencing.OPENING:
        return False
    ended = False
    for r in run_store._all(
            sa.select(_a.attempt_id)
            .where(_a.run_id == run["run_id"], _a.status == "active",
                   _a.integration_status.in_(["pending", "conflict", "failed"]))
            .order_by(_a.created_at, _a.attempt_id)):
        try:
            outcome = _drop_test_merge(r["attempt_id"])
        except Exception:  # noqa: BLE001 — it keeps waiting; the next pass tries again
            log.exception("Graph test card merge could not be dropped attempt=%s", r["attempt_id"])
            continue
        if outcome in (MERGE_SKIPPED, INTEGRATED):
            ended = True
            _after(r["attempt_id"])
    return ended


class _ThreadState(threading.local):
    """The retry and notice state of one thread; ``__init__`` runs once in each thread that uses it."""

    def __init__(self):
        self.retry_depth = 0
        self.quiet = False
        self.dispatching = False
        self.closed: list = []
        self.released: set = set()


_local = _ThreadState()


@contextmanager
def defer_lock_retries():
    """Finish the current drain / Stop before consuming its own lock release notices."""
    _local.retry_depth += 1
    try:
        yield
    finally:
        _local.retry_depth -= 1
        _dispatch()


def _quiet() -> bool:
    """A Stop's own abort (``abort_for_stop``): the Stop goes on by itself, the session's end does not call it."""
    return _local.quiet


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
        # A join card's merge is its incoming lines into its own line (``join.integrate``), never a result
        from flowgate.flow.graph.run.result import join as join_card
        status = join_card.integrate(attempt_id)
        _after(attempt_id)
        return status
    from flowgate.flow.graph.run.source_card import rerun as source_rerun
    if source_rerun.is_source_card(row):
        # Its work is put into the source again (``rerun.integrate``): no result document, no approval
        status = source_rerun.integrate(attempt_id)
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
        elif (refused := _verification_refused(row)) is not None:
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


def _closed_conflicts(flow_id: str) -> set[str]:
    """``conflict`` attempts whose session closed with no notice taken (a close before a restart, a lost notice):
    settled as ``session_closed`` would. Returns the aborted ones (not asked again in this drain)."""
    run = run_store.active_run(flow_id)
    aborted: set[str] = set()
    if run is None:
        return aborted
    for r in run_store._all(
            sa.select(_a.attempt_id)
            .where(_a.run_id == run["run_id"], _a.status == "active", _a.integration_status == "conflict")
            .order_by(_a.created_at, _a.attempt_id)):
        row = workspace.attempt(r["attempt_id"])
        if row and row.get("integration_reason") != CONFLICT_DEFERRED and not _session_open(_merge_id(row)):
            outcome = _settle_closed(row, (CONFLICT,))
            if outcome == FAILED:
                aborted.add(row["attempt_id"])
            if outcome in (FAILED, INTEGRATED):
                _after(row["attempt_id"])
    return aborted


def _requeue(attempt_id: str) -> bool:
    return _status(workspace.attempt(attempt_id)) == PENDING or _set(attempt_id, PENDING, "retry", (FAILED,))


@defer_lock_retries()
def retry(flow_id: str, skip=(), *, failed: bool = True) -> None:
    """The Flow's drain: its pending / failed integrations (``failed=False``: pending only), in attempt order, one
    at a time. A retry asked while one runs in this process is taken by it (one more pass); a pass repeats while an
    integration succeeded (another attempt's integration ended). The attempts aborted by a session close this drain
    took (``skip``) are not merged again before the drain ends. When it ends, a hold that waited for it ends
    (``_end_hold``). The merges of one line keep attempt order -- a merge is asked only once every earlier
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
            progressed = _drop_test_merges(flow_id)          # a test card's waiting merge, never merged
            with _drain_lock:
                _skips[flow_id] |= aborted
                skip = set(_skips[flow_id])
            asked = set(_waiting(flow_id, skip, (PENDING, FAILED) if failed else (PENDING,)))
            held_queues: set = set()
            for attempt_id in _unfinished(flow_id):
                queue = _queue_of(attempt_id)
                if queue in held_queues:
                    continue                     # An earlier merge of its line is not done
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
    _local.closed.extend((g, int(merge_id)) for g in groups)
    _dispatch()


def on_lock_released(held) -> None:
    """Reuse the post-release dispatch for pending integrations and deferred Stops."""
    if held.domain in ("G", "W", "M"):
        _local.released.add((held.project_id, held.group_id if held.domain == "G" else None))
    _dispatch()


def _retry_released(project_id: str, group_id: Optional[str], seen: set[str]) -> None:
    from flowgate.flow.graph.run import stop
    if not run_store.available():
        return
    of_group = [_r.group_id == group_id] if group_id else []
    waits = sa.exists(
        sa.select(_a.attempt_id)
        .where(_a.run_id == _r.run_id, _a.status == "active", _a.integration_status.in_(["pending", "integrating"])))
    runs = run_store._all(
        sa.select(_r.run_id, _r.group_id, _r.status)
        .where(sa.or_(_r.status == "stopping", sa.and_(_r.status.in_(["running", "paused", "idle"]), waits)),
               *of_group))
    # Q3: a lost close notice must not require a server restart.
    # Keep open sessions untouched; only the existing drain settles closed conflicts.
    for run in run_store._all(
            sa.select(_r.run_id, _r.group_id, _r.status, _a.integration_reason).select_from(tables.graph_runs)
            .join(tables.graph_node_attempts, _a.run_id == _r.run_id)
            .where(_r.status.in_(["running", "paused", "idle"]), _a.status == "active",
                   _a.integration_status == "conflict", *of_group)):
        if run.get("integration_reason") != CONFLICT_DEFERRED and not _session_open(_merge_id(run)):
            runs.append(run)
    # (D3 ⓓ): a running run left holding (its hold's end and release both failed) with no pending /
    # integrating attempt — the server start's choice (``recover``): its drain ends the hold (a command's hold asks the
    # failed ones again, as its command's drain does).
    for run in run_store._all(
            sa.select(_r.run_id, _r.group_id, _r.status).where(_r.status == "running", *of_group)):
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
    if _local.dispatching or _local.retry_depth or in_transaction():
        return
    if lock_manager.current_thread_holds_locks():
        return
    queue, scopes = _local.closed, _local.released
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
                # A run's end that found G / M busy settles its lines now (each Flow once per dispatch)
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
    from flowgate.flow.graph.run.source_card import rerun as source_rerun
    left: list[str] = []
    _local.quiet = True
    try:
        for r in run_store._all(
                sa.select(_a.attempt_id)
                .where(_a.run_id == run_id, _a.status == "active", _a.integration_status == "conflict")
                .order_by(_a.created_at, _a.attempt_id)):
            row = workspace.attempt(r["attempt_id"])
            merge_id = _merge_id(row) if row else None
            if _session_open(merge_id):
                try:
                    if not source_rerun.abort_session(row, merge_id):       # a pull's window is an update session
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
                sa.select(_a.attempt_id).select_from(tables.graph_node_attempts)
                .join(tables.graph_runs, _r.run_id == _a.run_id)
                .where(_r.group_id == flow_id, _a.status == "active", _a.integration_status == "integrating")
                .order_by(_a.created_at, _a.attempt_id))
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
    from flowgate.flow.graph.run.source_card import rerun as source_rerun
    for r in run_store._all(
            sa.select(_a.attempt_id).where(_a.status == "active", _a.integration_status == "conflict")
            .order_by(_a.created_at, _a.attempt_id)):
        try:
            source_rerun.recover_conflict(workspace.attempt(r["attempt_id"]))
        except Exception:  # noqa: BLE001 -- its window stays open: a person closes it
            log.exception("source card conflict recovery failed for %s", r["attempt_id"])
    for r in run_store._all(
            sa.select(_a.attempt_id).where(_a.status == "active", _a.integration_status == "integrating")
            .order_by(_a.created_at, _a.attempt_id)):
        try:
            row = workspace.attempt(r["attempt_id"])
            if row:
                _recover_one(row)
        except Exception:  # noqa: BLE001
            log.exception("Graph integration recovery failed for %s", r["attempt_id"])
    flows = [r["group_id"] for r in run_store._all(
        sa.select(_r.group_id).select_from(tables.graph_node_attempts)
        .join(tables.graph_runs, _r.run_id == _a.run_id)
        .where(_a.status == "active", _r.status.in_(["running", "paused", "idle"]),
               _a.integration_status.in_(["pending", "failed", "conflict"]))
        .distinct())]
    flows += [r["group_id"] for r in run_store._all(
        sa.select(_r.run_id, _r.group_id).where(_r.status == "running")) if hold_of(r["run_id"]) is not None]
    for flow_id in dict.fromkeys(flows):
        try:
            retry(flow_id, failed=False)
        except Exception:  # noqa: BLE001
            log.exception("Graph integration retry at start failed for %s", flow_id)
