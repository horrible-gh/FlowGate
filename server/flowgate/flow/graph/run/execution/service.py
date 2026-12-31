"""Durable start intent and process fencing for Graph AI executions."""
from __future__ import annotations

import contextlib
import json
import logging
import threading

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store
from flowgate.workspace.project.repository import groups as db_groups
from flowgate.ai.invoke.repository import ai_invoke_runs
from flowgate.flow.graph.store import run_store
from flowgate.flow.graph.canvas.flow_guard import with_flow_guard
from flowgate.flow.graph.ports import graph_execution_hooks
from flowgate.flow.graph.run.execution import store as ledger, workspace, scheduling, fencing
from flowgate.flow.graph.run import stop, hold, editing, command
from flowgate.flow.graph.run.result import merge as result_merge
from flowgate.flow.graph.run.result import join as join_card
from flowgate.flow.graph.run.source_card import rerun as source_rerun

# Moved out of this module; re-exported so ``service.<name>`` keeps working for callers and tests.
from flowgate.flow.graph.run.execution.service_requests import (
    _attempt_for_document, _guarded_request, _hop_origin, _legacy_origin, _loop_baseline, _refuse_time_machine,
    _request_document, _time_machine, request_hop, request_loop, request_loop_locked, request_origin,
    request_result_recovery, request_write,
)
from flowgate.flow.graph.run.execution.service_reopen import (
    _discard, _draft_restore, _reopen_refusal, _revision, _subflow_tree, answer_rework_only, command_fence, loop_state,
    reopen_attempt, reopen_due, validate_write,
)
from flowgate.flow.graph.run.execution.service_writes import (
    PROVIDER_CAPACITY, PROVIDER_FAILED, QUESTION_PENDING, _SHOWN_STOPS, _asked_open, _write_end,
    instruction_continuation_due, map_token, provider_failure_retry_due, write_failure, write_failure_detail,
)

log = logging.getLogger(__name__)

_e = tables.graph_attempt_runs.c
_a = tables.graph_node_attempts.c
_r = tables.graph_runs.c
_h = tables.ai_remote_recovery_holds.c


def _equals(column, value):
    """As in SQL text, a missing value matches no row; ``== None`` would be IS NULL."""
    return sa.null() if value is None else column == value


def register():
    graph_execution_hooks.register(lambda action, *args, **kwargs: _ACTIONS[action](*args, **kwargs))
    result_merge.install()      # every session close of a group reaches its Graph integrations
    from flowgate.flow.graph.ports import graph_source_hooks
    from flowgate.flow.graph.run.execution import lines
    graph_source_hooks.register(workspace.source_root, workspace.mutation, fencing.require_token,
                                workspace.prepare_attempt, judged_handler=workspace.judged_source,
                                stopped_handler=lines.stopped_root, line_handler=lines.planned_branch)


def _lock(run):
    # Short lifecycle writes only; never hold this while running or killing a provider.
    return run.setdefault("_graph_execution_lock", threading.RLock())


def _remote_work_alive(run, exec_id):
    """a remote Job is a provider too. Alive while the
    run marks it, or while any remote Job of this run or of an execution of the same node
    (an earlier attempt / replay this launch follows) is not settled."""
    if run.get("remote_job_active"):
        return True
    from flowgate.ai.invoke.engine.providers import remote_supervisor
    if not remote_supervisor.available():
        return False
    if remote_supervisor.run_has_unsettled_job(run.get("run_id")):
        return True
    exec_ids = [exec_id]
    try:
        row = ledger.get(exec_id) or {}
        attempt = run_store._one(
            sa.select(_a.run_id, _a.node_key).where(_a.attempt_id == row["attempt_id"])
        ) if row.get("attempt_id") else None
        if attempt:
            exec_ids += [r["exec_id"] for r in run_store._all(
                sa.select(_e.exec_id).select_from(tables.graph_attempt_runs)
                .join(tables.graph_node_attempts, _a.attempt_id == _e.attempt_id)
                .where(_a.run_id == attempt["run_id"], _a.node_key == attempt["node_key"]))]
    except Exception:
        log.warning("Graph launch could not list the node's executions for %s", exec_id, exc_info=True)
    return remote_supervisor.executions_unsettled(dict.fromkeys(exec_ids))


def launch(run):
    exec_id = run.get("graph_exec_id")
    if not exec_id:
        return True
    with _lock(run):
        try:
            if run["cancel_event"].is_set() and not run.get("graph_lease_token"):
                try:
                    ledger.cancel(exec_id, None, "requested")
                except ledger.LeaseLost:
                    pass  # Cancellation of this launcher must not cancel an acquired winner.
            if run["cancel_event"].is_set() or run.get("graph_execution_finished"):
                raise ledger.LeaseLost("execution was cancelled or finished")
            proc = run.get("proc")
            if proc is not None and proc.poll() is None:
                raise ledger.LeaseLost("previous provider has not exited")
            if _remote_work_alive(run, exec_id):
                raise ledger.LeaseLost("previous provider has not exited")
            workspace.verify_execution(exec_id)
            if run.get("graph_lease_token"):
                ledger.renew(exec_id, run["graph_lease_token"])
            else:
                # Capacity waits keep the durable request and hold no Flow/DB lock.
                while not run["cancel_event"].is_set():
                    token = scheduling.acquire(exec_id, run["run_id"])
                    if token:
                        run["graph_lease_token"] = token
                        break
                    run["cancel_event"].wait(0.1)
                if not run.get("graph_lease_token"):
                    ledger.cancel_requested(exec_id, run["run_id"])
                    raise ledger.LeaseLost("execution cancelled while waiting for capacity")
                workspace.verify_execution(exec_id)
            return True
        except (ledger.LeaseLost, workspace.port.GraphSourceError):
            run["graph_lease_lost"] = True
            run["cancel_event"].set()
            ledger.cancel_ineligible(exec_id)
            return False


