"""execution capacity and deterministic refill.

Existing requests start by (created_at, exec_id). New nodes use Kahn topological
order, choosing the smallest node_key at every tie. Only running executions
occupy slots; requested executions reserve room against opening more nodes.
Step refill intersects the command's saved targets with current candidates.
Paused runs start existing requests only; idle/stopping runs start nothing.
"""
from __future__ import annotations

import contextlib
import heapq
import threading
from contextvars import ContextVar

# the execution whose requester starts it next (``started_by_requester``)
_requester_starts = ContextVar("graph_requester_starts", default=None)
_admission_owner = ContextVar("graph_admission_owner", default=None)
# CH: the thread whose ``admission`` span is open. Only a claim made inside that span is marked
# ``starting`` (below), because only that span's end clears the mark; a bare ``admit`` (tests, tools) marks nothing.
_admission_thread = ContextVar("graph_admission_thread", default=None)
# CH: the launchers whose start is under way -- from ``admit``'s claim (``ai_run_id`` published)
# until their ``admission`` returns (the run registered, ``_register_run``) or rolls back. In that span the execution
# is ``requested`` with an ``ai_run_id`` but no registry run exists yet (the worktree is being prepared), so the
# supervisor's refill took it for an ended launcher, cleared the id and closed the request as unowned.
_starting: dict = {}            # exec_id -> ai_run_id
_starting_lock = threading.Lock()


def starting(exec_id, ai_run_id=None):
    """CH: ``exec_id``'s admission (by ``ai_run_id`` when given) is still starting its run."""
    if not exec_id:
        return False
    with _starting_lock:
        owner = _starting.get(exec_id)
    return owner is not None and (ai_run_id is None or owner == ai_run_id)
import sqlalchemy as sa
from fastapi import HTTPException
from flowgate.workspace.project.repository import groups
from flowgate.ai.invoke.repository import group_ai_leases
from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store
from flowgate.flow.graph.store import run_store
from flowgate.flow.graph.canvas.flow_guard import with_flow_guard
from flowgate.flow.graph.engine.errors import FlowLockTimeout

_e = tables.graph_attempt_runs.c
_r = tables.graph_runs.c

DEFAULT_LIMIT = 4


def _equals(column, value):
    """As in SQL text, a missing value matches no row; ``== None`` would be IS NULL."""
    return sa.null() if value is None else column == value


def limit(flow_id):
    return int((groups.get_by_id(flow_id) or {}).get("graph_execution_limit") or DEFAULT_LIMIT)


def counts(run_id, attempt_id=None):
    of_attempt = [] if attempt_id is None else [_e.attempt_id == attempt_id]
    rows = run_store._all(
        sa.select(_e.status, sa.func.count().label("n")).select_from(tables.graph_attempt_runs)
        .where(_e.run_id == run_id, *of_attempt, _e.status.in_(["running", "requested"])).group_by(_e.status))
    found = {r["status"]: int(r["n"]) for r in rows}
    return {"running_execution_count": found.get("running", 0),
            "requested_execution_count": found.get("requested", 0)}


def wire(run_id, flow_id, attempt_id=None):
    return {**counts(run_id, attempt_id), "execution_limit": limit(flow_id)}


def requests(run_id):
    return run_store._all(
        sa.select(tables.graph_attempt_runs).where(_e.run_id == run_id, _e.status == "requested")
        .order_by(_e.created_at, _e.exec_id))


def available(run_id, flow_id, reserve=False):
    n = counts(run_id)
    return max(0, limit(flow_id) - n["running_execution_count"]
               - (n["requested_execution_count"] if reserve else 0))


def ordered(revision, keys):
    pending = set(revision.node_keys())
    successors = {k: set() for k in pending}
    degree = {k: 0 for k in pending}
    for edge in revision.live_edges():
        if edge.source in pending and edge.target in pending and edge.target not in successors[edge.source]:
            successors[edge.source].add(edge.target)
            degree[edge.target] += 1
    ready = [k for k in pending if degree[k] == 0]
    heapq.heapify(ready)
    result = []
    wanted = set(keys)
    while ready:
        key = heapq.heappop(ready)
        pending.remove(key)
        if key in wanted:
            result.append(key)
        for target in sorted(successors[key]):
            degree[target] -= 1
            if degree[target] == 0:
                heapq.heappush(ready, target)
    if pending:
        raise ValueError("cyclic Graph cannot be scheduled")
    return result


