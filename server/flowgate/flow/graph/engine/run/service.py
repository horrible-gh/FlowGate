"""Run Coordinator (execution service, the earlier implementation /, the plan S5).

Start, stop and resume each run in one Flow guard; the checks come first and write nothing (the
order of the earlier implementation / fixes which error wins). Policies come from the run's snapshot only.
Until the design is answered every policy is ``undecided``, so a start is refused with
``run_policy_undecided`` naming the policies this revision needs.

a run read also tells the run band how many approved cards' propagations wait
for the run to go on (``pending_propagation_count`` / ``pending_node_keys``: "멈춤 · 다음 카드 N개 대기")
and each node run whether its card waits for a person's approval (``awaiting_approval``,
``node_approval``). the earlier implementation revision: a bound root is existing input accepted by Run, including a rejected
root. Its card becomes done and propagates approved without changing the document's review status.

each node run also tells the stage of its card run (``stage``: ``instruction`` while the
card's instruction AI writes its instruction, ``result`` while its run AI writes the result) and the instruction
the card run uses (``instruction_doc_id``).

a Flow keeps one run — ``running``, ``paused`` or ``idle`` (``idle_reason``) — and a finished
run stays idle (completed) and goes on with the next command. A command is ``step`` (open the run candidates of the
moment; what they make runnable waits for the next command) or ``full`` (go on opening until no candidate is left):
``POST /flows/{flow_id}/runs`` and ``POST /runs/{run_id}/resume`` take it as ``mode``. ``POST /runs/{run_id}/pause``
is Pause (running -> paused, open nodes keep their tokens and their work, the Flow stays locked; the earlier implementation's behaviour, moved
from ``/stop`` by the earlier implementation). ``POST /runs/{run_id}/stop`` is the earlier implementation's Stop (``run_state_ports.stop``: stopping, then idle with
the reason ``stopped`` once the AI processes ended). A run read tells the command (``mode``), the idle reason and each
node's attempt.
Which command a run goes on with, what it records and whether a run goes on after a step are ``flowgate.flow.graph.run``'s
(``run_state_ports``); this module keeps the order of the steps. The run that goes on must hold its Flow (one run per
Flow): a run written before migration 151 that completed gave the Flow up and takes it back only when no other run
holds or follows it.

each node run tells whether its card is held (``hold``, ``graph_execution_hooks`` ``held_nodes``).
A held root-bound input is not marked done at the run start either (``_take_root_binding``): it
stays ``pending``, no propagation is recorded and nothing follows it. Released, nothing happens until the next step /
full command, which marks the root input done and records its approved propagation,
then goes on as the start would have — never an ordinary opening of the R / B card
(``run_apply.read_run_state`` keeps such a node out of every opening).

each node run also tells whether its card is running now (``node_running``): the running lock the
card settings and a card title save use (``card_settings_ports.node_running`` — open in the active run, or in review while
the card's AI review works on its result). The Canvas closes a card's title edit by it instead of judging it again.

(NR the earlier change): a node run awaiting approval also tells why its result was not
approved automatically (``approval_wait_reason``, B-2; null otherwise — ``awaiting_approval`` and the card approval API's
409 are judged as before); a run read and a Resume first follow the AI cards whose run-end stage was lost
(``card_settings_ports.reconcile_stage``, B-3, outside the Flow guard). The run answered to a user no longer tells whether that
user may approve its cards (``viewer.can_approve``, B-6): the earlier change the earlier implementation (T-3) removed the card approval, its port
and that field (``with_viewer``).

(T-2): no card awaits a person's approval (``awaiting_approval`` is always false, kept for the
readers T-3 / T-5 remove). Each node run tells instead whether its card is in intervention (``intervention``:
``{"kind": "needs_intervention" | "system_error", "reason": …}`` of a general card in review that nothing completes,
null otherwise — ``node_approval.intervention``), with the latest recorded reason as ``approval_wait_reason``. A run
read's ``idle_reason`` is the run's reason as read: a run idle before T-2 stores ``waiting_approval``, told as
``waiting_confirm`` (a gate open for its decision) or ``needs_intervention`` (``graph_execution_hooks``
``idle_reason_read``) and never converted.

flowgate.v02.0125 T#1 (Q #544, 0005-NR §3.5 / §4.1): a step / full command given its mode (the menu's 다음 단계 / 전체
실행) is also the person's explicit re-review request of a card whose result review count was spent on a revision no
review answered yet (``needs_intervention``, ``review_not_passed:review_count_exhausted``): after its guard and its
stage reconciliation it asks ``card_settings_ports.command_review``. A run read never asks it.

node_running_cause accompanies the run read lock;
unknown ownership detail preserves a true lock and never aborts the read.
"""
from __future__ import annotations

import contextlib
import logging
from datetime import datetime, timezone
from typing import Iterable, Optional

from flowgate.flow.graph.model.frontier import MODE_FULL, MODE_STEP, RunEvent, resolve
from flowgate.flow.graph.model.run_policies import (
    PolicyUndecided,
    RULE_REF,
    policies_of,
    required_policies,
    undecided_for,
)
from flowgate.flow.graph.store import definition_store, run_store
from flowgate.flow.graph.model.root_binding import bindable_starts

from flowgate.flow.graph.ports import card_settings_ports, run_state_ports
from flowgate.flow.graph.engine.nodes import approval as node_approval, dispatch as node_dispatch
from flowgate.flow.graph.engine.run import result_binder
from flowgate.flow.graph.engine.engine_router import Ownership, read_ownership
from flowgate.flow.graph.engine.errors import GraphApiError
from flowgate.flow.graph.canvas.flow_guard import with_flow_guard
from flowgate.flow.graph.engine.graph_service import new_key, require_writable
from flowgate.flow.graph.engine.run.policy_snapshot import check_active_runs, policy_set_for_run
from flowgate.flow.graph.engine.run.apply import RunContext, apply_decision, dispatch_block, emit_node_state, emit_run_status, load_context
from flowgate.flow.graph.engine.run.apply import START_FAILURE_KEY, start_failure_of
from flowgate.flow.graph.engine.run.apply import read_run_state, settle_run

_log = logging.getLogger(__name__)
RUN_ID_PREFIX = "run_"
_restore_checked = False


def _restore_check_once() -> None:
    """try every active run's snapshot once per process (log only)."""
    global _restore_checked
    if _restore_checked:
        return
    _restore_checked = True
    try:
        check_active_runs()
    except Exception:  # noqa: BLE001
        _log.exception("graph run policy restore check failed")


def run_jobs(jobs: list) -> None:
    """Post-commit jobs: after the guard released, best effort."""
    for job in jobs:
        try:
            job()
        except Exception:  # noqa: BLE001
            _log.exception("graph run post-commit job failed")


def _ownership_error(flow_id: str, own: Ownership) -> GraphApiError:
    if own.state == "unassigned":
        return GraphApiError(409, "flow_unassigned", {"flow_id": flow_id})
    if own.state == "v01":
        return GraphApiError(409, "flow_owned_by_v01", {
            "flow_id": flow_id, "ownership": "v01", "sequence_root_doc_id": own.sequence_root_doc_id})
    return GraphApiError(409, "flow_ownership_conflict", {
        "flow_id": flow_id, "ownership": own.state, "sequence_root_doc_id": own.sequence_root_doc_id,
        "graph_revision_no": definition_store.latest_revision_no(flow_id)})