def _finish_owned(run):
    token = run.get("graph_lease_token")
    # A losing launcher never touches the winner's row or card.
    if run.get("graph_lease_lost") and not token:
        # B7: a launcher whose provider chain failed before its acquire (a refused report: the execution is still
        # requested) keeps its own admission claim, which no refill replays (``queue_requests``). It cancels that claim
        # only -- never a winner's -- and its node records the AI start failure (``finish``).
        if ledger.cancel_requested(run["graph_exec_id"], run.get("run_id")) == 1:
            run["graph_start_failed"] = True
        return False
    from flowgate.ai.invoke.engine.providers.terminal import provider_stopped
    if not provider_stopped(run):
        raise RuntimeError("cannot finish a live Graph process")
    row = ledger.get(run["graph_exec_id"])
    if not row:
        raise ledger.LeaseLost("execution disappeared")
    if token and row["status"] in ("cancelled", "lost") and row.get("lease_token") == token:
        # a Stop (or the recovery) settled this execution after its process ended; this late end changes
        # neither a node nor the run candidates.
        run["graph_report_late"] = True
        return True
    if token:
        status = "cancelled" if run["cancel_event"].is_set() else "ended"
        ledger.finish(row["exec_id"], token, status)
    elif row["status"] == "requested":
        ledger.cancel(row["exec_id"], None, "requested")
    else:
        raise ledger.LeaseLost("unowned execution")
    return True


def finish(run):
    """The execution's ledger end (``terminal.cleanup``). Only an end owned to its close — the launcher held the
    lease (or cancelled its own request), the ledger took the end, the attempt is not invalidated, the run is not
    stopping and no Stop / recovery settled the execution first — is marked ``graph_end_owned``; the finalize hands
    nothing else on and settles nothing after it (``finalize._finalize_run``). An owned end the finalize hands on to
    its run-end stage (``graph_run_end_pending``) keeps the run working until that stage is over (``handoff_end``);
    any other owned end settles here, as before."""
    if not run.get("graph_exec_id"):
        return
    with _lock(run):
        if not run.get("graph_execution_finished"):
            run["graph_execution_finished"] = _finish_owned(run)
    if run.pop("graph_start_failed", False):
        _start_failure(run)
    if not run.get("graph_execution_finished") or run.get("graph_end_judged"):
        return
    run["graph_end_judged"] = True
    row = ledger.get(run["graph_exec_id"]) or {}
    graph = run_store.run_by_id(row["run_id"]) if row.get("run_id") else None
    if graph is not None and graph["status"] == stop.STOPPING:
        run["graph_settle_skipped"] = True
        stop.on_execution_finished(run["group_id"], graph["run_id"])     # a Stop waiting for this end
        return
    attempt = fencing.attempt_row(row["attempt_id"]) if row.get("attempt_id") else None
    if run.get("graph_report_late") or (attempt and attempt["attempt_status"] == "invalidated"):
        # an invalidated attempt's or a settled execution's end settles nothing — nor does the finalize's last
        # settle after it (``graph_settle_skipped``).
        run["graph_settle_skipped"] = True
        return
    run["graph_end_owned"] = True
    if run.get("graph_run_end_pending") and graph is not None:
        ledger.begin_handoff(run["graph_exec_id"], graph["run_id"])      # settled after the run-end stage
        return
    settle(run["group_id"])


def _start_failure(run, *, failure_info=None):
    """B7: the request its launcher cancelled before the acquire. A node write records the AI start failure as a
    refused start does (``node_dispatch.record_ai_failure``, the earlier implementation E-23: the token stays a person's, the run settles idle
    with ``error``); a review / rework hop leaves the result to a person (``start_review_loop``) and the run settles."""
    row = ledger.get(run["graph_exec_id"]) or {}
    payload = json.loads(row.get("request_json") or "{}")
    if payload.get("type") == "write":
        from flowgate.flow.graph.engine.nodes.dispatch import record_ai_failure
        job = payload["job"]
        if failure_info is not None:
            job = {**job, "start_failure": "start_failed", "start_failure_info": failure_info}
        record_ai_failure(job)
    else:
        settle(run["group_id"])


def handoff_end(run):
    """the finalize after its run-end stage (whatever happened there): the run is no longer kept working by this
    execution's hand-off. The finalize's own settle follows for an owned end."""
    if run.get("graph_exec_id"):
        ledger.end_handoff(run["graph_exec_id"])


def node_hold(run_id, node_key, attempt_id, operation, **options):
    """``graph_execution_hooks`` ``node_hold``: ``fencing.node_hold`` (0083 WP-4: its ``idle_ok`` / ``also`` options)."""
    return fencing.node_hold(run_id, node_key, attempt_id, operation, **options)


