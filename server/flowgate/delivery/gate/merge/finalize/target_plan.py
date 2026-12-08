"""Planning and preview of a finalize target: the pinned target, the retarget refusal, the project default
target, the target of a new attempt and the preview of what merging into it would mean.

Split out of ``target.py``. ``target`` re-exports these names lazily (module ``__getattr__``), so importing them
from ``flowgate.delivery.gate.merge.finalize.target`` keeps working without an import cycle.
"""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Optional

from flowgate.infra.git.credentials import GitServiceError

from flowgate.delivery.gate.merge.finalize.target import (
    MergeTargetContext, WORKSPACE_TREE, _base_context, normalize_requested_target, project_base_branch,
    raise_if_base_checkout_off_branch, raise_if_workspace_unavailable, resolve_session_target,
    validate_target_branch, workspace_dir, workspace_key,
)


def fixed_target_of_group(group_id: str) -> Optional[MergeTargetContext]:
    """The target pinned by this group's open finalize attempt, if any."""
    from flowgate.delivery.gate.merge import review as _gs
    session = _gs.db_git.get_open_session_by_group(group_id)
    if session is None or _gs.db_git.session_kind(session) != _gs.db_git.SESSION_KIND_MERGE:
        return None
    return resolve_session_target(session)


def raise_if_retarget(group_id: str, requested: Optional[str]) -> Optional[MergeTargetContext]:
    """Retarget contract: an open attempt's target never changes.

    Omitting the target is NOT a retarget request — it continues with the pinned
    target. Naming a different one is refused with the pinned target + start."""
    fixed = fixed_target_of_group(group_id)
    if fixed is not None and requested is not None and requested != fixed.target_branch:
        raise GitServiceError(
            409, "merge_target_locked",
            f"an open finalize attempt is pinned to '{fixed.target_branch}'",
            details={
                "target_branch": fixed.target_branch,
                "requested_target_branch": requested,
                "started_at": fixed.started_at,
                "merge_id": fixed.merge_id,
            },
        )
    return fixed


def set_project_default_target(project_id: str, requested: Optional[str]) -> dict:
    """Directly set/clear the project's suggested finalize target (the earlier implementation's
    "set/change merge target" action, distinct from actually running a branch
    merge). Reuses the same server-side allow-list a finalize attempt is
    checked against — never trusts the UI's filtered branch list alone."""
    from flowgate.delivery.gate.merge import review as _gs
    branch = normalize_requested_target(requested)
    if branch is None:
        _gs.db_git.set_default_merge_target(project_id, None)
        return {"ok": True, "default_merge_target": None}
    validate_target_branch(project_id, _gs._base_root_of(project_id), branch)
    _gs.db_git.set_default_merge_target(project_id, branch)
    return {"ok": True, "default_merge_target": branch}


def plan_finalize_target(
    group_id: str, project_id: str, cfg: dict, requested: Optional[str],
) -> MergeTargetContext:
    """Resolve + validate the target for a NEW attempt. Called once before the
    project lock (cheap reject) and again right after it (the real guard)."""
    from flowgate.delivery.gate.merge import review as _gs
    fixed = raise_if_retarget(group_id, requested)
    if fixed is not None:
        return fixed
    base_branch = project_base_branch(cfg)
    # before the base/non-base split and outside the work-base
    # re-wrap below, so the code reaches the caller unchanged and no attempt opens.
    raise_if_base_checkout_off_branch(project_id, base_branch)
    # (W7): an omitted target is the GROUP's work base,
    # never the project base -- merging a branch forked from ``v0.2`` into ``main``
    # would carry the whole ``main..v0.2`` history along.  The project's remembered
    # default target is a UI suggestion only and does not participate here.
    defaulted = requested is None
    branch = requested or default_target_of_group(project_id, group_id, cfg)
    if branch == base_branch:
        return replace(_base_context(project_id, base_branch), defaulted_to_work_base=defaulted)
    try:
        validate_target_branch(project_id, _gs._base_root_of(project_id), branch)
    except GitServiceError as exc:
        if not defaulted:
            raise
        # A work base that cannot be a target is refused, not silently replaced
        # by the project base.
        raise GitServiceError(
            exc.status, "merge_target_work_base_invalid",
            "the group's work base cannot be used as the merge target; choose a target explicitly",
            details={**(exc.details or {}), "work_base_ref": branch, "cause": exc.code},
        ) from exc
    raise_if_workspace_unavailable(project_id, branch)
    wdir = workspace_dir(project_id, branch)
    return MergeTargetContext(
        project_id=project_id, base_branch=base_branch, target_branch=branch,
        is_project_base=False, root=wdir / WORKSPACE_TREE, workspace_dir=wdir,
        workspace_key=workspace_key(branch), defaulted_to_work_base=defaulted,
    )