def _undecided(flow_id: str, revision_no: int, missing: list[dict]) -> GraphApiError:
    return GraphApiError(409, "run_policy_undecided",
                         {"flow_id": flow_id, "revision_no": revision_no, "undecided_policies": missing})


def _missing(ctx: RunContext, entries: dict, extra: frozenset = frozenset()) -> list[dict]:
    """``undecided_for``; ``extra`` adds what one step needs on top (gate: ``gate_node``)."""
    required = required_policies(ctx.revision, (ctx.binding or {}).get("node_key"))
    return undecided_for(required | set(extra), entries)


def start_run(group: dict, user_id: str, revision_no: Optional[int], mode: Optional[str] = None,
              command_request_id: Optional[str] = None, *, recovery=None) -> dict:
    """``POST /flows/{flow_id}/runs`` -> 201 ``{"run": …}``.

    the step / full command (``mode``; a new run: ``full`` when not given). The Flow's paused or idle run
    goes on with the command instead of a second run (as ``resume`` with a mode; with no mode, its own command). A
    running run, or a requested revision other than the run's or latest, stays 409 ``run_already_active``.
    the guarded command adopts the latest confirmed revision only when no attempt is active."""
    flow_id, project_id = group["group_id"], group.get("project_id")
    require_writable(flow_id)
    _restore_check_once()
    jobs: list = []

    def body() -> dict:
        require_writable(flow_id)
        own = read_ownership(flow_id)                                             # 1–3 assignment
        if own.state != "graph":
            raise _ownership_error(flow_id, own)
        if command_request_id is not None:
            prior = run_store.command_request_of(flow_id, command_request_id)
            if prior is not None:
                params = {"flow_id": flow_id, "command_request_id": command_request_id}
                if prior["state"] == "void":
                    raise GraphApiError(409, "command_request_voided", params)
                if prior["mode"] != mode or prior["actor_user_id"] != user_id:
                    raise GraphApiError(409, "command_request_conflict", params)
                return {"run": run_payload(prior["run_id"], with_nodes=True),
                        "command": _command_identity(prior, replayed=True)}
        _refuse_time_machine(flow_id)                                             # 
        if recovery is None:
            from flowgate.flow.graph.run.recovery.store import refuse_pending
            refuse_pending(flow_id)
        if recovery is not None:
            replay = recovery.before()
            if replay is not None:
                return replay
        active = run_store.current_run(flow_id)                                    # 4 active run
        if active is not None:
            if active["status"] not in (run_store.PAUSED, run_store.IDLE) or (
                    revision_no is not None and revision_no not in (
                        int(active["revision_no"]), definition_store.latest_revision_no(flow_id))):
                raise GraphApiError(409, "run_already_active",
                                    {"flow_id": flow_id, "run_id": active["run_id"], "status": active["status"]})
            _hold_flow(active)
            command_seq = _go_on(group, active, user_id, mode, "user_command", None, jobs)
            if recovery is not None:
                recovery.continued(active)
            result = {"run": run_payload(active["run_id"], with_nodes=True)}
            return record(result, active["run_id"], command_seq, "user_command")
        number = revision_no if revision_no is not None else definition_store.latest_revision_no(flow_id)
        if number is None or definition_store.revision(flow_id, number) is None:  # 5 revision
            raise GraphApiError(404, "revision_not_found", {"flow_id": flow_id, "revision_no": revision_no})
        snapshot = policy_set_for_run(flow_id)                                    # 6 policy
        policies = policies_of(snapshot["entries"])
        probe = load_context({"run_id": "", "group_id": flow_id, "revision_no": number, "status": "running",
                              "last_event_seq": 0, "started_by": user_id}, project_id, user_id, jobs)
        missing = _missing(probe, snapshot["entries"])
        if missing:
            raise _undecided(flow_id, number, missing)
        root = probe.root_document() if probe.binding else None                 # 7 bound document
        if probe.binding and (root is None or probe.binding["node_key"] not in bindable_starts(
                probe.revision, probe.binding.get("doc_type"))):
            raise GraphApiError(409, "root_binding_lost", {"flow_id": flow_id, "node_key": probe.binding["node_key"],
                                                           "doc_id": probe.binding["doc_id"]})
        command = mode or MODE_FULL
        run = run_store.create_run(new_key(RUN_ID_PREFIX, set()), flow_id, number, user_id, snapshot,
                                   probe.revision, command)
        ctx = load_context(run, project_id, user_id, jobs)
        if recovery is not None:
            recovery.created(ctx)
        command_seq = emit_run_status(ctx, None, "running", "user_start")
        try:
            _take_root_binding(ctx, policies, root)
            d = resolve(ctx.revision, read_run_state(ctx), RunEvent("start"), policies)
            run_state_ports.record_step_targets(ctx, command, d)
            apply_decision(ctx, d)
        except PolicyUndecided as exc:                                            # E-21 (defence)
            raise _undecided(flow_id, number, [{"policy": exc.key, "rule_ref": RULE_REF[exc.key]}])
        return record({"run": run_payload(ctx.run_id, with_nodes=True)}, ctx.run_id, command_seq, "user_start")

    def record(result: dict, run_id: str, command_seq: int, cause: str) -> dict:
        if command_request_id is not None:
            run_store.insert_command_request(flow_id, command_request_id, run_id, command_seq, mode, cause, user_id)
            result["command"] = {"command_request_id": command_request_id, "run_id": run_id,
                                 "command_seq": command_seq, "replayed": False}
        return result

    from flowgate.flow.graph.run.execution import fencing
    fence = fencing.exclusive(flow_id) if recovery is not None else _command_fence(flow_id)
    with fence:
        result = with_flow_guard(flow_id, body)
    run_jobs(jobs)
    return answer_after_jobs(result, project_id, jobs, with_nodes=True)


def _command_identity(row: dict, *, replayed: bool) -> dict:
    return {"command_request_id": row["command_request_id"], "run_id": row["run_id"],
            "command_seq": row["command_seq"], "replayed": replayed}


def command_lookup(group_id: str, cid: str) -> dict:
    """Registry SELECT only: no guard, reconciliation, settlement or run read."""
    row = run_store.command_request_of(group_id, cid)
    if row is None:
        return {"found": False}
    if row["state"] == "void":
        return {"found": False, "voided": True}
    return {"found": True, "run_id": row["run_id"], "command_seq": row["command_seq"],
            "mode": row["mode"], "cause": row["cause"], "accepted_at": row["created_at"]}


def void_command(group_id: str, cid: str, user_id: str) -> dict:
    def body() -> dict:
        row = run_store.command_request_of(group_id, cid)
        if row is None:
            run_store.insert_command_void(group_id, cid, user_id)
        elif row["state"] == "accepted":
            return {"voided": False, **command_lookup(group_id, cid)}
        elif row["actor_user_id"] != user_id:
            raise GraphApiError(409, "command_request_conflict", {"flow_id": group_id, "command_request_id": cid})
        return {"voided": True}
    return with_flow_guard(group_id, body)