def transition(run, loop):
    if not run.get("graph_exec_id"):
        return
    with _lock(run):
        if run.get("graph_lease_lost") or run["cancel_event"].is_set():
            raise ledger.LeaseLost("cancelled execution cannot advance a review loop")
        current = ledger.get(run["graph_exec_id"])
        if current:
            # a review verdict reaches its next hop only while the run and attempt may take it (recorded here).
            fencing.require(current["attempt_id"], "review_transition", statuses=fencing.REPORTING)
        def body():
            row = ledger.get(run["graph_exec_id"])
            if not row:
                raise ledger.LeaseLost("review execution disappeared")
            # judged again inside the guard; a refusal is recorded once the guard rolled back (``guarded``).
            if row["status"] != "running":
                raise fencing.refuse(row["attempt_id"], "review_transition", "execution_" + str(row["status"]),
                                     exec_id=row["exec_id"])
            fencing.check(row["attempt_id"], "review_transition", statuses=fencing.REPORTING)
            if row.get("cancel_requested_at"):
                raise fencing.refuse(row["attempt_id"], "review_transition", "execution_cancel_requested",
                                     exec_id=row["exec_id"])
            if row["lease_token"] != run.get("graph_lease_token"):
                raise fencing.refuse(row["attempt_id"], "review_transition", "lease_token_stale",
                                     exec_id=row["exec_id"])
            if row["kind"] == loop["current_stage"] and loop.get("last_hop_outcome") == "failed":
                return None  # A no-output/provider retry renews the same execution.
            payload = json.loads(row["request_json"])
            _finish_owned(run)
            payload["loop"] = dict(loop)
            payload["review_run_ids"] = sorted(set(payload.get("review_run_ids") or []) | {run["run_id"]})
            ref = payload.get("assignment_ref")          # the same assignment on every hop (P-1)
            hop_origin = _hop_origin(payload, loop)
            if hop_origin is not None:
                payload["invocation_origin"] = hop_origin
            successor = ledger.request(row["attempt_id"], row["run_id"], loop["current_stage"], payload,
                                       assignment=(ref["stage"], ref["seq"]) if ref else None)
            if hop_origin is not None:
                run["invocation_origin"] = hop_origin
            run_store._affected(sa.update(tables.graph_attempt_runs).where(_equals(_e.exec_id, successor))
                                .values(ai_run_id=run["run_id"]))
            return successor
        successor = fencing.guarded(run["group_id"], body)
        # Publish the successor only after both ledger writes have committed.
        if successor:
            run["graph_exec_id"] = successor
            run.pop("graph_lease_token", None)
            run.pop("graph_execution_finished", None)
    if successor:
        settle(run["group_id"])


def heartbeat(ai_run_id):
    from flowgate.ai.invoke import service as ai_invoke_service
    run = ai_invoke_service.get_run_record(ai_run_id)
    if not run or not run.get("graph_exec_id"):
        return
    try:
        with _lock(run):
            if not run.get("graph_lease_token") or run.get("graph_execution_finished"):
                return
            ledger.renew(run["graph_exec_id"], run["graph_lease_token"])
    except ledger.LeaseLost:
        run["graph_lease_lost"] = True
        ai_invoke_service.cancel_run(ai_run_id)
        raise


# a start refused ``git_busy`` (the group's worktree held by another provision job, a branch merge or a
# gate end cleanup) keeps its request, but only a later settle replays it (``scheduling.queue_requests``) and nothing
# settles when that holder lets the group go -- the run stayed ``running`` with nothing moving. So the refusal asks for
# the settle itself, after a growing delay; a request still refused after the last one fails as a broken workspace does
# (``workspace._failed``: the attempt invalidated, the node pending, the run idle / error), its cause kept in the event.
BUSY_RETRY_DELAYS = (5.0, 10.0, 20.0, 40.0, 60.0)
_BUSY_RETRY_TTL = 3600.0
_busy_retries: dict = {}          # exec_id -> (refusals so far, monotonic time of the last one)
_busy_retries_lock = threading.Lock()
# CH: the requests whose retry timer is scheduled and has not fired yet. That timer owns the
# request: the unowned-request close (``_request_has_owner``) must not cancel it meanwhile -- a recovery's own replay
# refused ``git_busy`` was otherwise cancelled at once as ``restart_unowned_request`` by the same recovery.
_busy_pending: set = set()


def busy_retry_pending(exec_id):
    """CH: a ``git_busy`` retry of ``exec_id`` is scheduled and has not fired yet."""
    with _busy_retries_lock:
        return exec_id in _busy_pending


def _retry_busy(exec_id, provision_error=None):
    """Count this ``git_busy`` refusal of ``exec_id`` and schedule, outside every guard, its settle or its failure."""
    import time
    if not exec_id:
        return
    now = time.monotonic()
    with _busy_retries_lock:
        for key in [k for k, (_n, at) in _busy_retries.items() if now - at > _BUSY_RETRY_TTL]:
            del _busy_retries[key]
        tries = _busy_retries.get(exec_id, (0, now))[0] + 1
        _busy_retries[exec_id] = (tries, now)
        _busy_pending.add(exec_id)
    exhausted = tries > len(BUSY_RETRY_DELAYS)
    delay = 0.0 if exhausted else BUSY_RETRY_DELAYS[tries - 1]

    def fire():
        with _busy_retries_lock:
            _busy_pending.discard(exec_id)   # a refusal of the settle below schedules (and marks) the next one
        try:
            row = ledger.get(exec_id)
            if not row or row["status"] != "requested" or row.get("ai_run_id"):
                with _busy_retries_lock:
                    _busy_retries.pop(exec_id, None)
                return                   # admitted, ended or cancelled meanwhile: nothing to retry
            if exhausted:
                with _busy_retries_lock:
                    _busy_retries.pop(exec_id, None)
                log.warning("Graph execution %s still git_busy after %d retries (%s): failing its attempt",
                            exec_id, len(BUSY_RETRY_DELAYS), provision_error or "git_busy")
                workspace._failed(exec_id, "git_busy_exhausted",
                                  **({"provision_error": provision_error} if provision_error else {}))
                return
            graph = run_store.run_by_id(row["run_id"]) or {}
            if graph.get("group_id"):
                settle(graph["group_id"])
        except Exception:
            log.warning("Graph git_busy retry failed for %s", exec_id, exc_info=True)

    log.info("Graph execution %s git_busy (%s): %s in %.0fs", exec_id, provision_error or "git_busy",
             "failing" if exhausted else "retry %d/%d" % (tries, len(BUSY_RETRY_DELAYS)), delay)
    timer = threading.Timer(delay, fire)
    timer.daemon = True
    timer.start()


