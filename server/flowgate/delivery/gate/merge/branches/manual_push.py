"""Merge results of a manual merge and their follow-up push: the per-target result view, the
request-time checks of a push, and the push job (re-validation, pin and push, finish).

Split out of ``manual.py``, which imports every name here back, so
``flowgate.delivery.gate.merge.branches.manual`` still exports them. This module must not
import ``manual`` (that would add an import cycle).
"""
from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Optional

from flowgate.infra.db import operation_job as db_jobs

from flowgate.delivery.gate.publish import approval_freeze
from flowgate.delivery.gate.publish import base as base_publish
from flowgate.delivery.gate.publish import finalize as finalize_publish
from flowgate.delivery.gate.publish import push_reject
from flowgate.delivery.gate.decisions.publish import redact
from flowgate.delivery.gate.jobs import store as store
from flowgate.infra.git.locks import manager as locks
from flowgate.delivery.gate.merge.finalize import target as merge_target
from flowgate.infra.git.credentials import GitServiceError
from flowgate.infra.git.refs import _full_sha_matches, _is_ancestor, _rev_parse

# The logger of ``manual.py``, where this code lived: log records keep their logger name.
_log = logging.getLogger("flowgate.delivery.gate.merge.branches.manual")

MERGE_RESULT_PUSH = base_publish.MERGE_RESULT_PUSH
_SHA_RE = re.compile(r"^[0-9a-f]{7,40}$", re.IGNORECASE)


def _gs():
    from flowgate.delivery.gate.merge import review as git_service
    return git_service


def _run_job(project_id: str, group_id: str, req: dict, payload: dict) -> dict:
    """base_publish's request run; a queued answer also names the job phase and, for a
    Group an approval froze, the earlier implementation reason ``group_frozen_for_approval``."""
    try:
        return base_publish._run_request(project_id, group_id, req, payload)
    except GitServiceError as exc:
        job_id = (exc.details or {}).get("job_id") if exc.code in ("git_busy", "recovery_required") else None
        if job_id:
            job = store.get_job(job_id) or {}
            exc.details["phase"] = job.get("phase")
            if job.get("blocked_operation") == "approval_freeze":
                exc.details["reason_code"] = "group_frozen_for_approval"
        raise


# ── E10 (the earlier implementation) ─────────────────────────────────────────────────────────

def _group_blocker(group_id: str, state: dict) -> Optional[str]:
    gs = _gs()
    status = state.get("status") or "none"
    if status in ("merging", "conflict"):
        return status
    session = gs.db_git.get_open_session_by_group(group_id)
    return gs.db_git.session_kind(session) if session is not None else None


def _count(repo: Path, spec: str) -> Optional[int]:
    proc = _gs()._run_git(["rev-list", "--count", spec], cwd=repo)
    if proc.returncode != 0:
        return None
    try:
        return int((proc.stdout or "").strip())
    except ValueError:
        return None


def _remote_view(base_root: Optional[Path], branch: str, merge_commit: Optional[str]) -> tuple[dict, Optional[bool]]:
    """Local refs only (Fetch refreshes them): the remote view of one result and whether
    the local target still contains the merge commit (None = cannot tell)."""
    gs = _gs()
    view = {"measured": False, "remote_branch_missing": None, "local_ahead_count": None,
            "contains_merge_commit": None}
    if base_root is None or not (base_root / ".git").exists() or not merge_commit:
        return view, None
    local_ref, remote_ref = f"refs/heads/{branch}", f"refs/remotes/origin/{branch}"
    local_contains = _is_ancestor(base_root, merge_commit, local_ref) if gs._ref_exists(base_root, local_ref) else False
    if not gs._ref_exists(base_root, remote_ref):
        view.update(measured=local_contains is not None, remote_branch_missing=True,
                    contains_merge_commit=False,
                    local_ahead_count=_count(base_root, local_ref) if local_contains is not None else None)
        return view, local_contains
    contains = _is_ancestor(base_root, merge_commit, remote_ref)
    ahead = _count(base_root, f"{remote_ref}..{local_ref}") if gs._ref_exists(base_root, local_ref) else 0
    view.update(measured=contains is not None and local_contains is not None,
                remote_branch_missing=False, contains_merge_commit=contains, local_ahead_count=ahead)
    return view, local_contains


