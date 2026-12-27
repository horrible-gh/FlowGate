"""Graph Time Machine execution: ``POST /runs/{run_id}/nodes/{node_key}/time-machine``.

One operation, in this order (Git first, the DB after it; no Flow guard or DB transaction spans Git):

(a) the deciding Flow guard: the Flow is Graph-owned, the earlier implementation's scope and safety are judged again
    (``service.require_safe``; any reason -> 409 ``graph_time_machine_blocked``, nothing written), the plan is made
    (the integration commits that are the targets' own merges; one shared with an attempt outside the targets ->
    ``integration_commit_shared``) and the journal's ``started`` entry is written with it. From this commit the Flow
    refuses step / full commands, edits and other Time Machine requests (``require_no_operation``), and no integration
    of the Flow starts (``result_merge``) until the operation is finished;
(b) the Git step (``git_revert``: a slot released by gate cleanup is provisioned at its recorded real end HEAD
    before the normal cancel-session checks; the group's G protects the restores) -> ``git_applied``. each
    target's files are restored from its reflection after checking they are still its "after"; a commit
    without a recorded reflection refuses (``reflection_unrecorded`` / ``reflection_unavailable``); files that
    differ go to the conflict window (``conflict``: the operation stays unfinished, the answer carries the
    ``conflict_session``, and ``continue_after_conflict`` — the session's close notice — goes on once it is resolved
    or given up). A step that cannot be finished is compensated and the operation ends ``blocked`` (409
    ``graph_time_machine_blocked``, the branch as it was);
(c) the DB step (``rewind``) in one Flow guard under the Stop gate's exclusive hold, with the ``completed`` entry;
    then, outside it, the worktrees of the attempts it invalidated are removed (``workspace.cleanup``).

Git and the DB are not one transaction: a DB step that fails after Git (or a compensation or restore that could not
prove the starting state, a failed Git read, a Git step whose outcome is unknown) is recorded ``partial_failed`` (409
``graph_time_machine_partial_failed``) and the Flow stays refused; ``blocked`` (which frees the Flow) is recorded only
with ``git_revert``'s proof that nothing of the operation is left. A range with a join, a pull of the upstream branch or a
card of another line than the Flow branch is a branch move (``branch_move``, ``plan["kind"]``): it is checked further before it starts, in the Git
session its Git step (``branch_moves``) goes on in, and (c) also writes the new commits into the records (``moved_ids``).
At the server start (``recover``, before the Graph
execution recovery replays anything) every unfinished operation goes on from its journal: an interrupted Git step's
uncommitted state is put back by its marker, the Git step is resumed (the reverts it already made are found by their
trailer, checked against the ``git_applied`` entry, and not made again; with every one on the branch only the DB step
remains, with none it starts over) and the DB step follows. A Git session that cannot be opened at the start (G busy,
a dirty worktree that is not the operation's own) leaves the operation as it is for the next start.

The operation starts no run: the run stays idle, and the next step / full command opens the pending nodes with new
attempts. Response: ``{"time_machine": {operation, impact, reverts, what changed}, "run": <run with node_runs>}``.
"""
from __future__ import annotations

import logging
from typing import Optional

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.flow.graph.http.graph_messages import time_machine_reasons
from flowgate.flow.graph.engine.run import apply as run_apply
from flowgate.flow.graph.engine.engine_router import read_ownership
from flowgate.flow.graph.engine.errors import GraphApiError
from flowgate.flow.graph.canvas.flow_guard import with_flow_guard
from flowgate.flow.graph.engine.graph_service import require_writable
from flowgate.flow.graph.store import run_store

from flowgate.delivery.report.reflection import rewound, store as reflections
from flowgate.flow.graph.run.execution import fencing, workspace

from flowgate.flow.graph.time_machine import (
    branch_move, branch_moves, git_revert, journal, move_checks, move_targets, moved_ids, published, pulls, rewind,
    service,
)
from flowgate.flow.graph.time_machine.repository import incomplete_operations