# a start refused ``run_in_progress`` because a chat call holds the group's AI lease (an edit chat that started
# the run and is still writing its answer, or a chat call woken by the run's stop that ran a card again) keeps its
# request as before, but that chat's end settles nothing either: the card waited until something else settled the
# Flow (a run read, another card's end). So the refusal asks for the settle itself every LEASE_RETRY_DELAY seconds,
# at most LEASE_RETRY_MAX times in a row. It never fails the attempt: after the last try the request just waits as it
# did before. One timer per request (``_lease_pending``). The timer owns nothing: a request refused against a live
# lease is owned by that lease (``_request_has_owner``); one refused against no owner at all (a restart replay) is still
# closed as unowned, and its timer then finds it cancelled and does nothing.
LEASE_RETRY_DELAY = 15.0
LEASE_RETRY_MAX = 120             # 30 minutes
_lease_retries: dict = {}         # exec_id -> (refusals so far, monotonic time of the last one)
_lease_pending: set = set()       # the requests whose run_in_progress timer is scheduled and has not fired yet


def _retry_lease(exec_id):
    """Count this ``run_in_progress`` refusal of ``exec_id`` and schedule, outside every guard, its settle."""
    import time
    if not exec_id:
        return
    now = time.monotonic()
    with _busy_retries_lock:
        for key in [k for k, (_n, at) in _lease_retries.items() if now - at > _BUSY_RETRY_TTL]:
            del _lease_retries[key]
        if exec_id in _lease_pending or exec_id in _busy_pending:
            return                                   # its timer (this one or a git_busy one) is already scheduled
        tries = _lease_retries.get(exec_id, (0, now))[0] + 1
        if tries > LEASE_RETRY_MAX:
            return                                   # spent: the request waits for the next settle, as before
        _lease_retries[exec_id] = (tries, now)
        _lease_pending.add(exec_id)

    def fire():
        with _busy_retries_lock:
            _lease_pending.discard(exec_id)          # a refusal of the settle below schedules the next one
        try:
            row = ledger.get(exec_id)
            if not row or row["status"] != "requested" or row.get("ai_run_id"):
                with _busy_retries_lock:
                    _lease_retries.pop(exec_id, None)
                return                               # admitted, ended or cancelled meanwhile
            graph = run_store.run_by_id(row["run_id"]) or {}
            if graph.get("group_id"):
                settle(graph["group_id"])
        except Exception:
            log.warning("Graph run_in_progress retry failed for %s", exec_id, exc_info=True)

    log.info("Graph execution %s refused run_in_progress: settle again in %.0fs (%d/%d)",
             exec_id, LEASE_RETRY_DELAY, tries, LEASE_RETRY_MAX)
    timer = threading.Timer(LEASE_RETRY_DELAY, fire)
    timer.daemon = True
    timer.start()


def start_failed(exec_id, error=None):
    if error is not None:
        fencing.recorded(error)          # a refusal judged inside the start's guard, recorded after its rollback
    if not exec_id:
        return False
    if isinstance(error, graph_execution_hooks.ExecutionLeaseLost):   # a fence refusal too
        ledger.cancel_ineligible(exec_id)
        return True
    try:
        detail = error.detail
    except AttributeError:
        detail = None
    if isinstance(detail, dict) and detail.get("code") == "graph_worktree_unavailable" \
            and detail.get("reason") == "git_busy":
        _retry_busy(exec_id, detail.get("provision_error"))
        return True  # Admission releases its claim; a later refill can retry this request.
    if isinstance(detail, dict) and detail.get("reason") == "worktree_failed":
        return True  # Workspace preparation already invalidated/reset the node.
    if isinstance(detail, dict) and detail.get("code") == "run_in_progress":
        _retry_lease(exec_id)  # nothing settles when the holder (e.g. a chat call) lets the lease go
        return True  # Admission is busy; keep the durable request, including duplicate launches.
    row = ledger.get(exec_id)
    if not row or row["status"] != "requested":
        return True  # A duplicate admission is not a node failure.
    try:
        ledger.cancel(exec_id, None, "requested")
    except ledger.LeaseLost:
        return True  # Another launcher acquired between the read and the cancellation CAS.
    return False


def replay(row):
    payload = json.loads(row["request_json"])
    if payload["type"] == "write":
        from flowgate.flow.graph.engine.nodes.dispatch import start_ai
        start_ai({**payload["job"], "graph_exec_id": row["exec_id"]})
    elif payload["type"] == "hop":
        from flowgate.ai.invoke.engine import review
        spawn = review._spawn_review_hop if row["kind"] == "review" else review._spawn_rework_hop
        spawn(payload["flow_id"], {**payload["bundle"], "_graph_exec_id": row["exec_id"]}, payload["gate"])
    elif payload["type"] == "loop":
        from flowgate.flow.card.settings.runtime.auto_approval import start_review_loop
        start_review_loop(payload["project_id"], payload["flow_id"], payload["doc_id"], payload["issued_to"],
                          payload["loop"], lambda _reason: payload["basis"], payload["node_key"],
                          graph_exec_id=row["exec_id"])
    else:
        raise ValueError("unknown execution request type")


