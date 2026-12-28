"""What must hold before a rewind that moves branches starts. Every refusal is told at once and nothing was changed.

``open_session`` takes the group's G and reads Git before the Flow guard, ``in_records`` is asked in the Flow guard that
writes the operation's ``started`` entry. Both answer reasons as an assessment holds them (codes:
``branch_move.REFUSALS``).
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

import sqlalchemy as sa

from flowgate.delivery.gate.merge import review as git
from flowgate.delivery.gate.merge.commit import cancel_dirty_paths
from flowgate.flow.graph.run.execution import lines
from flowgate.flow.graph.store import run_store
from flowgate.flow.graph.time_machine import branch_move as contract, move_targets, published, pulls
from flowgate.flow.graph.time_machine.git_revert_state import GitReadError, _admit, _reflection
from flowgate.infra.db import operation_job, tables

_ENDED = ("completed", "failed", "cancelled")           # self-check runs
_TEST_WAITS = ("queued", "pending", "picked", "running", "cancelling")

_a = tables.graph_node_attempts.c
_r = tables.graph_runs.c
_j = tables.operation_job.c
_s = tables.tr_self_check_runs.c
_c = tables.graph_node_command_runs.c
_t = tables.test_runs.c
_d = tables.documents.c
_h = tables.tr_history_recovery.c
_p = tables.tr2_approval_attempts.c


def _refused_session(flow_id: str, opened: dict) -> dict:
    reason, sub = opened.get("blocked_reason"), opened.get("block_sub")
    if reason == "already_merged":
        return {"code": contract.ALREADY_PUBLISHED}
    if reason == "no_worktree":
        from flowgate.delivery.gate.decisions.publish import cleanup
        return {"code": contract.WORK_SLOT_RELEASED if cleanup.slot_released(flow_id) else "no_worktree", "sub": sub}
    return {"code": "git_revert_blocked", "reason": reason, "sub": sub, "compensated": False}


def open_session(flow_id: str, found: dict) -> tuple[Optional[dict], list[dict]]:
    """The Git session the operation goes on in and what Git says against it; no session when it cannot be opened."""
    opened = git.open_cancel_session(flow_id, [], owned_dirt=_admit)
    if not opened.get("ok"):
        return None, [_refused_session(flow_id, opened)]
    session = opened["session"]
    try:
        return session, _in_git(session, flow_id, found)
    except GitReadError as exc:
        return session, [{"code": contract.COMMITS_UNVERIFIED, "detail": str(exc)[:200]}]
    except BaseException:
        close_session(session)
        raise


def close_session(session: dict) -> None:
    git.close_cancel_session(session)


def _in_git(session: dict, flow_id: str, found: dict) -> list[dict]:
    repo, project_id = Path(session["wt_path"]), session["project_id"]
    reasons = []
    forwarded = set(pulls.bases(found["targets"]))
    out = published.published(project_id, flow_id, repo, lines.flow_branch(flow_id),
                              move_targets.taken_out(found["targets"]) - forwarded, forwarded)
    if out:
        reasons.append({"code": contract.ALREADY_PUBLISHED, "commit_shas": sorted(out)})
    for move in found["moves"]:
        root = repo if move["line_no"] <= lines.FIRST_LINE else lines.line_root(project_id, move["branch"])
        if not root.is_dir() or not any(root.iterdir()):
            continue
        busy = git.check_git_operation_in_progress(root) is not None or git._unmerged_paths(root)
        paths = cancel_dirty_paths(root)        # new files too; what tools leave behind does not count
        if paths is None:
            raise GitReadError(f"changes of {move['branch']} unreadable")
        if paths or busy:
            reasons.append({"code": contract.WORKTREE_DIRTY, "branch": move["branch"], "paths": paths[:50]})
    seen: dict = {}
    for target in move_targets.reverted(found["targets"], found["drop"]):
        _commit, why = _reflection(flow_id, target, seen)
        if why:
            reasons.append({"code": why, "commit_sha": target["commit_sha"], "node_key": target["node_key"]})
    return reasons


def _json(value) -> dict:
    try:
        found = json.loads(value) if isinstance(value, str) else value
    except ValueError:
        return {}
    return found if isinstance(found, dict) else {}


def _jobs(flow_id: str) -> list[dict]:
    if not run_store.get_store().table_exists("operation_job"):
        return []
    return run_store._all(
        sa.select(_j.job_id, _j.kind, _j.status, _j.payload).where(_j.group_id == flow_id)
        .order_by(_j.created_at, _j.job_id))


def _chat_works(flow_id: str) -> bool:
    from flowgate.ai.invoke import service as ai_invoke_service
    return any(str(run.get("doc_ref") or "").endswith("-CH")
               for run in ai_invoke_service.list_live_runs(group_id=flow_id) or ())


def _checks_run(flow_id: str) -> list[str]:
    """Self-checks, commands and test runs of the Flow that wait or run."""
    found = [row["id"] for row in run_store._all(
        sa.select(_s.self_check_run_id.label("id")).where(_s.group_id == flow_id, _s.status.not_in(_ENDED)))]
    found += [row["id"] for row in run_store._all(
        sa.select(_c.command_run_id.label("id")).where(_c.group_id == flow_id, _c.finished_at.is_(None)))]
    found += [row["id"] for row in run_store._all(
        sa.select(_t.run_id.label("id")).select_from(tables.test_runs)
        .join(tables.documents, _d.doc_id == _t.doc_id)
        .where(_d.group_id == flow_id, _t.status.in_(_TEST_WAITS)))]
    return [str(item) for item in found]


def in_records(flow_id: str, impact: dict, found: dict) -> list[dict]:
    from flowgate.delivery.gate.decisions import repository as gates
    reasons = []

    def refuse(code: str, **params) -> None:
        reasons.append({"code": code, **params})

    moved = set(found["moved"])
    if published.terminal(flow_id):
        refuse(contract.ALREADY_PUBLISHED)
    if _chat_works(flow_id):
        refuse(contract.CHAT_AI_ACTIVE)
    held = gates.reservations_of_group(flow_id)
    if held:
        refuse(contract.GATE_DECISION_RESERVED, decision_ids=[row["decision_id"] for row in held])
    checks = _checks_run(flow_id)
    if checks:
        refuse(contract.CHECKS_IN_PROGRESS, run_ids=checks)
    jobs = _jobs(flow_id)
    waiting = [{"job_id": job["job_id"], "kind": job["kind"]} for job in jobs
               if job["status"] not in operation_job.TERMINAL_STATUSES]
    waiting += [{"job_id": row["recovery_id"], "kind": "tr_history_recovery"} for row in run_store._all(
        sa.select(_h.recovery_id).where(_h.group_id == flow_id, _h.resolution.is_(None)))]
    if waiting:
        refuse(contract.GIT_JOBS_IN_PROGRESS, jobs=waiting)
    approvals = run_store._all(sa.select(_p.tr2_doc_id).where(
        _p.group_id == flow_id, _p.state.in_(["in_progress", "recovery_required"])))
    if approvals:
        refuse(contract.APPROVAL_IN_PROGRESS, doc_ids=sorted({row["tr2_doc_id"] for row in approvals}))
    open_now = [row["attempt_id"] for row in run_store._all(
        sa.select(_a.attempt_id, _a.node_key, _a.input_commit).select_from(tables.graph_node_attempts)
        .join(tables.graph_runs, _r.run_id == _a.run_id).where(_r.group_id == flow_id, _a.status == "active"))
        if row["node_key"] not in impact["node_keys"] and row["input_commit"] in moved]
    if open_now:
        refuse(contract.ATTEMPT_WORKSPACE_OPEN, attempt_ids=open_now)
    prepared = [job for job in jobs if job["kind"] == "worktree_provision"][-1:]
    if prepared and prepared[0]["status"] == "failed" and _json(prepared[0]["payload"]).get("start_point") in moved:
        refuse(contract.WORKSPACE_JOB_FAILED, job_id=prepared[0]["job_id"])
    state = git.db_git.get_state(flow_id) or {}
    if state.get("work_base_state") not in (git.db_git.WORK_BASE_VERIFIED, git.db_git.WORK_BASE_CONFIRMED) \
            or git.db_git.final_approval_retry_context(state) or state.get("merge_commit") \
            or git.db_git.work_base_evidence(state).get("terminal_commit") in moved:
        refuse(contract.WORK_BASE_UNSETTLED, state=state.get("work_base_state"))
    return reasons