def _result_row(rec: dict, base_root: Optional[Path], base_branch: str, blocker: Optional[str]) -> dict:
    branch = rec["target_branch"]
    is_base = branch == base_branch
    remote, local_contains = _remote_view(base_root, branch, rec["merge_commit"])
    if not remote["measured"]:
        reason = "unmeasured"
    elif remote["contains_merge_commit"] and remote["local_ahead_count"] == 0:
        reason = "already_published"
    elif not local_contains:
        reason = "target_moved"
    elif blocker is not None:
        reason = "group_blocked"
    else:
        reason = None
    return {
        "merge_id": rec["merge_id"],
        "target": {"target_branch": branch, "target_kind": "branch", "target_group_id": None,
                   "managed_workspace": not is_base, "is_project_base": is_base,
                   "unmerge_supported": False, "merge_id": rec["merge_id"],
                   "started_at": rec["started_at"], "legacy": False},
        "merge_commit": rec["merge_commit"],
        "pushed": rec["pushed"], "recovered": rec["recovered"], "completed_at": rec["completed_at"],
        "remote": remote,
        "push_available": reason is None,
        "push_blocked_reason": reason,
    }


def merge_results_view(group_id: str) -> dict:
    """GET …/merge-result: one row per target (its latest completed manual merge)."""
    gs = _gs()
    project_id = gs._project_of_group(group_id)
    cfg = gs.db_git.get_config(project_id) or {}
    state = gs.db_git.get_state(group_id) or {}
    base_root = gs._base_root_of(project_id)
    base_branch = merge_target.project_base_branch(cfg)
    blocker = _group_blocker(group_id, state)
    rows = [_result_row(rec, base_root, base_branch, blocker)
            for rec in merge_target.manual_merge_results(group_id)]
    return {"group_status": state.get("status") or "none", "results": rows,
            "push_candidates": sum(1 for r in rows if r["push_available"]),
            "group_blocker": blocker}


# ── E11 ────────────────────────────────────────────────────────────

def _require_group_valid(group_id: str) -> None:
    gs = _gs()
    state = gs.db_git.get_state(group_id) or {}
    status = state.get("status") or "none"
    if status in ("merging", "conflict"):
        raise GitServiceError(409, "invalid_state", "the group has a merge in progress",
                              details={"status": status})
    session = gs.db_git.get_open_session_by_group(group_id)
    if session is not None:
        raise GitServiceError(409, "invalid_state", "a Git session of this group is open",
                              details={"session_kind": gs.db_git.session_kind(session)})


def _require_standing(group_id: str, merge_id, merge_commit: str) -> dict:
    row, latest = merge_target.manual_merge_standing(group_id, merge_id)
    if row is None:
        raise GitServiceError(409, "merge_result_missing",
                              "merge_id is not a completed manual merge of this group",
                              details={"merge_id": merge_id})
    if row["rolled_back"]:
        raise GitServiceError(409, "merge_target_moved", "the merge was rolled back from the target branch",
                              details={"target_branch": row["target_branch"], "reason": "rolled_back"})
    if latest is not None and latest["merge_id"] != row["merge_id"]:
        raise GitServiceError(409, "stale_target", "a newer manual merge of this target exists",
                              details={"reason": "superseded", "merge_id": row["merge_id"],
                                       "latest_merge_id": latest["merge_id"]})
    if not _full_sha_matches(row["merge_commit"] or "", merge_commit):
        raise GitServiceError(409, "stale_target", "merge_commit does not match the merge result",
                              details={"reason": "merge_commit_mismatch", "merge_id": row["merge_id"]})
    return row


def _require_target_contains(base_root: Path, branch: str, sha: str) -> None:
    gs = _gs()
    contained = (_is_ancestor(base_root, sha, f"refs/heads/{branch}")
                 if gs._ref_exists(base_root, f"refs/heads/{branch}") else False)
    if contained is None:
        raise GitServiceError(500, "git_error", "Git command failed")
    if not contained:
        raise GitServiceError(409, "merge_target_moved", "the target branch no longer contains the merge",
                              details={"target_branch": branch})


def _require_target_owner(project_id: str, branch: str, is_base: bool) -> None:
    gs = _gs()
    if is_base:
        gs.guard_base_free(project_id)
    else:
        merge_target.raise_if_workspace_unavailable(project_id, branch)