_RECOVER_ROWS = (sa.select(tables.graph_attempt_runs, _r.group_id).select_from(tables.graph_attempt_runs)
                 .join(tables.graph_runs, _r.run_id == _e.run_id)
                 .where(_e.status.in_(["requested", "running"]), _r.status != "stopping"))


def _request_has_owner(row, group_id):
    from flowgate.ai.invoke.repository import group_ai_leases
    from flowgate.ai.invoke import service as ai_invoke_service
    from flowgate.ai.invoke.engine.providers import remote_supervisor
    if ledger.handing_off(row["run_id"]) or result_merge.holding(row["run_id"]):
        return True
    # CH: an admission still preparing its run's worktree, or a scheduled ``git_busy`` retry,
    # owns the request although neither the registry nor the ledger shows it yet.
    if scheduling.starting(row["exec_id"]) or busy_retry_pending(row["exec_id"]):
        return True
    other = sa.null() if row["exec_id"] is None else _e.exec_id != row["exec_id"]
    if run_store._one(
            sa.select(_e.exec_id).select_from(tables.graph_attempt_runs)
            .join(tables.graph_runs, _r.run_id == _e.run_id)
            .where(_r.group_id == group_id, other,
                   sa.or_(_e.status == "running",
                          sa.and_(_e.status == "requested", _e.ai_run_id.is_not(None))))
            .limit(1)):
        return True
    if group_ai_leases.get_active(group_id):
        return True
    # The registry can own a request before its admission CAS publishes ai_run_id.
    if any(run.get("graph_exec_id") == row["exec_id"] and ai_invoke_service.is_run_live(run_id)
           for run_id, run in list(ai_invoke_service._runs.items())):
        return True
    # Holds can outlive their execution lease, including an already-ended hop.
    try:
        held = remote_supervisor.held_run_ids()
        if get_store().table_exists(remote_supervisor.HOLD_TABLE) and run_store._one(
                sa.select(_h.run_id).where(_equals(_h.group_id, group_id), _h.resumed_at.is_(None)).limit(1)):
            return True
        ids = run_store._all(
            sa.select(_e.ai_run_id).distinct().select_from(tables.graph_attempt_runs)
            .join(tables.graph_runs, _r.run_id == _e.run_id)
            .where(_r.group_id == group_id, _e.ai_run_id.is_not(None)))
        return any(item["ai_run_id"] in held or remote_supervisor.remote_alive(item["ai_run_id"])
                   for item in ids)
    except Exception:
        log.warning("Graph request remote ownership unreadable for %s", row["exec_id"], exc_info=True)
        return True


def _close_unowned_requests(*, started_before=None, exec_id=None,
                            run_statuses=("running", "paused"),
                            reason="restart_unowned_request", confirm=None):
    """After replay, close only unadmitted intents with no owner that can refill them.
    Startup requires the shared process boundary; hold-release checks ONE intent regardless of age.
    """
    from flowgate.ai.invoke.engine.admission import _utc_instant
    if not run_statuses or (exec_id is None and started_before is None):
        return
    count = 0
    try:
        chosen = [_e.exec_id == exec_id] if exec_id else []
        rows = run_store._all(
            sa.select(tables.graph_attempt_runs, _r.group_id).select_from(tables.graph_attempt_runs)
            .join(tables.graph_runs, _r.run_id == _e.run_id)
            .where(_e.status == "requested", _e.ai_run_id.is_(None), _e.lease_token.is_(None),
                   _r.status.in_(list(run_statuses)), *chosen))
        for snapshot in rows:
            try:
                def body():
                    row = ledger.get(snapshot["exec_id"])
                    if not row or row["status"] != "requested" or row.get("ai_run_id") is not None \
                            or row.get("lease_token") is not None:
                        return False
                    graph = run_store.run_by_id(row["run_id"])
                    if not graph or graph["status"] not in run_statuses:
                        return False
                    if started_before is not None and _utc_instant(row["created_at"]) >= _utc_instant(started_before):
                        return False
                    if _time_machine().busy(snapshot["group_id"]) or _request_has_owner(row, snapshot["group_id"]):
                        return False
                    if confirm is not None and not confirm(row):
                        return False
                    ledger.cancel(row["exec_id"], None, "requested")
                    return True
                if with_flow_guard(snapshot["group_id"], body):
                    count += 1
                    log.warning("Graph %s: %s", reason, snapshot["exec_id"])
                    # Node failure and settle take their own Flow guard. Run them after
                    # the cancellation commits, as the ordinary start-failure path does.
                    _start_failure({"graph_exec_id": snapshot["exec_id"], "group_id": snapshot["group_id"]},
                                   failure_info={"code": "start_failed", "reason": reason})
            except ledger.LeaseLost:
                pass  # Another admission won the cancellation CAS.
            except Exception:
                log.warning("Graph unowned request recovery failed for %s", snapshot["exec_id"], exc_info=True)
    except Exception:
        log.warning("Graph %s scan failed", reason, exc_info=True)
    if count:
        log.warning("Graph %s closed %d unowned request(s)", reason, count)