def answer_after_jobs(result: dict, project_id: Optional[str], jobs: list, with_nodes: bool) -> dict:
    """(TR review): a command answers the run as its post-commit jobs left it. The
    guarded answer is built before those jobs run (a lost stage's reconciliation, a reused instruction's review
    assignment, ``stage_assignment.proceed``) and before the settlement after them, so it told the reason of the moment
    before (``no_targets``) and the stage assignments of the attempt the command replaced — and the client puts the
    answer in its run state at once. With jobs run, the run is settled (``settle_if_needed``, as a run read settles it)
    and read again; a failed read keeps the guarded answer."""
    run = result.get("run") if isinstance(result, dict) else None
    if not jobs or not isinstance(run, dict) or not run.get("run_id"):
        return result
    try:
        settle_if_needed(run["flow_id"], project_id)
        now = run_payload(run["run_id"], with_nodes)
    except Exception:  # noqa: BLE001 — the command is done; its guarded answer is told
        _log.warning("graph run command answer read failed run=%s", run.get("run_id"), exc_info=True)
        return result
    return {**result, "run": now} if now is not None else result


def _command_fence(flow_id: str):
    """(L-2, T): an explicit command that replaces a node's attempt (``REOPEN_NEW_ATTEMPT``) takes
    the Flow's Stop gate exclusively before its Flow guard (``graph_execution_hooks`` ``command_fence``) — the lock
    order of every attempt replacement; any other command takes no fence."""
    from flowgate.flow.graph.ports import graph_execution_hooks
    return graph_execution_hooks.call("command_fence", flow_id) or contextlib.nullcontext()


def _go_on(group: dict, run: dict, user_id: str, mode: Optional[str], cause: str, reason: Optional[str],
           jobs: list) -> int:
    """A paused or idle run goes on: reconcile -> running (its new command recorded first,
    so the run status event tells it) -> re-dispatch -> drain -> run candidates. The command is
    ``run_state_ports.command_of``'s: a new one (``mode`` given, or an idle run) or, for a paused run with no mode,
    its own (a step keeps its targets). Inside the run's Flow guard; ownership and the Flow checked by the caller."""
    from flowgate.flow.graph.run.recovery.store import refuse_pending
    refuse_pending(group["group_id"])
    run_id, from_status = run["run_id"], run["status"]
    adopted = run_state_ports.adopt_revision(group, run, user_id, jobs)
    entries = run_store.policy_entries(run_id)
    policies = policies_of(entries)                                              # 3 (E-33 -> 500)
    ctx = load_context(run, group.get("project_id"), user_id, jobs)
    missing = _missing(ctx, entries)                                             # 4 (defence)
    if missing:
        raise _undecided(run["group_id"], int(run["revision_no"]), missing)
    if not adopted and from_status == run_store.IDLE and run.get("idle_reason") == "completed":
        # a completed definition only acknowledges the command. Do not reconcile,
        # re-dispatch, settle/cleanup or reapply a gate's already recorded result.
        return emit_run_status(ctx, run_store.IDLE, run_store.IDLE, cause, reason)
    command = run_state_ports.command_of(run, mode)                              # None: the paused command goes on
    if adopted and command is None:
        command = run.get("run_mode") or MODE_FULL
    try:
        from flowgate.flow.graph.ports import graph_execution_hooks
        # A completion repaired here consumes this step; its newly enabled successors
        # belong to the next step. Independent candidates already runnable remain in scope.
        before_repair = {r["node_key"]: r["status"] for r in run_store.node_runs(run_id)}
        initial_targets: set = set()
        if command == MODE_STEP:
            from dataclasses import replace
            prospective = replace(read_run_state(ctx), mode=MODE_STEP, step_targets=None)
            initial_targets = set(resolve(ctx.revision, prospective, RunEvent("command"), policies).open)
        ctx.command_pending = True  # this explicit command owns any reconciled approval
        result_binder.reconcile_links(ctx, policies)                             # 5-1 while paused / idle
        repaired = {r["node_key"] for r in run_store.node_runs(run_id)
                    if r["status"] == "done" and before_repair.get(r["node_key"]) in ("open", "review")}
        ctx.command_pending = False
        flow_id = run["group_id"]
        jobs.append(lambda: card_settings_ports.reconcile_stage(flow_id))        # B-3, after the guard
        if mode is not None:
            # (Q #544): the person's explicit step / full command (a mode given: the menu's
            # 다음 단계 / 전체 실행) asks again for the review of a card whose review count was spent on a revision no
            # review answered — after the reconciliation (its RC-1 consumes a stopped loop's verdict first), outside
            # the guard as a card stage step is. Only here: a run read, F5 and every automatic path never ask it. The
            # command's own scope (``record_command`` / ``record_step_targets``) is not widened by it.
            jobs.append(lambda: card_settings_ports.command_review(flow_id, run_id))
        # the integrations that wait (pending / integrating / failed) go first. Asked after the commit in
        # attempt order; until the drain has asked each of them the command holds — its re-dispatch, drain and
        # openings follow in ``go_on_command`` from the state of that moment (the Git work stays outside the guard).
        held = bool(graph_execution_hooks.call("retry_integrations", ctx))
        if run_store.set_run_status(run_id, from_status, run_store.RUNNING) != 1:
            raise AssertionError("resume missed its run")
        ctx.run["idle_reason"] = None
        if command is not None:
            run_state_ports.record_command(ctx, command)
            if command == MODE_STEP and repaired:
                targets = sorted(initial_targets | repaired)
                if run_store.set_run_command(run_id, MODE_STEP, targets) != 1:
                    raise AssertionError("completion repair missed its step")
                ctx.run["step_node_keys"] = targets
        command_seq = emit_run_status(ctx, from_status, run_store.RUNNING, cause, reason)
        if held:
            graph_execution_hooks.call("hold_command", ctx, command)
            return command_seq
        go_on_command(ctx, command, policies)
        return command_seq
    except PolicyUndecided as exc:                                                # E-21 (defence)
        raise _undecided(run["group_id"], int(run["revision_no"]),
                         [{"policy": exc.key, "rule_ref": RULE_REF[exc.key]}])


def go_on_command(ctx: RunContext, command: Optional[str], policies) -> None:
    """The second half of ``_go_on``, inside the run's Flow guard: re-dispatch -> drain -> run candidates (a step
    records its targets). the earlier implementation: also the end of a command's integration hold, once its waiting integrations were
    asked (``flowgate.flow.graph.run.result.merge``). the earlier implementation: a bound node its Hold kept pending at the start takes its
    input completion first, once released (``_take_root_binding``, the earlier implementation revision).

    (NR): after the re-dispatch of the open nodes a new command
    (``command`` given) asks for each node in review whether its card's spent result review is requested again
    (``_rerequest_reviews``); the cards it requested are the step's targets with what the decision opens."""
    run_id = ctx.run_id
    _take_root_binding(ctx, policies)
    for row in run_store.node_runs(run_id):                                      # 5-3 re-dispatch
        if row["status"] == "review" and node_dispatch.report_rerun(ctx, row):
            # F134: a TEST card whose server report was rejected — nobody can rewrite that report, so the command
            # runs the test again: the attempt is replaced (its scenario and report stay the card's) and the new
            # attempt starts at the test run. Judged again inside ``reopen_attempt`` (fence, Hold, work in flight).
            from flowgate.flow.graph.ports import graph_execution_hooks
            graph_execution_hooks.call("reopen_attempt", ctx, row, rerun=True)
            continue
        kind = node_dispatch.redispatch_kind(ctx, row) if row["status"] == "open" else None
        if kind == node_dispatch.REOPEN:
            # (L-2 REOPEN_NEW_ATTEMPT): an assigned attempt's wait or failure — the attempt is
            # invalidated and the node opened again as a new attempt (resolved anew), inside this guard and under the
            # exclusive Stop gate the command's entry took (``_command_fence``); judged again there.
            from flowgate.flow.graph.ports import graph_execution_hooks
            graph_execution_hooks.call("reopen_attempt", ctx, row)
            continue
        if kind == node_dispatch.REDISPATCH:
            dispatch = node_dispatch.dispatch(ctx, row["node_key"])
            run_store.set_dispatch(run_id, row["node_key"], dispatch)
            emit_node_state(ctx, row["node_key"], "open", "open", "redispatched",
                            row.get("result_doc_id"), dispatch)
    recovered = list(ctx.run.get("step_node_keys") or ()) if command == MODE_STEP else []
    rerequested = (_rerequest_reviews(ctx) if command is not None else []) + recovered
    event = RunEvent("resume" if command is None else "command")
    d = resolve(ctx.revision, read_run_state(ctx), event, policies)
    if command is not None:
        run_state_ports.record_step_targets(ctx, command, d, rerequested)
    apply_decision(ctx, d)


