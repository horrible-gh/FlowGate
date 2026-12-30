"""Group update from the work base: the entry points and the untracked-file recovery.

Split out of ``service.py``; the locked body of the update stays there. ``service`` re-exports
these names lazily (module ``__getattr__``), so importing them from
``flowgate.delivery.gate.merge.finalize.service`` keeps working without an import cycle.
"""
from __future__ import annotations

import re
import uuid
from pathlib import Path
from typing import Optional

from flowgate.infra.git.base.slot import default_base_commit_message
from flowgate.infra.git.credentials import GitServiceError, _author_env_from_cfg
from flowgate.infra.git.refs import _untracked_files
from flowgate.delivery.gate.merge.finalize.service import _update_from_base_locked
from flowgate.delivery.gate.merge.finalize.service_helpers import (
    _group_lock,
    _group_unlock,
    _tracked_merge_blockers,
    _untracked_merge_blockers,
)
from flowgate.shared import ai_run_ports


def _finalize_context(group_id: str) -> tuple[dict, dict, str, Path, Path]:
    """(cfg, state, project_id, base_root, wt_path) with the entry guards applied."""
    from flowgate.delivery.gate.merge import review as _gs
    project_id = _gs._project_of_group(group_id)
    cfg = _gs.db_git.get_config(project_id)
    state = _gs.db_git.get_state(group_id)
    if cfg is None or not cfg.get("enabled") or state is None or not state.get("worktree_registered"):
        raise GitServiceError(
            409, "invalid_state", f"Git integration is not active for group '{group_id}'"
        )
    project_name = _gs._project_name(project_id)
    if not project_name:
        raise GitServiceError(404, "not_found", f"project '{project_id}' not found")
    base_branch = (cfg.get("base_branch") or "main").strip() or "main"
    base_root = _gs.src_root(project_name, base_branch)
    wt_path = _gs.src_root(project_name, state["branch"])
    return cfg, state, project_id, base_root, wt_path


def _guard_group_update_ai_idle(group_id: str) -> None:
    """Do not absorb or merge a worktree owned by a live AI run or valid lease."""
    from flowgate.ai.invoke.repository import group_ai_leases
    from flowgate.ai.invoke import service as ai_invoke_service

    if ai_invoke_service.has_active_run(group_id):
        raise GitServiceError(409, "run_already_active", "an AI run is active for this group")
    if group_ai_leases.get_active(group_id) is not None:
        raise GitServiceError(409, "group_lease_active", "an AI lease is active for this group")


def update_from_base(group_id: str, *, require_clean: bool = False, reconstruct: bool = False, before_update=None,
                     actor: Optional[str] = None) -> dict:
    """Explicit-only refresh from the group's effective work base; ``actor`` is the user who asked for it."""
    from flowgate.delivery.gate.merge import review as _gs
    _gs.guard_group_branch_merge_free(group_id)
    cfg, state, project_id, base_root, wt_path = _gs._finalize_context(group_id)
    if _gs.db_git.get_open_session_by_group(group_id) is not None:
        raise GitServiceError(409, "invalid_state", "resolve or abort the current group update first")
    _guard_group_update_ai_idle(group_id)
    _gs.guard_base_free(project_id)
    if not _gs.git_available():
        raise GitServiceError(500, "git_unavailable", "git binary not found on server")
    # unit 9a: G for the whole update; B and R only around the base fetch below.
    lock_ctx, lock_key = _group_lock(project_id, group_id, "group_update")
    try:
        _gs.guard_group_branch_merge_free(group_id)
        _guard_group_update_ai_idle(group_id)
        from flowgate.ai.invoke.repository import group_ai_leases
        from flowgate.ai.invoke import service as ai_invoke_service
        from flowgate.delivery.gate.merge.branches.manual import graph_execution_hooks

        # AI admission uses this same atomic group lease. Hold it across the
        # worktree mutation, so an AI start after the idle probe cannot pass.
        lease_run_id = f"group-update:{uuid.uuid4()}"
        # Taken inside the Flow guard, and only taken: the worktree work below runs outside it. (The hook comes through
        # ``manual``, the one module of this package that imports it.)
        lease = graph_execution_hooks.call(
            "guarded_lease", group_ai_leases.acquire,
            group_id=group_id, project_id=project_id, run_id=lease_run_id,
            chain_id=None, action_scope="group_update", worker_identity=None,
        )
        if lease is None or lease.get("run_id") != lease_run_id:
            raise GitServiceError(409, "group_lease_active", "an AI lease is active for this group")
        try:
            activated = group_ai_leases.activate(
                group_id, lease_run_id, None, "group_update", None,
                group_ai_leases.ACTIVE_HEARTBEAT_TTL_SEC,
            )
            if activated is None:
                raise GitServiceError(409, "group_lease_active", "group update lease was lost")
            if ai_invoke_service.has_active_run(group_id):
                raise GitServiceError(409, "run_already_active", "an AI run is active for this group")
            answer = _update_from_base_locked(group_id, cfg, state, project_id, base_root, wt_path,
                                              lock_ctx=lock_ctx, require_clean=require_clean, reconstruct=reconstruct,
                                              before_update=before_update, actor=actor)
        finally:
            group_ai_leases.release(group_id, lease_run_id, reason="group_update_finished")
    finally:
        _group_unlock(lock_ctx, lock_key)
    if (answer.get("result") or {}).get("status") == "updated" and not reconstruct:
        # The job of the pull's card was stored with the pull: it takes G itself, and no next card opens before the card
        # is there, so neither G nor the lease has to be held for it.
        ai_run_ports.base_pulled(group_id)
    return answer