log = logging.getLogger(__name__)

IN_PROGRESS, PARTIAL_FAILED_CODE, BLOCKED_CODE = (
    "graph_time_machine_in_progress", "graph_time_machine_partial_failed", "graph_time_machine_blocked")
# not a journal status: a Git step parked in the conflict window (the operation stays unfinished)
CONFLICT_STATUS = "conflict"
# blocked reasons answered with their own sentence (else ``git_revert_blocked``)
_OWN_REASONS = (*git_revert.REFLECTION_REASONS, "staged_changes", "no_worktree")

_a = tables.graph_node_attempts.c
_r = tables.graph_runs.c


def _unfinished(flow_id: str) -> list[dict]:
    """The Flow's unfinished operations; none before migration 144 (no run event log, no operation)."""
    if not run_store.get_store().table_exists("graph_run_events"):
        return []
    return incomplete_operations(flow_id)


def require_no_operation(flow_id: str) -> None:
    """Inside a Flow guard: a Flow with an unfinished operation (started, Git applied or partially failed) refuses
    step / full commands and edits (409 ``graph_time_machine_in_progress``). ``busy`` is the same judgement for the
    paths that answer nobody: no execution is requested, admitted or replayed and no integration wakes or starts
    (``graph_run.execution``, ``scheduling``, ``result_merge``)."""
    operations = _unfinished(flow_id)
    if operations:
        raise GraphApiError(409, IN_PROGRESS, {"flow_id": flow_id, "operations": operations})


def busy(flow_id: str) -> bool:
    return bool(_unfinished(flow_id))


def _plan(flow_id: str, assessment: dict, locale: str) -> dict:
    impact = assessment["impact"]
    attempts = {a["attempt_id"]: a for a in impact["attempts"]}
    commits = []
    for c in impact["commits"]:
        a = attempts.get(c["attempt_id"]) or {}
        # Only the attempt's own merge is on the branch for it: a result equal to its input was never merged.
        if c["kind"] != "integration" or c["commit_sha"] in (a.get("result_commit"), a.get("input_commit")):
            continue
        commits.append({"attempt_id": c["attempt_id"], "node_key": c["node_key"], "commit_sha": c["commit_sha"],
                        "result_commit": a.get("result_commit")})
    shas = [c["commit_sha"] for c in commits]
    # An attempt whose integrated commit is its input merged nothing itself: it only holds its predecessor's merge.
    shared = [{k: r[k] for k in ("attempt_id", "node_key", "integrated_commit")} for r in run_store._all(
        sa.select(_a.attempt_id, _a.node_key, _a.input_commit, _a.integrated_commit)
        .select_from(tables.graph_node_attempts)
        .join(tables.graph_runs, _r.run_id == _a.run_id)
        .where(_r.group_id == flow_id, _a.integrated_commit.in_(shas)).order_by(_a.attempt_id))
        if r["attempt_id"] not in attempts and r["integrated_commit"] != r["input_commit"]] if shas else []
    # A Flow restarted from its first card takes the pull that is in the source over: it is one pull of one card.
    owners = {c["commit_sha"]: c["node_key"] for c in commits}
    shared = [r for r in shared if owners[r["integrated_commit"]] != r["node_key"]
              or not pulls.is_card(workspace.attempt(r["attempt_id"]))]
    if shared:
        raise _blocked(assessment, [{"code": "integration_commit_shared", "attempts": shared}], locale)
    return {"node_key": assessment["node_key"], "node_keys": impact["node_keys"], "attempt_ids": sorted(attempts),
            "documents": impact["documents"], "commits": commits,
            "gate_decisions": impact.get("gate_decisions", []),
            "integration_head_inputs": impact.get("integration_head_inputs", [])}


def _blocked(assessment: dict, reasons: list[dict], locale: str, **extra) -> GraphApiError:
    return GraphApiError(409, BLOCKED_CODE, {**assessment, **extra, "allowed": False,
                                             "reasons": time_machine_reasons(reasons, locale)})