# Seconds between two attempt trees of the start-up cleanup that runs beside the serving server.
DEFERRED_CLEANUP_PAUSE = 1.0


def _cleanup_after_recovery(pause=0.0):
    """Outside all Flow guards and DB transactions: invalidated and integrated (ended) attempts' trees, then lines."""
    from flowgate.flow.graph.run.execution import lines
    workspace.cleanup_finished(pause=pause)
    # A run's end whose line cleanup found G / M busy before the restart is settled now (no later run needed)
    lines.recover()


def _deferred_cleanup():
    try:
        _cleanup_after_recovery(DEFERRED_CLEANUP_PAUSE)
    except Exception:
        log.warning("Graph cleanup after the recovery failed", exc_info=True)


def recover(*, defer_cleanup=False):
    """Once after orphan AI cleanup and Graph port registration. Never infer death from TTL alone.

    ``defer_cleanup`` (server start): the folder cleanup, which may have a backlog of trees to snapshot, runs on a
    daemon thread after everything else is recovered; the thread is returned."""
    from flowgate.ai.invoke import service as ai_invoke_service
    from flowgate.flow.graph.engine.run import apply as run_apply
    if not get_store().table_exists("graph_attempt_runs"):
        return
    result_merge.recover()  # an integrating merge is finished or pending again, before a Stop goes on
    stop.recover()          # a stopping run goes on with its stop, never with a replay or a lease loss
    rows = run_store._all(_RECOVER_ROWS.order_by(_e.created_at, _e.exec_id))
    for snapshot in rows:
        _recover_snapshot(snapshot, ai_invoke_service, run_apply)

    _close_unowned_requests(started_before=ai_invoke_service.startup_recovery_started_at())

    if not defer_cleanup:
        _cleanup_after_recovery()
        return None
    thread = threading.Thread(target=_deferred_cleanup, name="graph-recovery-cleanup", daemon=True)
    thread.start()
    return thread


def recover_execution(exec_id):
    """(step 4): the startup recovery of ONE execution whose
    restart recovery was held while its remote Job was alive, once that Job is settled and
    its lease expired. Same rules as ``recover`` for that row; nothing else is replayed."""
    from flowgate.ai.invoke import service as ai_invoke_service
    from flowgate.flow.graph.engine.run import apply as run_apply
    if not get_store().table_exists("graph_attempt_runs"):
        return
    for snapshot in run_store._all(_RECOVER_ROWS.where(_equals(_e.exec_id, exec_id))):
        _recover_snapshot(snapshot, ai_invoke_service, run_apply)
    _close_unowned_requests(exec_id=exec_id)
    workspace.cleanup_finished()


def _recover_snapshot(snapshot, ai_invoke_service, run_apply):
    jobs = []
    invalidated = []
    judged = []
    all_judged = _lost_after_judging(snapshot)      # measures the source: outside the fence and the Flow guard
    def body():
        row = ledger.get(snapshot["exec_id"])
        if not row or row["status"] not in ("requested", "running"):
            return
        if row["status"] == "requested":
            if _time_machine().busy(snapshot["group_id"]):
                return              # kept requested; replayed once the Time Machine operation is finished
            if ledger.eligible(row):
                if row.get("ai_run_id") and scheduling.starting(row["exec_id"], row["ai_run_id"]):
                    # CH: its admission is still preparing the run (worktree before
                    # ``_register_run``); taking the id back here replayed it against itself and closed it unowned.
                    return
                live = ai_invoke_service.get_run_record(row.get("ai_run_id")) if row.get("ai_run_id") else None
                if live and live.get("status") != "finished":
                    return
                if row.get("ai_run_id"):
                    from flowgate.ai.invoke.engine.providers import remote_supervisor
                    # A requested successor can still belong to a held remote hop.
                    # Leave its id intact so neither replay nor the unowned scan steals it.
                    if remote_supervisor.remote_alive(row["ai_run_id"]):
                        return
                run_store._affected(
                    sa.update(tables.graph_attempt_runs)
                    .where(_equals(_e.exec_id, row["exec_id"]), _e.status == "requested").values(ai_run_id=None))
                jobs.append(lambda: replay(row))
            else:
                ledger.cancel(row["exec_id"], None, "requested")
            return
        if not row.get("lease_expires_at") or row["lease_expires_at"] > ledger.now():
            return
        live = ai_invoke_service.get_run_record(row.get("ai_run_id"))
        ended = ai_invoke_runs.get(row.get("ai_run_id")) if row.get("ai_run_id") else None
        from flowgate.ai.invoke.engine.providers.terminal import provider_stopped
        if (live and (live.get("status") != "finished" or not provider_stopped(live))) or not ended:
            log.warning("Graph recovery has no confirmed AI termination: %s", row["exec_id"])
            return
        # (step 2): a remote Job not settled yet, or a
        # restart hold not resumed yet, is no confirmed termination either.
        from flowgate.ai.invoke.engine.providers import remote_supervisor
        if remote_supervisor.remote_alive(row.get("ai_run_id")):
            log.warning("Graph recovery waits for the remote Job of %s", row["exec_id"])
            return
        ledger.mark_lost(row["exec_id"], row["lease_token"])
        if all_judged and not row.get("cancel_requested_at"):
            judged.append(row["exec_id"])           # the attempt stays: its review has nothing left to do
            return
        attempt = run_store._one(
            sa.select(tables.graph_node_attempts).where(_equals(_a.attempt_id, row["attempt_id"])))
        if not stop.invalidate_attempt(row["attempt_id"], "lease_expired"):
            return
        invalidated.append(row["attempt_id"])
        run = run_store.run_by_id(row["run_id"])
        node = next((n for n in run_store.node_runs(row["run_id"]) if n["node_key"] == attempt["node_key"]), None)
        if not node or node["status"] == "done":
            return
        ctx = run_apply.load_context(run, (db_groups.get_by_id(snapshot["group_id"]) or {}).get("project_id"), None, jobs)
        stop.reset_node(ctx, node, "lease_expired")
        run_apply.settle_run(ctx)  # command candidates preserve the step target set.
    try:
        # a lease-expired attempt is invalidated under the Stop gate's exclusive hold, as a Stop and a failed
        # worktree are (no side effect of its token runs across the commit).
        with fencing.exclusive(snapshot["group_id"], own_ok=True):
            with_flow_guard(snapshot["group_id"], body)
    except Exception:
        log.exception("Graph execution recovery failed for %s", snapshot["exec_id"])
        return  # A failed transaction never dispatches its jobs.
    for exec_id in judged:
        try:
            from flowgate.flow.card.settings.review import assigned_entries
            assigned_entries.approve_judged(snapshot["group_id"], exec_id)
            settle(snapshot["group_id"])
        except Exception:  # noqa: BLE001 — the next run read takes the closed loop again
            log.exception("Graph judged review not approved for %s", exec_id)
    # Outside the exclusive fence and Flow transaction, before replaying deferred jobs.
    # Keep this even when the invalidated attempt has no node (or the node is done).
    for attempt_id in invalidated:
        workspace.cleanup(attempt_id)
    for job in jobs:
        try:
            job()
        except Exception as exc:
            log.exception("Graph execution replay failed for %s", snapshot["exec_id"])
            try:
                start_failed(snapshot["exec_id"], exc)
            except Exception:
                log.exception("Graph replay failure could not be recorded for %s", snapshot["exec_id"])