def _rerequest_reviews(ctx: RunContext) -> list[str]:
    """(NR): inside the explicit command's Flow guard, the node keys whose result
    review the command requested again — every node in review is asked (``graph_execution_hooks``
    ``rerequest_review``, as ``reopen_attempt`` is for an open node); the v0.2 card stage judges which may be and writes
    it (NR). No handler: none. The node stays in review; nothing else of the run changes here."""
    from flowgate.flow.graph.ports import graph_execution_hooks
    return [row["node_key"] for row in run_store.node_runs(ctx.run_id)
            if row["status"] in ("open", "review") and graph_execution_hooks.call("rerequest_review", ctx, row)]


def _refuse_time_machine(flow_id: str) -> None:
    """while a Graph Time Machine operation of the Flow is unfinished (started, its Git applied, or partially
    failed), a step / full command is refused (409 ``graph_time_machine_in_progress``). Inside the command's guard;
    the v0.2 judgement is ``flowgate.flow.graph.time_machine``'s (``graph_execution_hooks`` ``time_machine_refusal``)."""
    from flowgate.flow.graph.ports import graph_execution_hooks
    graph_execution_hooks.call("time_machine_refusal", flow_id)


def _hold_flow(run: dict) -> None:
    """one run per Flow: the run that goes on holds its Flow (``active_group_id``). A run written before
    migration 151 that completed gave the Flow up (NULL); it takes the Flow back — this run only, under the unique
    ``idx_graph_runs_active`` — when no run holds the Flow and no later run of the Flow follows it. Any other is
    refused as a start is (409 ``run_already_active``, naming the run that holds or follows). Inside the Flow guard."""
    flow_id = run["group_id"]
    if run.get("active_group_id") == flow_id:
        return
    holder = run_store.active_run(flow_id)
    if holder is None:
        latest, _total = run_store.list_runs(flow_id, 1, 0)
        holder = latest[0] if latest and latest[0]["run_id"] != run["run_id"] else None
    if holder is not None:
        raise GraphApiError(409, "run_already_active",
                            {"flow_id": flow_id, "run_id": holder["run_id"], "status": holder["status"]})
    if run_store.claim_flow(run["run_id"], flow_id) != 1:
        raise AssertionError("resume missed its Flow")
    run["active_group_id"] = flow_id


def _take_root_binding(ctx: RunContext, policies: dict, root: Optional[dict] = None) -> None:
    """the bound input is marked done (``_root_bound_start``) while it is ``pending`` and
    has not been bound yet — at the run start, or at the first command after its Hold is released. A held one stays
    pending (the Hold bounds this as it bounds an opening); a root lost by then is refused as at the start (409
    ``root_binding_lost``)."""
    if ctx.binding is None:
        return
    key = ctx.binding["node_key"]
    row = next((r for r in run_store.node_runs(ctx.run_id) if r["node_key"] == key), None)
    if row is None or row["status"] != "pending" or int(row.get("root_bound") or 0) == 1:
        return
    from flowgate.flow.graph.ports import graph_execution_hooks
    if key in frozenset(graph_execution_hooks.call("held_nodes", ctx.flow_id) or ()):
        return
    root = root if root is not None else ctx.root_document()
    if root is None:
        raise GraphApiError(409, "root_binding_lost", {"flow_id": ctx.flow_id, "node_key": key,
                                                       "doc_id": ctx.binding["doc_id"]})
    _root_bound_start(ctx, root, policies)


def _root_bound_start(ctx: RunContext, root: dict, policies: dict) -> None:
    """Run accepts the bound root as input, regardless of its review status.

    The input consumes neither approval nor a Step; only its card becomes done. The document's
    review status stays unchanged, and the existing approved propagation opens the first work card.
    """
    key, doc_id = ctx.binding["node_key"], root["doc_id"]
    to = "done"
    if run_store.set_root_bound(ctx.run_id, key, to, doc_id) != 1:
        raise AssertionError(f"root bound start missed node {key}")
    seq = emit_node_state(ctx, key, "pending", to, "root_bound_start", doc_id)
    run_store.insert_propagation(ctx.run_id, seq, key, "approved", "pending")


def _guarded_run(run_id: str, body_of, command: bool = False, project_id: Optional[str] = None) -> dict:
    """Stop / resume: ``flow_id`` from outside the guard picks the guard only. ``command`` (resume):
    the explicit command's fence first (``_command_fence``), and its answer read once its jobs ran
    (``answer_after_jobs``)."""
    outside = run_store.run_by_id(run_id)
    if outside is None:
        raise GraphApiError(404, "run_not_found", {"run_id": run_id})
    flow_id = outside["group_id"]
    jobs: list = []

    def body() -> dict:
        require_writable(flow_id)
        run = run_store.run_by_id(run_id)                                        # re-read after the bump
        if run is None:
            raise GraphApiError(404, "run_not_found", {"run_id": run_id})
        assert run["group_id"] == flow_id
        return body_of(run, jobs)

    with (_command_fence(flow_id) if command else contextlib.nullcontext()):
        result = with_flow_guard(flow_id, body)
    run_jobs(jobs)
    return answer_after_jobs(result, project_id, jobs, with_nodes=False) if command else result


def pause_run(group: dict, run_id: str, reason: Optional[str], user_id: str) -> dict:
    """``POST /runs/{run_id}/pause`` (P0008 S5-5, L0009 §2.6.7) — 0061 T#2: Pause (running -> paused). Nothing new
    opens and every propagation waits; open nodes keep their tokens and their work goes on; the run keeps its Flow
    (locked). Resume recomputes the candidates. 0061 T#7 moved it here from ``/stop``. F57-3 (Q-7): an idle run whose
    card's question an AI holds pauses too (idle -> paused); any other idle run is 409 ``run_not_running``."""
    require_writable(group["group_id"])

    def body_of(run: dict, jobs: list) -> dict:
        entry = run["status"]
        # F57-3 (0057 0001-R 4.3.2, Q-7): an idle run whose card's question an AI holds now (the run read's
        # ``qa_responding``, "실행 중 · Q 답변 중") pauses too — the answer is still taken, but the card's rework and the
        # next step wait for 재개 (a paused run is never woken, ``question_loop``), as a running run's Pause does.
        if entry == run_store.IDLE and qa_responding_nodes(run_id, run["group_id"]):
            _hold_flow(run)                                                   # one run per Flow, as a resume holds it
        elif entry != run_store.RUNNING:
            raise GraphApiError(409, "run_not_running", {"run_id": run_id, "status": entry})
        if run_store.set_run_status(run_id, entry, run_store.PAUSED) != 1:
            raise AssertionError("pause missed its run")
        ctx = load_context(run, group.get("project_id"), user_id, jobs)
        emit_run_status(ctx, entry, run_store.PAUSED, "user_pause", reason)
        return {"run": run_payload(run_id, with_nodes=False)}

    return _guarded_run(run_id, body_of)