def _project(flow_id: str) -> Optional[str]:
    from flowgate.workspace.project.repository import groups as db_groups
    return (db_groups.get_by_id(flow_id) or {}).get("project_id")


def _record(flow_id: str, run_id: str, operation_id: str, status: str, actor: Optional[str], **extra) -> None:
    def body() -> None:
        run = run_store.run_by_id(run_id)
        journal.emit(run_apply.load_context(run, _project(flow_id), actor), operation_id, status, **extra)
    with_flow_guard(flow_id, body)


def _record_safely(*args, **kwargs) -> bool:
    try:
        _record(*args, **kwargs)
        return True
    except Exception:  # noqa: BLE001 — the last entry stays unfinished: the Flow stays refused, the start resumes it
        log.exception("Graph Time Machine journal entry failed: %s", args[2:4])
        return False


def _finish(flow_id: str, run_id: str, operation_id: str, plan: dict, actor: Optional[str], *,
            resume: bool = False, recorded: Optional[list[dict]] = None, session: Optional[dict] = None) -> dict:
    """(b) and (c) of one recorded operation. Returns its outcome (``operation_status`` and what it did).
    ``recorded``: on a resume, the reverts of the journal's ``git_applied`` entry (checked against the branch).
    ``session``: the open Git session a branch move was checked in; the Git step closes it."""
    outcome = {"operation_id": operation_id, "flow_id": flow_id, "run_id": run_id, "node_key": plan["node_key"]}
    moves = plan.get("kind") == branch_move.MOVE_KIND
    if moves:
        git = branch_moves.apply(flow_id, run_id, operation_id, plan, resume=resume, session=session, record=(
            lambda status, **extra: _record(flow_id, run_id, operation_id, status, actor, **extra)))
    else:
        git = git_revert.apply(flow_id, operation_id, plan["commits"], resume=resume, recorded=recorded or [],
                               context={"run_id": run_id},
                               **({"integration_head_inputs": plan["integration_head_inputs"]}
                                  if plan.get("integration_head_inputs") else {}))
    if git["status"] == git_revert.CONFLICT:
        # parked in the conflict window: nothing journaled, the operation stays unfinished (the Flow refused) until
        # the session closes (``continue_after_conflict``)
        return {**outcome, "operation_status": CONFLICT_STATUS, "git": git,
                "conflict_session": git.get("conflict_session"), "reverts": git.get("reverts") or [],
                "pending": git.get("pending") or []}
    if git["status"] == git_revert.DEFERRED:
        if resume:
            # a conflict resolved (its commit made) but its session left open by a server stop: close it, go on
            from flowgate.delivery.gate.merge.conflict import settle_time_machine_conflict
            try:
                tm = settle_time_machine_conflict(flow_id, operation_id)
            except Exception:  # noqa: BLE001 — stays deferred; the next start tries again
                log.warning("Graph Time Machine could not settle its conflict operation=%s", operation_id,
                            exc_info=True)
                tm = None
            if tm:
                return {**outcome, **continue_after_conflict(tm)}
        log.warning("Graph Time Machine recovery waits for the group's Git session flow=%s operation=%s: %s",
                    flow_id, operation_id, git.get("reason"))
        return {**outcome, "operation_status": None, "git": git}
    if git["status"] == git_revert.BLOCKED:
        _record_safely(flow_id, run_id, operation_id, journal.BLOCKED, actor, phase="git", git=git)
        return {**outcome, "operation_status": journal.BLOCKED, "git": git}
    if git["status"] != git_revert.OK:
        _record_safely(flow_id, run_id, operation_id, journal.PARTIAL_FAILED, actor, phase="git", git=git)
        return {**outcome, "operation_status": journal.PARTIAL_FAILED, "phase": "git", "git": git}
    reverts = git["reverts"]
    if plan["commits"] or moves:
        _record_safely(flow_id, run_id, operation_id, journal.GIT_APPLIED, actor, reverts=reverts,
                       pre_head=git.get("pre_head"))
    held: dict = {}
    placed = {"map": git["map"], "placed": git["placed"]} if moves else {}

    def body() -> None:
        run = run_store.run_by_id(run_id)
        if run is None or run["group_id"] != flow_id:
            raise rewind.RewindRefused("run_missing")
        ctx = run_apply.load_context(run, _project(flow_id), actor)
        if plan.get('kind') == 'document_rejection':
            from flowgate.flow.graph.time_machine import document_rejection
            held['result'] = document_rejection.finish(ctx, plan, reverts)
        else:
            held["result"] = rewind.rewind(ctx, plan, reverts)
        if moves:
            told = moved_ids.record(ctx, plan, git["map"], git["placed"], held["prepared"],
                                    held["result"]["invalidated_attempt_ids"])
            held["result"]["canceled_ledger_row_ids"] += told["canceled"]
            held["moved_attempt_ids"] = told["attempts"]
        if reverts and reflections.available():
            rewound.mark_removed(flow_id, [r["commit_sha"] for r in reverts], operation_id)
        journal.emit(ctx, operation_id, journal.COMPLETED, node_key=plan["node_key"], reverts=reverts,
                     result=held["result"], **placed)
        if plan.get('kind') == 'document_rejection':
            document_rejection.finish_receipt(plan, held['result'])

    try:
        if moves:
            held["prepared"] = moved_ids.prepare(flow_id, git["map"], git["moves"])
        with fencing.exclusive(flow_id):
            with_flow_guard(flow_id, body)
    except Exception as exc:  # noqa: BLE001 — rolled back: Git applied, the DB not
        error = {"code": exc.code, **exc.params} if isinstance(exc, rewind.RewindRefused) else \
            {"code": "db_error", "detail": f"{type(exc).__name__}: {exc}"[:500]}
        log.warning("Graph Time Machine DB step failed flow=%s operation=%s: %s", flow_id, operation_id, error,
                    exc_info=not isinstance(exc, rewind.RewindRefused))
        _record_safely(flow_id, run_id, operation_id, journal.PARTIAL_FAILED, actor, phase="db", error=error,
                       reverts=reverts)
        return {**outcome, "operation_status": journal.PARTIAL_FAILED, "phase": "db", "error": error,
                "reverts": reverts}
    for attempt_id in [*held["result"]["invalidated_attempt_ids"], *held.get("moved_attempt_ids", ())]:
        try:
            workspace.cleanup(attempt_id)      # outside every guard; a tree left behind goes at the next start
        except Exception:  # noqa: BLE001
            log.warning("Graph Time Machine worktree cleanup failed attempt=%s", attempt_id, exc_info=True)
    # Admission was blocked until this operation committed. Outside the guard/fence,
    # use the existing refill; a failure is retried by the supervisor's Graph step.
    from flowgate.flow.graph.run.execution import service as execution
    execution.settle(flow_id)
    return {**outcome, "operation_status": journal.COMPLETED, "reverts": reverts, **held["result"]}