def settle(flow_id):
    from flowgate.flow.card.settings.runtime.run_reads import settle_graph_run
    settle_graph_run(flow_id)


def result_refused(run, kind, payload):
    """inside the result binder's guard: a stopping run binds nothing, nor does a registration made with the
    token of an attempt that may not write any more. Recorded."""
    if fencing.run_refused(run, "result_" + kind, doc_id=payload.get("doc_id")):
        return True
    return kind == "inbox_registered" and fencing.token_refused(payload.get("token_id"), "result_" + kind)


def manual_git_blocker(run_id):
    """: what keeps a person's manual merge off the Flow's worktree, or None. Read only: a
    requested/running execution, a run-end hand-off of a running / paused run, an approved result's merge into the
    Flow's branch (pending / integrating). An open manual or gate node alone (an attempt without an execution) and a
    failed integration waiting for a person do not block."""
    if ledger.working(run_id):
        return "graph_execution_active"
    run = run_store.run_by_id(run_id) or {}
    if run.get("status") in (run_store.RUNNING, run_store.PAUSED) and ledger.handing_off(run_id):
        return "graph_execution_handoff"
    if result_merge.in_progress(run_id):
        return "graph_integration_active"
    return None


def _settle():
    from flowgate.flow.graph.run.execution import settle
    return settle


def _published():
    from flowgate.flow.graph.time_machine import published
    return published


def execution_wire(run_id, flow_id, attempt_id=None):
    """The execution counts of a run read (``scheduling.wire``); the run read itself (no attempt) also tells
    the Flow's line branches the Flow branch does not hold (``lines.wire``)."""
    out = scheduling.wire(run_id, flow_id, attempt_id)
    if attempt_id is None:
        from flowgate.flow.graph.run.execution import lines
        out.update(lines.wire(run_id, flow_id))
    return out


def reworked_since_rejection(doc_id, after_rework=False):
    from flowgate.flow.card.settings import test_cycle
    from flowgate.workspace.document.repository import documents
    return test_cycle.reworked_since_rejection(documents.get_by_id(doc_id), after_rework)


def cases_judged(exec_id):
    """The test card's review execution ``exec_id`` ended without a verdict and left no case to judge."""
    from flowgate.flow.card.settings.review import assigned_entries
    row = ledger.get(exec_id)
    run = run_store.run_by_id(row["run_id"]) if row else None
    return bool(run) and assigned_entries.cases_judged_by(run["group_id"], exec_id)


def _lost_after_judging(snapshot):
    """A lost review execution whose test card has every case judged: its card is approved, never started again. A Stop
    asked for it, or anything that cannot be read, answers False (the card is reset as before)."""
    if snapshot["status"] != "running" or snapshot["kind"] != "review" or snapshot.get("cancel_requested_at") \
            or not snapshot.get("lease_expires_at") or snapshot["lease_expires_at"] > ledger.now():
        return False
    from flowgate.flow.card.settings.review import assigned_entries
    try:
        return assigned_entries.cases_judged_by(snapshot["group_id"], snapshot["exec_id"], stopped=True)
    except Exception:  # noqa: BLE001
        log.warning("Graph lost review not judged for %s", snapshot["exec_id"], exc_info=True)
        return False


def _command_cards():
    from flowgate.card_commands import engine
    return engine