def _push_seq(group_id: str, merge_id: int) -> int:
    """Terminal ``merge_result_push`` jobs of this merge result. In-flight duplicates share
    one job; once a push job ends (succeeded, failed or cancelled) the next request is a
    new job that re-fetches and re-validates under the locks (a remote rewound after an
    earlier success is pushed again; an already published one ends without a push)."""
    jobs = db_jobs.jobs_of_group(group_id, base_publish.KIND, db_jobs.TERMINAL_STATUSES)
    count = 0
    for job in jobs:
        payload = approval_freeze._json(job.get("payload"))
        if payload.get("action") == MERGE_RESULT_PUSH and payload.get("merge_id") == merge_id:
            count += 1
    return count


def request_result_push(group_id: str, merge_id=None, merge_commit=None) -> dict:
    """POST …/merge-result/push: request-time checks, then the job run once here."""
    gs = _gs()
    if merge_id is None or merge_commit is None:
        raise GitServiceError(422, "invalid_request", "merge_id and merge_commit are required")
    if isinstance(merge_id, bool) or not isinstance(merge_id, int) or merge_id <= 0:
        raise GitServiceError(422, "invalid_request", "merge_id must be a positive integer")
    commit = merge_commit.strip().lower() if isinstance(merge_commit, str) else ""
    if not _SHA_RE.match(commit):
        raise GitServiceError(422, "invalid_request",
                              "merge_commit must be a 7 to 40 character hexadecimal sha")
    project_id = gs._project_of_group(group_id)
    cfg = gs._require_enabled_config(project_id)
    base_root = gs._base_root_of(project_id)
    if base_root is None or not (base_root / ".git").exists():
        raise GitServiceError(409, "invalid_state", "base checkout is not available")
    row = _require_standing(group_id, merge_id, commit)
    _require_group_valid(group_id)
    branch = row["target_branch"]
    full = _rev_parse(base_root, row["merge_commit"]) or row["merge_commit"]
    _require_target_contains(base_root, branch, full)
    is_base = branch == merge_target.project_base_branch(cfg)
    _require_target_owner(project_id, branch, is_base)
    if not gs.git_available():
        raise GitServiceError(500, "git_unavailable",
                              "git binary not found on server (install git in the runtime image)")
    payload = {"action": MERGE_RESULT_PUSH, "group_id": group_id, "merge_id": row["merge_id"],
               "merge_commit": full, "target_branch": branch, "is_project_base": is_base}
    req = {"action": MERGE_RESULT_PUSH,
           "source_identity": f"{group_id}:{row['merge_id']}:{full}:{_push_seq(group_id, row['merge_id'])}"}
    job = _run_job(project_id, group_id, req, payload)
    out = dict(approval_freeze._json(job.get("result")) or {})
    result = dict(out.get("result") or {})
    result["job_id"] = job["job_id"]
    return result


def _origin_contains(project_id: str, repo: Path, branch: str, sha: str) -> Optional[bool]:
    """Under R: origin synced with the config, its refs fetched with pruning (a branch
    deleted on origin loses its stale tracking ref), then ancestry."""
    return merge_target.origin_branch_contains(project_id, repo, branch, sha)


def _revalidate(project_id: str, group_id: str, p: dict) -> Path:
    """ 1..5 under G, B/W and R (first run and every resume). Returns the
    repository the push runs from."""
    gs = _gs()
    _require_group_valid(group_id)
    _require_standing(group_id, p["merge_id"], p["merge_commit"])
    cfg = gs.db_git.get_config(project_id) or {}
    if (p["target_branch"] == merge_target.project_base_branch(cfg)) != bool(p["is_project_base"]):
        raise GitServiceError(409, "stale_target", "the project base changed while the push waited",
                              details={"reason": "base_changed", "merge_id": p["merge_id"]})
    base_root = gs._base_root_of(project_id)
    if base_root is None or not (base_root / ".git").exists():
        raise GitServiceError(409, "invalid_state", "base checkout is not available")
    _require_target_contains(base_root, p["target_branch"], p["merge_commit"])
    _require_target_owner(project_id, p["target_branch"], bool(p["is_project_base"]))
    return base_root


def _push_answer(ctx: store.JobContext, p: dict, ev: dict) -> dict:
    plan = ev.get("plan") or {}
    return {"ok": True, "result": {
        "pushed_ref": f"refs/heads/{p['target_branch']}", "pushed_head": plan.get("h1"),
        "target_branch": p["target_branch"], "is_project_base": bool(p["is_project_base"]),
        "merge_id": p["merge_id"], "merge_commit": p["merge_commit"],
        "already_published": bool(ev.get("already_published")), "phase": "done"}}