def moved_commit(flow_id: str, commit_sha: str) -> str:
    """The commit that stands now for one recorded before the Flow's branches were moved (a slot let go before it)."""
    return moved_ids.current(flow_id, commit_sha)


def _collect(flow_id: str, assessment: dict, locale: str) -> Optional[dict]:
    try:
        return move_targets.collect(flow_id, assessment["impact"])
    except move_targets.Refused as refused:
        reasons = refused.reasons
        if published.terminal(flow_id):                      # a merged Flow has no worktree left to read
            reasons = [{"code": branch_move.ALREADY_PUBLISHED}]
        raise _blocked(assessment, reasons, locale) from refused


def _read_by(impact: dict) -> tuple:
    """What the Git reads before the start were made of."""
    return ([[a[key] for key in ("attempt_id", "input_commit", "result_commit", "integrated_commit")]
             for a in impact["attempts"]], [c["commit_sha"] for c in impact["direct_commits"]])


def execute(group: dict, run_id: str, node_key: str, user_id: str, locale: str = "ko") -> dict:
    flow_id = group["group_id"]
    require_writable(flow_id)
    operation_id = journal.new_operation_id()

    def judge() -> tuple[dict, dict]:
        require_writable(flow_id)
        run = run_store.run_by_id(run_id)
        if run is None or run["group_id"] != flow_id:
            raise GraphApiError(404, "run_not_found", {"run_id": run_id})
        own = read_ownership(flow_id)
        if own.state != "graph":
            from flowgate.flow.graph.engine.run.service import _ownership_error
            raise _ownership_error(flow_id, own)
        assessment = service.require_safe(flow_id, node_key, locale)
        if assessment["run_id"] != run_id:
            raise _blocked(assessment, [{"code": "run_missing", "run_id": run_id}], locale)
        return run, assessment

    def begin(first: dict, found: Optional[dict], reasons: list[dict]) -> tuple[dict, dict]:
        run, assessment = judge()
        if _read_by(assessment["impact"]) != _read_by(first["impact"]):
            raise _blocked(assessment, [{"code": branch_move.COMMITS_UNVERIFIED}], locale)
        moves = bool(found and found.get("moves"))
        if moves:
            reasons = reasons + move_checks.in_records(flow_id, assessment["impact"], found)
            if reasons:
                raise _blocked(assessment, reasons, locale)
        plan = _plan(flow_id, assessment, locale)
        plan["operation_id"] = operation_id
        if found:
            plan["commits"] = move_targets.reverted(found["targets"], found.get("drop") or ())
        if moves:
            plan.update(kind=branch_move.MOVE_KIND,
                        **{key: found[key] for key in ("targets", "drop", "moves", "upstream")})
        ctx = run_apply.load_context(run, group.get("project_id"), user_id)
        journal.emit(ctx, operation_id, journal.STARTED, node_key=node_key, plan=plan)
        return assessment, plan

    install()
    _run, assessment = with_flow_guard(flow_id, judge)
    # Git is read outside the guard; the guard that starts the operation judges again and refuses what changed.
    found, session, reasons = _collect(flow_id, assessment, locale), None, []
    if found and found.get("moves"):
        session, reasons = move_checks.open_session(flow_id, found)
        if session is None:
            raise _blocked(assessment, reasons, locale)
    try:
        assessment, plan = with_flow_guard(flow_id, lambda: begin(assessment, found, reasons))
    except BaseException:
        if session is not None:
            move_checks.close_session(session)
        raise
    outcome = _finish(flow_id, run_id, operation_id, plan, user_id, session=session)
    status = outcome["operation_status"]
    if status == journal.BLOCKED:
        git = outcome["git"]
        code = git.get("reason") if git.get("reason") in _OWN_REASONS else "git_revert_blocked"
        raise _blocked(assessment, [{"code": code, **{k: git.get(k) for k in (
            "reason", "sub", "commit_sha", "compensated", "node_key")}}], locale,
            operation_id=operation_id, operation_status=status)
    if status == CONFLICT_STATUS:
        from flowgate.flow.graph.engine.run.service import run_payload
        return {"time_machine": {**{k: v for k, v in outcome.items() if k != "git"}, "impact": assessment["impact"]},
                "run": run_payload(run_id, with_nodes=True)}
    if status != journal.COMPLETED:
        raise GraphApiError(409, PARTIAL_FAILED_CODE, {**{k: v for k, v in outcome.items() if k != "git"},
                                                       "git": outcome.get("git"), "impact": assessment["impact"]})
    from flowgate.flow.graph.engine.run.service import run_payload
    return {"time_machine": {**outcome, "impact": assessment["impact"]},
            "run": run_payload(run_id, with_nodes=True)}