def stop_run(group: dict, run_id: str, reason: Optional[str], user_id: str) -> dict:
    """``POST /runs/{run_id}/stop`` — the earlier implementation Stop (``run_state_ports.stop``, ``flowgate.flow.graph.run.stop``): a running
    or paused run becomes stopping at once, and idle (stopped) once its AI processes ended and the worktrees of the
    attempts it invalidated are removed; a stopping run goes on with its stop; any other is 409 ``run_not_running``.
    F57-3 (Q-7): an idle run whose card's question an AI holds takes Stop too — the answering AI stops and the question
    is a person's; the run stays idle."""
    require_writable(group["group_id"])
    run = run_store.run_by_id(run_id)
    if run is None:
        raise GraphApiError(404, "run_not_found", {"run_id": run_id})
    if run["status"] in (run_store.RUNNING, run_store.PAUSED):
        # F57 ⓪ (0057 0001-R 4.3.2, Q-7): Stop during a Q answer stops the answering AI and the question becomes a
        # person's (``user_decision`` / ``stopped_by_user``) — one of the two kinds a run may end with (rule 4)
        from flowgate.flow.card.settings.wait import question_turn  # noqa: PLC0415
        question_turn.stop_ai_turns(run["group_id"], user_id)
    elif run["status"] == run_store.IDLE and qa_responding_nodes(run_id, run["group_id"]):
        # F57-3 (Q-7): an idle run whose card's question an AI holds ("실행 중 · Q 답변 중") stops its Q answer too. Its
        # own work already ended (idle: no execution, nothing to kill or invalidate), so only the answering AI stops
        # and the question becomes a person's; the run stays idle and the run read tells it (no ``qa_responding``).
        from flowgate.flow.card.settings.wait import question_turn  # noqa: PLC0415
        question_turn.stop_ai_turns(run["group_id"], user_id)
        return {"run": run_payload(run_id, with_nodes=False), "unconfirmed_exec_ids": [],
                "cleanup_pending_attempt_ids": [], "merge_session_pending_attempt_ids": []}
    return run_state_ports.stop(group, run_id, reason, user_id)


def resume_run(group: dict, run_id: str, reason: Optional[str], user_id: str, mode: Optional[str] = None) -> dict:
    """``POST /runs/{run_id}/resume``: a paused or idle run goes on (``_go_on``) — with ``mode`` a new step / full
    command, without it a paused run's own command (an idle run: its last command). A running run is 409
    ``run_not_stopped`` (the code kept for the existing clients); a run that does not hold its Flow and may not take
    it back is 409 ``run_already_active`` (``_hold_flow``)."""
    require_writable(group["group_id"])
    _restore_check_once()

    def body_of(run: dict, jobs: list) -> dict:
        if run["status"] not in (run_store.PAUSED, run_store.IDLE):              # 1
            raise GraphApiError(409, "run_not_stopped", {"run_id": run_id, "status": run["status"]})
        responding = qa_responding_nodes(run_id, run["group_id"])
        if responding:
            # F57 ⓪ (0057 0001-R 4.3.2, Q-6): 다음 단계 / 전체 실행 wait while an AI answers a card's question — the
            # server refuses them too, not only the screen (a paused run gets its answers and goes on once resumed after)
            raise GraphApiError(409, QA_RESPONDING_CODE, {"run_id": run_id, "status": run["status"],
                                                          "node_keys": sorted(responding)})
        own = read_ownership(run["group_id"])                                     # 2
        if own.state != "graph":
            raise _ownership_error(run["group_id"], own)
        _refuse_time_machine(run["group_id"])                                     # 
        _hold_flow(run)                                                           # one run per Flow
        _go_on(group, run, user_id, mode, "user_resume", reason, jobs)            # 3~5
        return {"run": run_payload(run_id, with_nodes=False)}

    return _guarded_run(run_id, body_of, command=True, project_id=group.get("project_id"))


# ── Reads ───────────────────────────────────────────────────────

LEGACY_WAITING_APPROVAL = "waiting_approval"       # an idle reason stored before the earlier change the earlier implementation (T-2)


def idle_reason_read(run: dict) -> Optional[str]:
    """T-2: the run's idle reason as read — a stored ``waiting_approval`` told as ``waiting_confirm`` /
    ``needs_intervention`` (``graph_execution_hooks`` ``idle_reason_read``), never converted. A failed read: as stored."""
    stored = run.get("idle_reason")
    if stored != LEGACY_WAITING_APPROVAL:
        return stored
    from flowgate.flow.graph.ports import graph_execution_hooks
    try:
        return graph_execution_hooks.call("idle_reason_read", run) or stored
    except Exception:  # noqa: BLE001 — the run read goes on
        _log.warning("graph idle reason read failed run=%s", run.get("run_id"), exc_info=True)
        return stored


def run_payload(run_id: str, with_nodes: bool) -> Optional[dict]:
    run = run_store.run_by_id(run_id)
    if run is None:
        return None
    rows = run_store.node_runs(run_id)
    pending = run_store.pending_propagations(run_id)
    out = {
        "run_id": run["run_id"], "flow_id": run["group_id"], "revision_no": run["revision_no"],
        "status": run["status"], "started_at": run["started_at"], "started_by": run.get("started_by"),
        "stopped_at": run.get("stopped_at"), "finished_at": run.get("finished_at"),
        "open_node_keys": [r["node_key"] for r in rows if r["status"] == "open"],
        "last_event_seq": run["last_event_seq"],
        "pending_propagation_count": len(pending),
        "pending_node_keys": sorted({p["node_key"] for p in pending}),
        "mode": run.get("run_mode") or MODE_FULL, "idle_reason": idle_reason_read(run),        # T-2
    }
    # (W1): a run whose card's question an AI holds now. F57 ⓪: idle as before, and running / paused too (the band's
    # "실행 중 · Q 답변 중"; ``settle.working`` keeps such a running run from going idle).
    responding = (qa_responding_nodes(run_id, run["group_id"], rows)
                  if run["status"] in (run_store.IDLE, run_store.RUNNING, run_store.PAUSED) else frozenset())
    out["qa_responding"] = bool(responding)
    out["qa_responding_node_keys"] = sorted(responding)
    # F57 ⓪ (4.3.2, Q-9): the run tab's Q-answer AIs ("<card name> · Q 답변"), for whoever reads the run
    out["qa_responders"] = qa_responders(run_id, run["group_id"], responding) if responding else []
    from flowgate.flow.graph.ports import graph_execution_hooks
    out.update(graph_execution_hooks.call("execution_wire", run_id, run["group_id"]))
    if with_nodes:
        attempts = run_store.current_attempts(run_id)
        held = frozenset(graph_execution_hooks.call("held_nodes", run["group_id"]) or ())          #
        discarded = frozenset(graph_execution_hooks.call("discarded_nodes", run["group_id"]) or ())  # F137
        asked = question_nodes(run_id, run["group_id"])                                           # 0063
        gates = gate_wire(run, rows)                                                              #
        out["node_runs"] = [{**node_run_wire(r, run["group_id"], attempts.get(r["node_key"]), held, asked,
                                             discarded),
                             **({"gate": gates[r["node_key"]]} if r["node_key"] in gates else {})} for r in rows]
    return out