_ACTIONS = {
    # The join card's opening (its merge requested) and the line documents it hands the next card
    "join_open": join_card.open_join, "join_documents": join_card.handed_documents,
    # A source card open again after a rewind: its work is put into the source again
    "source_card_open": source_rerun.open_card,
    "start_node_commands": lambda job: _command_cards().start_from_run(job),
    "command_card_wire": lambda flow_id, node_key: _command_cards().wire(flow_id, node_key),
    # a discarded card's commands: asked to end inside the discard's transaction, their workers told after it
    "ask_cancel_card_commands": lambda flow_id, node_key: _command_cards().ask_cancel_card(flow_id, node_key),
    "cancel_card_commands": lambda asked: _command_cards().cancel_asked(asked),
    "manual_git_blocker": manual_git_blocker,
    "admission": scheduling.admission, "admit": scheduling.admit, "legacy_acquire": scheduling.legacy_acquire,
    # a base update's group lease, taken inside the Flow guard
    "guarded_lease": scheduling.guarded_lease,
    # a refused start that only repeated a start of the same execution (no refusal record)
    "duplicate_start": scheduling.duplicate_start,
    "execution_wire": execution_wire, "opening": scheduling.opening, "can_open": scheduling.can_open,
    "prepare_workspace": workspace.prepare,
    "map_token": map_token, "validate_write": validate_write, "loop_state": loop_state,
    # a no-review card's answer rework loop (its gate stops it passed after the rework)
    "answer_rework_only": answer_rework_only,
    # a rejected test card whose scenario is already reworked: its loop starts with the review
    "reworked_since_rejection": reworked_since_rejection,
    # a test card's review that ended without a verdict and left no case to judge: no review AI is called again
    "cases_judged": cases_judged,
    "settle": settle, "request_write": request_write, "request_hop": request_hop, "request_loop": request_loop,
    # the review assignment's locked loop request and the explicit command's new attempt.
    "request_loop_locked": request_loop_locked, "request_result_recovery": request_result_recovery,
    "reopen_attempt": reopen_attempt, "command_fence": command_fence,
    # The draft confirmation's started cards that go back to pending instead of refusing it (``revision``).
    "definition_releases": lambda flow_id, nodes, edges: _revision().definition_releases(flow_id, nodes, edges),
    "release_cards": lambda flow_id, project_id, keys, actor, jobs: _revision().release_cards(
        flow_id, project_id, keys, actor, jobs),
    # an idle run's draft save adoption — its read only check, with the cards it would put back to pending
    # (``confirm.adopt_saved_draft``).
    "draft_adoption_releases": lambda group: _revision().draft_adoption_releases(group),
    # an explicit command requests a card's spent result review again (``run_service``).
    "rerequest_review": command.rerequest_review,
    "launch": launch, "finish": finish, "transition": transition, "heartbeat": heartbeat,
    "working": ledger.working, "start_failed": start_failed, "write_failure": write_failure,
    "instruction_continuation_due": instruction_continuation_due,       # T-A1
    "provider_failure_retry_due": provider_failure_retry_due,           # 
    "write_failure_detail": write_failure_detail,                       # 
    "report_refused": fencing.report_refused, "node_refused": fencing.node_refused, "result_refused": result_refused,
    "execution_attempt": fencing.execution_attempt, "handoff_end": handoff_end, "node_hold": node_hold,
    # an approved code node is done once its result is merged into the Flow's branch.
    "resume_approval": command.resume_approval, "continue_approval": command.continue_approval,
    # WP-3: a person's decision on an idle run opens the next cards, the run woken first.
    "approval_wakes": command.approval_wakes, "wake_approval": command.wake_approval,
    "defer_done": result_merge.defer_done, "integration_waiting": result_merge.integration_waiting,
    "integration_wire": result_merge.integration_wire, "retry_integrations": result_merge.retry_integrations,
    # the earlier attempts' uncommitted changes the node's attempt did not take (the run read).
    "uncarried_wire": workspace.uncarried_wire,
    "hold_command": result_merge.hold_command, "propagation_held": result_merge.propagation_held,
    # the Flow's held node keys, never opened (``run_apply.read_run_state`` -> ``RunState.held``).
    "held_nodes": lambda flow_id: _discard().not_openable(flow_id),
    # The Flow's discarded node keys (``RunState.discarded``): never opened, never waited for.
    "discarded_nodes": lambda flow_id: _discard().discarded(flow_id),
    # The cards a rewind from which is refused: their join is merged into the target branch or pushed (the run read).
    "published_nodes": lambda run_id, flow_id: _published().nodes(run_id, flow_id),
    # gates waiting for a round split after an abandoned recovery, never opened either (not a Hold).
    "opening_held": lambda flow_id: _settle().opening_held(flow_id),
    # (T-2): a run read's idle reason, a stored ``waiting_approval`` read as waiting_confirm /
    # needs_intervention (never converted).
    "idle_reason_read": lambda run: _settle().read_idle_reason(run),
    # an unfinished Graph Time Machine operation refuses a step / full command (``run_service``).
    "time_machine_refusal": lambda flow_id: _time_machine().require_no_operation(flow_id),
    # a chat call while the Flow's run is locked: taken as a read call (``token_service.card_holds_flow``), or the
    # wake-up call of a card run's chat refused (``token_service.resolve_chat_call_access``).
    "chat_run_locked": editing.chat_run_locked,
    "chat_source_refusal": editing.chat_source_refusal,
    "chat_read_observation": editing.chat_read_observation,
    # the subflow cards of a project's Flows with their counts and state, for the project tree.
    "subflow_tree": lambda project_id, flow_ids: _subflow_tree().of_project(project_id, flow_ids),
    # a card whose run state changed is put back into the Flow's draft when a save left it out.
    "node_state_changed": lambda ctx, node_key, to_status: _draft_restore().on_node_state(ctx, node_key, to_status),
}