def continue_after_conflict(tm: dict) -> dict:
    """A parked conflict's session closed (resolved: its commit is on the branch; given up: its files were put back):
    the operation goes on from its journal — the rest restored and committed, or (given up) compensated -> blocked.
    ``tm``: the session context's ``graph_time_machine`` (operation, flow, run). Returns the outcome."""
    flow_id, run_id, operation_id = tm.get("flow_id"), tm.get("run_id"), tm.get("operation_id")
    if not (flow_id and run_id and operation_id):
        return {"operation_status": None, "reason": "context_incomplete"}
    items = journal.entries(run_id, operation_id)
    statuses = {e.get("operation_status") for e in items}
    if statuses & {journal.COMPLETED, journal.BLOCKED}:
        return {"operation_id": operation_id, "operation_status": "finished"}
    plan = (journal.first(items, journal.STARTED) or {}).get("plan")
    if not isinstance(plan, dict) or not isinstance(plan.get("commits"), list):
        return {"operation_id": operation_id, "operation_status": None, "reason": "plan_missing"}
    applied = journal.last(items, journal.GIT_APPLIED) or {}
    recorded = [r for r in applied.get("reverts") or () if isinstance(r, dict)]
    outcome = _finish(flow_id, run_id, operation_id, plan, None, resume=True, recorded=recorded)
    log.info("Graph Time Machine after its conflict flow=%s operation=%s -> %s", flow_id, operation_id,
             outcome.get("operation_status"))
    return {k: v for k, v in outcome.items() if k != "git"}