def confirmed_inputs_ready(ctx, keys, state):
    """Veto stale candidates using the latest confirmed incoming relationships.

    Called under the Flow guard, both before dispatch and while planning refill.
    A wake does not adopt a revision: that would reset step targets and invalidate
    decisions already computed by its caller. Keep the run's candidates and scope,
    but never open one while a newly confirmed predecessor is unfinished (including
    a predecessor absent from this run; a discarded one is passed over to the cards
    before it, ``frontier.waited_for``). Deleted targets cannot open either.
    Drafts are not execution definitions. An explicit command still adopts them
    through the existing validation path. No revision or command state is written.
    """
    if not keys:
        return []
    from flowgate.flow.graph.model.frontier import waited_for
    from flowgate.flow.graph.store import definition_store
    latest = definition_store.latest_revision_no(ctx.flow_id)
    if latest is None or latest <= int(ctx.run["revision_no"]):
        return list(keys)
    record = definition_store.run_revision(ctx.flow_id, latest)
    if record is None:
        return []  # Cannot prove the inputs; preserve the result, defer openings.
    live = {n["node_key"] for n in record["nodes"]}
    waiting = {p.node_key for p in state.pending}
    waited = waited_for([(edge["source"], edge["target"]) for edge in record["edges"]], state.discarded, keys)
    return [key for key in keys if key in live
            and all(state.done(source) and source not in waiting for source in waited[key])]


def opening(ctx, keys):
    if ctx.run["status"] != "running":
        return []
    from flowgate.flow.graph.model.frontier import command_candidates
    from flowgate.flow.graph.engine.run.apply import read_run_state
    state = read_run_state(ctx)
    candidates = set(command_candidates(ctx.revision, state))
    ready = confirmed_inputs_ready(ctx, set(keys) & candidates, state)
    if ready:
        # The next card waits until every change of the source has its card (``source_card.pending``).
        # ``settle.settle_plan`` leaves the same cards out, or it would propose them again and again.
        from flowgate.flow.graph.run.source_card import pending
        held = pending.held(ctx.flow_id)
        if held.every:
            pending.reopen_given_up(ctx.flow_id)
            return []
        ready = held.free(ready)
    return ordered(ctx.revision, ready)


def can_open(ctx):
    return ctx.run["status"] == "running" and available(ctx.run_id, ctx.flow_id, reserve=True) > 0


@contextlib.contextmanager
def started_by_requester(exec_id):
    """While this thread runs the starts queued along with the request of ``exec_id``: a refill inside them does not
    replay that execution, whose requester starts it next (a replay would own it and refuse the requester's start)."""
    marker = _requester_starts.set(exec_id)
    try:
        yield
    finally:
        _requester_starts.reset(marker)


def queue_requests(ctx):
    if ctx.run["status"] not in ("running", "paused"):
        return
    from flowgate.flow.graph.run.execution.service import replay
    own = _requester_starts.get()
    # Jobs execute after commit. Admission CAS suppresses duplicate queued callbacks.
    for row in requests(ctx.run_id)[:available(ctx.run_id, ctx.flow_id)]:
        if not row.get("ai_run_id") and (own is None or row["exec_id"] != own):
            ctx.jobs.append(lambda row=row: replay(row))


def busy(run_id=None):
    raise HTTPException(409, detail={"code": "run_in_progress", "message": "An AI run is already in progress.",
                                     "run_id": run_id})


# the ledger states of an execution that another launcher of it already owns — claimed by its
# admission (``requested`` with ``ai_run_id``), acquired (``running``) or run to its end (``ended``). A cancelled or lost
# execution is no such owner: a start refused against it keeps its refusal record.
DUPLICATE_START_STATUSES = ("requested", "running", "ended")


def duplicate_start(exec_id, ai_run_id=None):
    """a refused start of ``exec_id`` was a harmless duplicate start of the same execution —
    the request (``request_write``'s own start job and the same transaction's refill replay, ``queue_requests``) started
    twice and the other start already owns it. Read from the durable ledger after the refusal (the refused start's own
    claim is released by then, ``admission``), never from the refusal's message: the execution exists, it is in
    ``DUPLICATE_START_STATUSES`` and its ``ai_run_id`` is another launcher's than ``ai_run_id``. A start refused while
    the execution is unclaimed — another execution's lease, no free slot, a Time Machine operation, a real admission
    failure — is no duplicate: its refusal stays a refusal. A read only."""
    if not exec_id:
        return False
    from flowgate.flow.graph.run.execution import store as ledger
    row = ledger.get(exec_id)
    if not row or row.get("status") not in DUPLICATE_START_STATUSES:
        return False
    owner = row.get("ai_run_id")
    return bool(owner) and owner != ai_run_id


def legacy_acquire(acquire, **kwargs):
    """Use the same durable Flow guard as Graph acquire, preserving the legacy lease implementation."""
    if not get_store().table_exists("graph_attempt_runs"):
        return acquire(**kwargs)
    def body():
        row = run_store._one(
            sa.select(_e.ai_run_id).select_from(tables.graph_attempt_runs)
            .join(tables.graph_runs, _r.run_id == _e.run_id)
            .where(_r.group_id == kwargs["group_id"], _e.status.in_(["requested", "running"])).limit(1))
        if row:
            busy(row.get("ai_run_id"))
        return acquire(**kwargs)
    return with_flow_guard(kwargs["group_id"], body)