def gate_wire(run: dict, rows: list[dict]) -> dict:
    """(run read): ``{gate node key: …}`` — the current decision summary, its job, whether
    a decision can be made now (``can_decide``), the settings lock and whether the current confirm's archive is done.
    Read by ``gate_service.gate_reader`` - not the decision's choice of the run's own rule, so a run whose stored
    snapshot is ``undecided`` is read too (``can_decide`` false); none when no gate rule with a reader is registered.
    A failed read only leaves it out; the run read goes on."""
    from flowgate.flow.graph.engine.nodes.gate import gate_reader  # noqa: PLC0415 — gate_service imports this module
    try:
        reader = gate_reader(run["run_id"])
        return dict(reader.run_wire(run, rows) or {}) if reader is not None else {}
    except Exception:  # noqa: BLE001 — the run read goes on
        _log.warning("graph gate wire read failed run=%s", run.get("run_id"), exc_info=True)
        return {}


def question_nodes(run_id: str, flow_id: str) -> frozenset:
    """the nodes whose own document (result document, the root bound one included, or instruction)
    holds a question (Q&A item) nobody has answered yet — the card of the document the question is on. A failed read
    marks nothing.

    (0084: the card stopped with its AI's question on the R document, the run idle
    ``no_targets``): also the open node whose own AI asked a question nobody has answered yet (``node_asks``) — the card
    that waits for that answer, wherever the question hangs."""
    from flowgate.workspace.question.repository import questions as db_questions  # noqa: PLC0415
    from flowgate.flow.graph.store import assignment_store  # noqa: PLC0415
    try:
        asked = frozenset(db_questions.list_open_doc_ids_by_group(flow_id) or ())
        if not asked:
            return frozenset()
        binding = assignment_store.root_binding(flow_id) or {}
        nodes: set[str] = set()
        for row in run_store.node_runs(run_id):
            docs = {row.get("result_doc_id"), row.get("instruction_doc_id")}
            if row["node_key"] == binding.get("node_key"):
                docs.add(binding.get("doc_id"))
            if docs & asked or node_asks(flow_id, row):
                nodes.add(row["node_key"])
        return frozenset(nodes)
    except Exception:  # noqa: BLE001 — the run read goes on
        _log.warning("graph question nodes read failed flow=%s", flow_id, exc_info=True)
        return frozenset()


def question_wait_details(flow_id: str, row: dict) -> list[dict]:
    """Read the actual unanswered items behind this card's Q badge."""
    from flowgate.workspace.question.repository import question_items
    from flowgate.flow.graph.store import assignment_store
    from flowgate.ai.invoke.engine.finalize import open_questions_raised_by_run
    try:
        docs = {row.get("result_doc_id"), row.get("instruction_doc_id")}
        binding = assignment_store.root_binding(flow_id) or {}
        if binding.get("node_key") == row["node_key"]:
            docs.add(binding.get("doc_id"))
        items = {}
        for doc_id in filter(None, docs):
            for item in question_items.list_by_doc(doc_id):
                if not item.get("answer_count"):
                    items[item["id"]] = item
        for ai_run_id in run_store.ai_runs_of_node(row["run_id"], row["node_key"]):
            for item in open_questions_raised_by_run(flow_id, ai_run_id):
                items[item["id"]] = item
        # (A1): a question that holds a review loop at its hop boundary carries the wait
        # phase (``loop_wait``) and the stage the loop goes on with, so the card tells it from a running loop.
        from flowgate.flow.card.settings.wait import question_loop as question_loop_wait  # noqa: PLC0415
        loop_waits = question_loop_wait.item_wait_phases(flow_id) if items else {}
        from flowgate.flow.card.settings.wait import question_turn  # noqa: PLC0415
        details = []
        for item in items.values():
            # F57 ⓪ (4.3.2 / Q-3 / Q-10): whose turn it is (``turn`` ai / human) and, for a person's, why
            # (``handoff_kind``, ``handoff_reason``, ``handoff_policy_item``)
            detail = {"seq": item["seq"], "state": item.get("responder_state") or "pending",
                      "code": item.get("responder_error_code"),
                      "message": (item.get("responder_error_message") or "")[:1000],
                      "turn": question_turn.turn(item) or question_turn.HUMAN, **question_turn.handoff(item)}
            wait = loop_waits.get(int(item["id"]))
            if wait is not None:
                detail.update(phase=question_loop_wait.PHASE, wait_status=wait["status"],
                              resume_stage=wait["resume_stage"], waited_at=wait["waited_at"])
            details.append(detail)
        return details
    except Exception:
        _log.warning("question wait detail read failed flow=%s node=%s", flow_id, row.get("node_key"), exc_info=True)
        return []


def node_asks(flow_id: str, row: dict) -> bool:
    """the open node run ``row``'s own AI — a run of its live attempt
    (``run_store.ai_runs_of_node``) — asked a question nobody has answered yet (``finalize.open_questions_raised_by_run``,
    the question wait's own read): the card waits for that answer. Reads only; raises on a failed read."""
    if row.get("status") != "open":
        return False
    from flowgate.ai.invoke.engine.finalize import open_questions_raised_by_run  # noqa: PLC0415

    return any(open_questions_raised_by_run(flow_id, ai_run_id)
               for ai_run_id in run_store.ai_runs_of_node(row["run_id"], row["node_key"]))


QA_PENDING_GRACE_SEC = 600      # F57 ⓪: how long an unclaimed question counts as the AI's turn (``_qa_held``)
QA_RESPONDING_CODE = "qa_responding"        # F57 ⓪: ``resume_run`` refused while an AI answers a card's question


def qa_responders(run_id: str, flow_id: str, node_keys: Iterable[str]) -> list[dict]:
    """F57 ⓪ (0057 0001-R 4.3.2, Q-9): the run tab's Q-answer AIs — one entry per question of ``node_keys`` (the run's
    ``qa_responding_node_keys``) that is the AI's turn: ``label`` "<card name> · Q 답변", the card (``node_key``,
    ``card_name``), the question (``item_id``, ``seq``, ``doc_id``) and its responder (``responder_run_id``,
    ``provider_id``, ``state``: ``answering`` while a responder run works, ``starting`` before one claimed it /
    between retries, ``retry_wait`` while its fast retries are spent and the next try waits for its interval — still
    the AI's turn, rule 2). Part of the run read, so whoever may read the Flow's run sees it, not only who started it.
    Reads only; a failed read lists nothing."""
    from flowgate.ai.invoke.engine.finalize import open_questions_raised_by_run  # noqa: PLC0415
    from flowgate.flow.card.settings.wait import question_turn  # noqa: PLC0415

    keys = sorted({k for k in node_keys or () if k})
    if not keys:
        return []
    try:
        from flowgate.flow.card.identity import document_cards  # noqa: PLC0415
        titles = document_cards.card_titles(flow_id, keys)
    except Exception:  # noqa: BLE001 — the node key stands in for its name
        _log.warning("qa responder card titles read failed flow=%s", flow_id, exc_info=True)
        titles = {}
    out: list[dict] = []
    try:
        for key in keys:
            name = titles.get(key) or key
            seen: set = set()
            for ai_run_id in run_store.ai_runs_of_node(run_id, key):
                for item in open_questions_raised_by_run(flow_id, ai_run_id):
                    if item.get("id") in seen or not question_turn.ai_turn(item):
                        continue
                    seen.add(item.get("id"))
                    dispatched = item.get("responder_state") == "dispatched" and item.get("responder_run_id")
                    out.append({"label": f"{name} · Q 답변", "node_key": key, "card_name": name,
                                "item_id": item.get("id"), "seq": item.get("seq"),
                                "doc_id": item.get("anchor_doc_id"),
                                "responder_run_id": item.get("responder_run_id") if dispatched else None,
                                "provider_id": item.get("responder_requested_provider_id") if dispatched else None,
                                "state": "answering" if dispatched else (
                                    "retry_wait" if question_turn.retry_waiting(item) else "starting")})
    except Exception:  # noqa: BLE001 — the run read goes on
        _log.warning("qa responder list read failed run=%s", run_id, exc_info=True)
    return out