def _run_result_push(ctx: store.JobContext) -> Optional[store.RunResult]:
    held: list = []
    try:
        phase = ctx.job.get("phase") or "start"
        if phase == "done":
            return None
        p = approval_freeze._json(ctx.job.get("payload"))
        project_id, group_id = ctx.job["project_id"], ctx.job["group_id"]
        target_lock = (("B", None, None, "publish") if p.get("is_project_base")
                       else ("W", None, p.get("target_branch"), "publish"))
        finalize_publish._admit(ctx, p, held, wanted=[
            ("G", group_id, None, "publish"), target_lock, ("R", None, None, "publish")])
        if phase != "pushed":
            try:
                base_root = _revalidate(project_id, group_id, p)
            except GitServiceError as exc:
                if exc.code == "git_error":
                    raise base_publish._transient("ref_check_failed")
                raise finalize_publish._fail(exc)
            _pin_and_push(ctx, p, base_root, phase)
        _finish_push(ctx, p)
        return None
    except base_publish._Stop as stop:
        return stop.result
    finally:
        finalize_publish._release_all(ctx, held)


def _pin_and_push(ctx: store.JobContext, p: dict, base_root: Path, phase: str) -> None:
    """start/planned -> pushed: h1 pinned under the locks, then exactly h1 is pushed."""
    gs = _gs()
    branch, project_id = p["target_branch"], ctx.job["project_id"]
    tip = base_publish._rev(base_root, f"refs/heads/{branch}")
    if tip is base_publish._READ_ERROR:
        raise base_publish._transient("ref_check_failed")
    if not tip:
        raise finalize_publish._fail(GitServiceError(
            409, "merge_target_moved", "the target branch no longer contains the merge",
            details={"target_branch": branch}))
    ev = approval_freeze._json(ctx.job.get("evidence"))
    plan = ev.get("plan") if phase == "planned" else None
    if plan:
        kept = _is_ancestor(base_root, plan["h1"], tip)
        if kept is None:
            raise base_publish._transient("ref_check_failed")
        if not kept:
            # A history a person dropped is never pushed again.
            raise finalize_publish._fail(GitServiceError(
                409, "merge_target_moved", "the target branch no longer contains the pinned head",
                details={"target_branch": branch}))
        h1 = plan["h1"]
    else:
        h1 = tip
        plan = {"h1": h1, "merge_commit": p["merge_commit"], "remote_ref": f"refs/heads/{branch}"}
        store.ensure_lease(ctx)
        base_publish._phase(ctx, "planned", plan=plan)
    published = _origin_contains(project_id, base_root, branch, h1)
    if published is None:
        raise base_publish._transient("remote_head_unknown")
    if published:
        base_publish._phase(ctx, "pushed", remote_head=h1, already_published=phase == "start")
        return
    cfg = gs.db_git.get_config(project_id) or {}
    store.ensure_lease(ctx)
    proc = gs._run_git(["push", "origin", f"{h1}:refs/heads/{branch}"], cwd=base_root,
                       timeout=gs.GIT_NET_TIMEOUT_SEC, username=cfg.get("username"),
                       secret=gs._load_secret_for(cfg) or "")
    if proc.returncode != 0:
        landed = _origin_contains(project_id, base_root, branch, h1)
        if landed is None:
            raise base_publish._transient("push_result_unknown")
        if not landed:
            remote = f"refs/remotes/origin/{branch}"
            ahead, local_ahead = push_reject.measure(
                base_root, remote if gs._ref_exists(base_root, remote) else None, h1, f"refs/heads/{branch}")
            reject = push_reject.build(proc, redact.secrets_of(cfg), remote_ahead=ahead, local_ahead=local_ahead)
            store.ensure_lease(ctx)
            base_publish._phase(ctx, "planned", push_reject=reject)
            _log.warning("merge result push rejected: job=%s kind=%s", ctx.job_id, reject["kind"])
            raise finalize_publish._fail(GitServiceError(
                500, push_reject.error_code(proc.stderr), "Git push was rejected",
                diagnostic=gs._last_line(proc.stderr)))
    base_publish._phase(ctx, "pushed", remote_head=h1, already_published=False)


def _finish_push(ctx: store.JobContext, p: dict) -> None:
    gs = _gs()
    ev = approval_freeze._json(ctx.job.get("evidence"))
    finalize_publish._finish(ctx, _push_answer(ctx, p, ev))
    if p.get("is_project_base"):
        try:
            gs._emit_pending_changed(ctx.job["project_id"], None, None)
        except Exception:
            _log.warning("merge result push emit failed for %s", ctx.job["project_id"], exc_info=True)