def group_update_untracked_recover(
    group_id: str, files: list[str], action: str, message: Optional[str] = None
) -> dict:
    """Recover only paths that currently block base->group update in the group worktree."""
    from flowgate.delivery.gate.merge import review as _gs
    cfg, _state, project_id, base_root, wt_path = _gs._finalize_context(group_id)
    cleaned: list[str] = []
    for raw in files or []:
        path = str(raw or "").strip().replace("\\", "/")
        if not path or path.startswith("/") or re.match(r"^[A-Za-z]:", path) or ".." in path.split("/"):
            raise GitServiceError(422, "invalid_request", f"invalid path: {raw!r}")
        if path not in cleaned:
            cleaned.append(path)
    if not cleaned:
        raise GitServiceError(422, "invalid_request", "files must name at least one path")
    if action not in {"commit", "revert", "remove"}:
        raise GitServiceError(422, "invalid_request", "invalid recovery action")
    if not _gs.git_available():
        raise GitServiceError(500, "git_unavailable", "git binary not found on server")
    # unit 9a: the probe and the recovery touch only the Group worktree — G.
    lock_ctx, lock_key = _group_lock(project_id, group_id, "group_update")
    try:
        if _gs.db_git.get_open_session_by_group(group_id) is not None:
            raise GitServiceError(409, "invalid_state", "resolve or abort the current group update first")
        # (W6): classify blockers against the SAME source
        # the real update merges -- the group's work base start point -- not the
        # project base.
        base_branch = (cfg.get("base_branch") or "main").strip() or "main"
        work_base_ref = (
            _gs.resolve_group_work_base_ref(project_id, group_id, config=cfg) or base_branch
        )
        probe_ref = _gs._worktree_start_point(base_root, work_base_ref)
        probe = _gs._run_git(["merge", "--no-commit", "--no-ff", probe_ref], cwd=wt_path)
        untracked_blockers = _untracked_merge_blockers(probe.stderr) or []
        tracked_blockers = _tracked_merge_blockers(probe.stderr) or []
        blockers = tracked_blockers if action == "revert" else untracked_blockers
        # The probe is classification-only. Whether it stopped on a blocker,
        # entered conflicts, or produced a clean no-commit merge, restore HEAD
        # before applying the explicitly requested recovery.
        _gs._abort_merge(wt_path)
        unknown = [path for path in cleaned if path not in blockers]
        if unknown:
            raise GitServiceError(
                422, "invalid_request", "paths are not current group-update blockers",
                details={"files": unknown, "allowed": blockers, "scope": "group"},
            )
        if action == "commit":
            proc = _gs._run_git(["add", "--", *cleaned], cwd=wt_path)
            if proc.returncode == 0:
                subject = _gs.normalize_subject(message) or default_base_commit_message(cleaned)
                proc = _gs._run_git(
                    [*_gs._GIT_IDENT, "commit", "-m", subject], cwd=wt_path,
                    author_env=_author_env_from_cfg(cfg),
                )
        elif action == "revert":
            proc = _gs._run_git(["checkout", "HEAD", "--", *cleaned], cwd=wt_path)
        else:
            current = set(_untracked_files(wt_path, limit=0))
            if any(path not in current for path in cleaned):
                raise GitServiceError(422, "invalid_request", "remove accepts untracked files only")
            proc = _gs._run_git(["clean", "-f", "-q", "--", *cleaned], cwd=wt_path)
        if proc.returncode != 0:
            raise GitServiceError(500, "git_error", "Git command failed", diagnostic=_gs._last_line(proc.stderr))
        return {"ok": True, "result": {
            "action": action, "files": cleaned, "scope": "group",
            "remaining_untracked": _untracked_files(wt_path),
        }}
    finally:
        _group_unlock(lock_ctx, lock_key)