def qa_responding_nodes(run_id: str, flow_id: str, rows: Optional[list[dict]] = None, *, now=None,
                        any_status: bool = False) -> frozenset:
    """(W1, NR the earlier change; F57 ⓪ 0001-R 4.3.2): the open nodes of the run whose own AI — a run of its live
    attempt (``run_store.ai_runs_of_node``) — asked a question (``finalize.open_questions_raised_by_run``) that an AI holds
    now (``_qa_held``):

    - an automatic Q&A responder answers it: the item's ``responder_state`` is ``dispatched`` and its ``responder_run_id``
      is an AI run still live (``ai_invoke.runtime.is_run_live``, the responder's own liveness probe);
    - F57 ⓪: or no responder claimed it yet and the next dispatch puts it to an AI (``question_wait.responder_pending``:
      no responder state, or an unclaimed ``run_in_progress`` refusal) — the gap between the asker's end and its
      responder's start (the Flow's AI busy, the start deferred). Bounded: only while the item was created or last
      touched within ``QA_PENDING_GRACE_SEC``, and never without that time, so a question nobody will ever dispatch
      cannot keep the run working forever (it then falls back to a person's wait, as before).

    ``question`` (``question_nodes``) cannot tell it: a person's wait (``failed`` / ``user_decision``) carries the same
    mark. An item failed, handed to a person or answered, another run's or attempt's question, and a failed read tell
    none (a hold that never locks). ``rows``: the run's node runs when the caller read them already. The run read tells
    it for an idle, running or paused run; ``settle.working`` keeps a running / paused run working while it is so.
    ``any_status`` (F57 ⓪ rule 4, ``settle``): every node of ``rows``, not only open ones — a card already past its
    step whose AI's question an AI still answers keeps the run from moving on. Reads only."""
    from flowgate.ai.invoke.engine.finalize import open_questions_raised_by_run  # noqa: PLC0415

    try:
        nodes: set[str] = set()
        moment = _instant(now) or datetime.now(timezone.utc)
        for row in (run_store.node_runs(run_id) if rows is None else rows):
            if row.get("status") != "open" and not any_status:
                continue
            for ai_run_id in run_store.ai_runs_of_node(run_id, row["node_key"]):
                if any(_qa_held(item, moment) for item in open_questions_raised_by_run(flow_id, ai_run_id)):
                    nodes.add(row["node_key"])
                    break
        return frozenset(nodes)
    except Exception:  # noqa: BLE001 — the run read goes on; nothing is held
        _log.warning("graph qa responding read failed run=%s", run_id, exc_info=True)
        return frozenset()


def _qa_held(item: dict, now: datetime) -> bool:
    """An AI holds the unanswered question ``item`` now (``qa_responding_nodes``). Raises on a failed read."""
    from flowgate.workspace.question.repository import question_items as db_question_items  # noqa: PLC0415
    from flowgate.ai.invoke.engine import runtime as ai_runtime  # noqa: PLC0415
    from flowgate.flow.card.settings.wait import question as question_wait  # noqa: PLC0415

    if int(item.get("answer_count") or 0):
        return False
    if item.get("responder_state") == db_question_items.RESPONDER_DISPATCHED:
        return bool(item.get("responder_run_id")) and bool(ai_runtime.is_run_live(item["responder_run_id"]))
    if not item.get("anchor_doc_id") or not question_wait.responder_pending(item):
        return False                            # a person's wait (failed / user_decision), or nothing to dispatch on
    touched = [t for t in (_instant(item.get("created_at")), _instant(item.get("updated_at"))) if t is not None]
    return bool(touched) and 0 <= (now - max(touched)).total_seconds() <= QA_PENDING_GRACE_SEC


def _instant(value) -> Optional[datetime]:
    """A stored time (a datetime, or an ISO string; naive is UTC), else None."""
    if isinstance(value, datetime):
        moment = value
    elif isinstance(value, str) and value:
        try:
            moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=timezone.utc)


def node_run_wire(row: dict, flow_id: str, attempt_id: Optional[str] = None, held: Optional[frozenset] = None,
                  asked: Optional[frozenset] = None, discarded: Optional[frozenset] = None) -> dict:
    """``stage`` (``instruction`` / ``result``, null for a node no AI starts) and the
    card run's ``instruction_doc_id`` (null until known). the earlier implementation: the node's current ``attempt_id`` (its active
    attempt, else its last ended one; null for a node not opened since migration 151). the earlier implementation: that attempt's
    result integration (``integration_status``, ``integration_reason``; null when it has none). the earlier implementation: whether its
    card is held (``hold``; ``held``: the Flow's held node keys when the caller read them already). 0063: whether its
    document holds a question still unanswered (``question``; ``asked``: ``question_nodes`` when the caller read them already).
    whether its card is running now (``node_running``, ``running_lock``)."""
    from flowgate.flow.graph.ports import graph_execution_hooks
    if held is None:
        held = frozenset(graph_execution_hooks.call("held_nodes", flow_id) or ())
    if discarded is None:                      # F137: the card is discarded (never shown held as well)
        discarded = frozenset(graph_execution_hooks.call("discarded_nodes", flow_id) or ())
    if asked is None:
        asked = question_nodes(row["run_id"], flow_id)
    dispatch = dispatch_block(row)
    failure = graph_execution_hooks.call("write_failure", row)
    if failure and failure != "question_pending" and dispatch is not None:   # T-A1: a question wait, no error
        dispatch = {**dispatch, "error_code": failure}
        # the failed writer's short cause (``provider_capacity``, ``provider_failed``, ...), only
        # when the records tell one; the provider's output itself is never put on the wire.
        detail = graph_execution_hooks.call("write_failure_detail", row) if failure == "ai_invoke_failed" else None
        if detail:
            dispatch["error_detail"] = detail
    current_error = row.get("dispatch_error_code")
    if dispatch is not None and current_error and dispatch.get("error_code") == current_error:
        # a refused AI start keeps its safe detail (code / message / phase / retryable / run_id)
        start_failure = start_failure_of(row)
        if start_failure:
            dispatch = {**dispatch, START_FAILURE_KEY: start_failure}
    running = running_lock(flow_id, row)
    state = intervention(flow_id, row)                                                     # T-2
    reason = approval_wait_reason(flow_id, row) if state else None
    waits = question_wait_details(flow_id, row) if row["node_key"] in asked else []
    # F57 ⓪ (0057 0001-R 4.3.2, Q-10): the card [Q] — "AI 답변 중" (an AI holds one of its questions) or "사람 답 대기"
    question_state = None
    if row["node_key"] in asked:
        question_state = ("ai_answering" if any(w.get("turn") == "ai" for w in waits) else "awaiting_human")
    return {**graph_execution_hooks.call("execution_wire", row["run_id"], flow_id, attempt_id or ""),
            **(graph_execution_hooks.call("integration_wire", attempt_id) or {}),
            "node_key": row["node_key"], "status": row["status"], "opened_at": row.get("opened_at"),
            "finished_at": row.get("finished_at"), "result_doc_id": row.get("result_doc_id"),
            "root_bound": bool(row.get("root_bound")), "dispatch": dispatch,
            "awaiting_approval": False,                     # T-2: no person approves a card (T-3 / T-5 remove it)
            "approval_wait_reason": reason,                                                         # B-2
            "intervention": state,                                                                  # T-2
            "stage": row.get("stage"), "instruction_doc_id": row.get("instruction_doc_id"),
            "attempt_id": attempt_id, "hold": row["node_key"] in held and row["node_key"] not in discarded,
            "discarded": row["node_key"] in discarded, "question": row["node_key"] in asked,
            "question_wait": waits, "question_state": question_state,
            "node_running": running, "node_running_cause": running_cause(flow_id, row, running), **stage_view(flow_id, row, attempt_id, reason),
            **uncarried_changes(row, attempt_id)}