def _on_session_closed(merge_id: int, _status: str) -> None:
    """``db_git.close_session``'s notice: a conflict session this operation parked goes on. Never raises."""
    try:
        from flowgate.delivery.gate.repository import git_integration as db_git
        session = db_git.get_session(merge_id)
        tm = db_git.session_context(session).get(git_revert.CONTEXT_KEY) if session else None
    except Exception:  # noqa: BLE001
        log.warning("Graph Time Machine could not read closed session %s", merge_id, exc_info=True)
        return
    if not isinstance(tm, dict):
        return
    try:
        continue_after_conflict(tm)
    except Exception:  # noqa: BLE001 — the operation stays unfinished; the server start resumes it
        log.exception("Graph Time Machine could not go on after session %s", merge_id)


_installed = False


def install() -> None:
    """Once per process (the server start's ``recover``, or the first operation): the session close notice."""
    global _installed
    if _installed:
        return
    from flowgate.delivery.gate.repository import git_integration as db_git
    db_git.on_session_closed(_on_session_closed)
    _installed = True


def recover() -> None:
    """Server start, before the Graph execution recovery (which replays nothing of a Flow still unfinished here):
    every unfinished operation goes on from its journal."""
    try:
        install()
    except Exception:  # noqa: BLE001
        log.warning("Graph Time Machine session close notice not installed", exc_info=True)
    for flow_id, op in journal.unfinished():
        try:
            items = journal.entries(op["run_id"], op["operation_id"])
            started = journal.first(items, journal.STARTED)
            plan = (started or {}).get("plan")
            if not isinstance(plan, dict) or not isinstance(plan.get("commits"), list):
                log.error("Graph Time Machine operation %s has no plan; it stays unfinished", op["operation_id"])
                continue
            applied = journal.last(items, journal.GIT_APPLIED) or {}
            recorded = [r for r in applied.get("reverts") or () if isinstance(r, dict)]
            outcome = _finish(flow_id, op["run_id"], op["operation_id"], plan, None, resume=True,
                              recorded=recorded)
            log.info("Graph Time Machine recovery flow=%s operation=%s -> %s", flow_id, op["operation_id"],
                     outcome.get("operation_status"))
        except Exception:  # noqa: BLE001
            log.exception("Graph Time Machine recovery failed for %s", op.get("operation_id"))