def default_target_of_group(project_id: str, group_id: str, cfg: Optional[dict]) -> str:
    """The merge target an omitted request means: the group's work base."""
    from flowgate.delivery.gate.merge import review as _gs
    return (
        _gs.resolve_group_work_base_ref(project_id, group_id, config=cfg)
        or project_base_branch(cfg)
    )


def preview_target(
    group_id: str, requested: Optional[str] = None, *,
    work_base_ref: Optional[str] = None, floor_sha: Optional[str] = None,
) -> dict:
    """What merging this group into ``requested`` (or its default) would mean.

    Read-only.  ``incoming_work_base_commits`` counts work-base commits the target
    does not contain yet -- history that would flow into the target alongside the
    group's own change when the target is not the group's work base.

    ``work_base_ref`` / ``floor_sha`` stand in for the group's
    current work base and its scope floor (a check card's execution re-checks against
    what its confirm recorded); ``scope_floor`` is the commit-ish the count used
    (None when nothing was counted).
    """
    from flowgate.delivery.gate.merge import review as _gs
    project_id = _gs._project_of_group(group_id)
    cfg = _gs.db_git.get_config(project_id) or {}
    base_branch = project_base_branch(cfg)
    work_base_ref = work_base_ref or default_target_of_group(project_id, group_id, cfg)
    target = normalize_requested_target(requested) or work_base_ref
    is_work_base = target == work_base_ref
    preview = {
        "target_branch": target,
        "work_base_ref": work_base_ref,
        "project_base_branch": base_branch,
        "is_work_base": is_work_base,
        "is_project_base": target == base_branch,
        "unmerge_supported": target == base_branch,
        "incoming_work_base_commits": None,
        "scope_floor": None,
        "warnings": [],
    }
    preview["warnings"] = _preview_warnings(target, work_base_ref, base_branch)
    base_root = _gs._base_root_of(project_id)
    if is_work_base or base_root is None or not (base_root / ".git").exists():
        return preview
    upper = floor_sha or work_base_floor(project_id, group_id, base_root, cfg, work_base_ref)
    if not _gs._ref_exists(base_root, f"refs/heads/{target}"):
        return preview
    preview["scope_floor"] = upper
    proc = _gs._run_git(["rev-list", "--count", f"refs/heads/{target}..{upper}"], cwd=base_root)
    if proc.returncode == 0:
        try:
            preview["incoming_work_base_commits"] = int((proc.stdout or "0").strip())
        except ValueError:
            pass
    return preview


def _preview_warnings(target: str, work_base_ref: str, base_branch: str) -> list:
    warnings = []
    if target != work_base_ref:
        warnings.append("target_differs_from_work_base")
    if target != base_branch:
        warnings.append("unmerge_unsupported_for_non_base_target")
    return warnings


def work_base_floor(project_id: str, group_id: str, base_root: Path, cfg: Optional[dict],
                    work_base_ref: str) -> str:
    """The upper end of :func:`preview_target`'s incoming count: the group's verified
    scope floor, else where a new group branch would fork from its work base.

    The preview's own (display) floor, unchanged; the check card judgement never uses it --
    it passes a floor read without a write and refuses when there is none
    (:func:`check_scope_floor`)."""
    from flowgate.delivery.gate.merge import review as _gs
    state = _gs.db_git.get_state(group_id) or {}
    upper = None
    try:
        branch = (state.get("branch") or "").strip()
        if branch and _gs._ref_exists(base_root, f"refs/heads/{branch}"):
            upper = _gs.resolve_scope_floor(
                project_id, group_id, base_root, state=state, config=cfg,
                head=f"refs/heads/{branch}",
            )["floor_sha"]
    except GitServiceError:
        upper = None
    if upper is None:
        upper = _gs._worktree_start_point(base_root, work_base_ref)
    return upper