def uncarried_changes(row: dict, attempt_id: Optional[str]) -> dict:
    """v02gui.0015 T2: ``uncarried_changes`` -- ``{"attempts", "files", "unknown"}`` of the earlier
    attempts of the node whose uncommitted changes its attempt did not take, null when none. A notice only: a failed
    read is null; the run read goes on."""
    from flowgate.flow.graph.ports import graph_execution_hooks
    try:
        value = (graph_execution_hooks.call("uncarried_wire", row.get("run_id"), attempt_id) or {}).get(
            "uncarried_changes")
    except Exception:  # noqa: BLE001 — the run read goes on
        _log.warning("graph uncarried changes read failed node=%s", row.get("node_key"), exc_info=True)
        value = None
    return {"uncarried_changes": value if isinstance(value, dict) else None}


def stage_view(flow_id: str, row: dict, attempt_id: Optional[str], reason: Optional[str]) -> dict:
    """(P-1): ``wait_reason``, ``stage_assignments`` and ``approval_wait_submission`` of the
    node run (``card_settings_ports.stage_view``; no handler: none of the keys). A failed read is null; the read goes
    on. A read only: no role is resolved, no assignment written."""
    try:
        return card_settings_ports.stage_view(flow_id, row, attempt_id, reason)
    except Exception:  # noqa: BLE001 — the run read goes on
        _log.warning("graph stage view read failed flow=%s node=%s", flow_id, row.get("node_key"), exc_info=True)
        return {"wait_reason": None, "stage_assignments": None, "approval_wait_submission": None}


def intervention(flow_id: str, row: dict) -> Optional[dict]:
    """(T-2): ``{"kind", "reason"}`` of the node run's card in intervention, or None. A failed read
    tells none; the run read goes on."""
    try:
        return node_approval.intervention(flow_id, row)
    except Exception:  # noqa: BLE001 — the run read goes on
        _log.warning("graph intervention read failed flow=%s node=%s", flow_id, row.get("node_key"), exc_info=True)
        return None


def approval_wait_reason(flow_id: str, row: dict) -> Optional[str]:
    """B-2: why the node run's result was not approved automatically (the latest B-1 reason), or
    None. A failed read tells none; the run read goes on."""
    try:
        return card_settings_ports.approval_wait_reason(flow_id, row)
    except Exception:  # noqa: BLE001 — the run read goes on
        _log.warning("graph approval wait reason read failed flow=%s node=%s", flow_id, row.get("node_key"), exc_info=True)
        return None


def running_cause(flow_id: str, row: dict, running: bool) -> Optional[str]:
    """R5: only active cards pay for a cause read; a read race/error yields unknown."""
    if not running:
        return None
    try:
        return card_settings_ports.node_running_cause(flow_id, row["node_key"]) or "unknown"
    except Exception:  # noqa: BLE001 — preserve the run read and its running lock
        _log.warning("graph running cause read failed flow=%s node=%s", flow_id, row.get("node_key"), exc_info=True)
        return "unknown"


def running_lock(flow_id: str, row: dict) -> bool:
    """the card settings' running lock of the node run ``row``'s card (``card_settings_ports.node_running``,
    the one a title save is refused by). Only an open or review node can be running, so no other is asked.
    that lock is the node's *actual running* (an AI execution of it requested
    or running, or an AI review loop on its result), so an open node a person or a setup waits on is not running."""
    return row.get("status") in ("open", "review") and card_settings_ports.node_running(flow_id, row["node_key"])


def settle_if_needed(flow_id: str, project_id: Optional[str]) -> None:
    """before a run read and after a card stage followed a node's AI run: a running run whose work ended with
    no node event to judge it (a card review that ended without passing) goes idle or opens what its command may, an
    idle run whose existing work goes on again (a card review started) is running again, and an idle run's reason
    follows its nodes (``run_state_ports.settle``). A failure only skips it; the read goes on."""
    from flowgate.workspace.project.repository.groups import is_archived
    if is_archived(flow_id):
        return
    run = run_store.active_run(flow_id)
    if run is None:
        return
    try:
        if run_state_ports.settle_plan(load_context(run, project_id, None)) is None:
            return
    except Exception:  # noqa: BLE001 — as below: the read goes on
        _log.exception("graph run settle check failed flow=%s", flow_id)
        return
    jobs: list = []

    def body() -> None:
        if is_archived(flow_id) or read_ownership(flow_id).state != "graph":
            return
        again = run_store.active_run(flow_id)
        if again is not None:
            settle_run(load_context(again, project_id, None, jobs))

    try:
        with_flow_guard(flow_id, body)
    except Exception:  # noqa: BLE001 — as reconcile_if_needed: roll the step back, answer the read
        _log.exception("graph run settle failed flow=%s", flow_id)
        return
    run_jobs(jobs)


def current_run(group: dict) -> dict:
    flow_id = group["group_id"]
    from flowgate.workspace.project.repository.groups import is_archived
    if not is_archived(flow_id):
        result_binder.reconcile_if_needed(flow_id, group.get("project_id"))
        card_settings_ports.reconcile_stage(flow_id)                # B-3: a lost run-end stage, once
        settle_if_needed(flow_id, group.get("project_id"))
    run = run_store.current_run(flow_id)
    return {"run": run_payload(run["run_id"], with_nodes=True) if run else None}


def list_runs(group: dict, limit: int, offset: int) -> dict:
    rows, total = run_store.list_runs(group["group_id"], limit, offset)
    return {"flow_id": group["group_id"], "total": total, "limit": limit, "offset": offset,
            "items": [run_payload(r["run_id"], with_nodes=False) for r in rows]}


def get_run(run_id: str) -> dict:
    payload = run_payload(run_id, with_nodes=True)
    if payload is None:
        raise GraphApiError(404, "run_not_found", {"run_id": run_id})
    return {"run": payload}


def run_flow_id(run_id: str) -> str:
    run = run_store.run_by_id(run_id)
    if run is None:
        raise GraphApiError(404, "run_not_found", {"run_id": run_id})
    return run["group_id"]