def guarded_lease(acquire, **kwargs):
    """Take a group lease that is no AI start (the update from the work base) inside the Flow guard, so a write that
    judges the Flow under the guard sees the lease or comes before it. Executions are not judged here, unlike
    ``legacy_acquire``: the caller keeps its own refusals. A guard not given in time is no lease held by another, so it
    is asked for again (each time is logged, ``flow_guard.lock_timeout``) until it is given or a lease of the group is
    active: that one is answered, as ``acquire`` answers the lease in its way."""
    if not get_store().table_exists("graph_flow_guards"):
        return acquire(**kwargs)
    while True:
        try:
            return with_flow_guard(kwargs["group_id"], lambda: acquire(**kwargs))
        except FlowLockTimeout:
            blocking = group_ai_leases.get_active(kwargs["group_id"])
            if blocking is not None:
                return blocking


def admit(exec_id, ai_run_id, flow_id, attempt_id=None):
    """Claim a requested launcher before token issuance, without occupying a process slot."""
    from flowgate.flow.graph.run.execution import store as ledger
    def body():
        row = ledger.get(exec_id)
        if not row or not ledger.eligible(row):
            raise ledger.LeaseLost("execution is no longer eligible")
        graph = run_store.run_by_id(row["run_id"])
        if graph["group_id"] != flow_id or (attempt_id and attempt_id != row["attempt_id"]):
            raise ledger.LeaseLost("execution identity mismatch")
        from flowgate.flow.graph.time_machine.operation import busy as time_machine_busy
        if time_machine_busy(flow_id):
            busy()                  # kept requested (``start_failed``) until the Time Machine operation ends
        active = group_ai_leases.get_active(flow_id)
        if active:
            busy(active.get("run_id"))
        if row["status"] != "requested" or row.get("ai_run_id"):
            busy(row.get("ai_run_id"))
        if exec_id not in {r["exec_id"] for r in requests(row["run_id"])[:available(row["run_id"], flow_id)]}:
            busy()
        changed = run_store._affected(
            sa.update(tables.graph_attempt_runs)
            .where(_equals(_e.exec_id, exec_id), _e.status == "requested", _e.ai_run_id.is_(None))
            .values(ai_run_id=ai_run_id))
        if changed != 1:
            busy()
        previous = _admission_owner.get()
        _admission_owner.set((exec_id, ai_run_id, flow_id))
        if _admission_thread.get() == threading.get_ident():
            with _starting_lock:
                if previous and previous[0] != exec_id and _starting.get(previous[0]) == previous[1]:
                    del _starting[previous[0]]      # only the span's last claim is cleared at its end
                _starting[exec_id] = ai_run_id      # cleared when this admission ends (``admission``'s finally)
        return row["attempt_id"]
    return with_flow_guard(flow_id, body)


def acquire(exec_id, ai_run_id):
    from flowgate.flow.graph.run.execution import store as ledger
    row = ledger.get(exec_id)
    if not row:
        raise ledger.LeaseLost("execution disappeared")
    graph = run_store.run_by_id(row["run_id"])
    def body():
        current = ledger.get(exec_id)
        if not current or current["status"] != "requested" or not ledger.eligible(current):
            raise ledger.LeaseLost("execution is no longer requested")
        if current.get("ai_run_id") not in (None, ai_run_id):
            raise ledger.LeaseLost("execution belongs to another launcher")
        if group_ai_leases.get_active(graph["group_id"]):
            return None
        slots = available(row["run_id"], graph["group_id"])
        if exec_id not in {r["exec_id"] for r in requests(row["run_id"])[:slots]}:
            return None
        return ledger.acquire(exec_id, ai_run_id)
    return with_flow_guard(graph["group_id"], body)


def admission(start):
    marker = _admission_owner.set(None)
    thread = _admission_thread.set(threading.get_ident())
    try:
        return start()
    except Exception:
        owner = _admission_owner.get()
        if owner:
            exec_id, ai_run_id, flow_id = owner
            def release():
                # Never roll back an acquired winner, nor somebody else's admission.
                return run_store._affected(
                    sa.update(tables.graph_attempt_runs)
                    .where(_equals(_e.exec_id, exec_id), _equals(_e.ai_run_id, ai_run_id), _e.status == "requested")
                    .values(ai_run_id=None))
            with_flow_guard(flow_id, release)
        raise
    finally:
        owner = _admission_owner.get()
        if owner:
            with _starting_lock:
                if _starting.get(owner[0]) == owner[1]:
                    del _starting[owner[0]]
        _admission_thread.reset(thread)
        _admission_owner.reset(marker)
