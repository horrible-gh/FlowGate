"""Branch merges of the Branch Manager: merge endpoint identities, source and target
resolution (branch or managed worktree), the Git state checks on a worktree endpoint, and
the merge run itself (``merge_branches``, ``merge_no_ff``, ``run_merge``).

Split out of ``catalog.py``, which imports every name here back, so
``flowgate.delivery.gate.merge.branches.catalog`` still exports them. This module must not
import ``catalog`` (that would add an import cycle).
"""
from __future__ import annotations

import logging
import os
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Optional

from flowgate.infra.git.credentials import GitServiceError
from flowgate.infra.git.worktree.registry import read_worktrees
from flowgate.delivery.gate.merge.branches.catalog_names import (
    _branch_context,
    _one_line,
    _validate_merge_branch,
)

_log = logging.getLogger(__name__)


@dataclass(frozen=True)
class MergeEndpointIdentity:
    kind: str  # "branch" | "worktree"
    branch: str
    group_id: Optional[str] = None


@dataclass(frozen=True)
class ResolvedSource:
    kind: str
    branch: str
    group_id: Optional[str]
    head_sha: str
    root: Optional[Path] = None


@dataclass(frozen=True)
class ResolvedTarget:
    kind: str
    branch: str
    group_id: Optional[str]
    root: Path
    managed_workspace: bool


def check_git_operation_in_progress(root: Path) -> Optional[str]:
    """Check if a merge, rebase, cherry-pick, revert, or sequencer operation is in progress.

    Uses `git rev-parse --git-path` to correctly resolve worktree-specific Git paths.
    """
    from flowgate.delivery.gate.merge import review as _gs

    ops = [
        ("MERGE_HEAD", "merge"),
        ("REBASE_HEAD", "rebase"),
        ("rebase-merge", "rebase"),
        ("rebase-apply", "rebase"),
        ("CHERRY_PICK_HEAD", "cherry-pick"),
        ("REVERT_HEAD", "revert"),
        ("sequencer", "sequencer"),
    ]
    for git_rel, op_name in ops:
        proc = _gs._run_git(["rev-parse", "--git-path", git_rel], cwd=root)
        if proc.returncode == 0:
            out = (proc.stdout or "").strip()
            if out:
                p = Path(out)
                if not p.is_absolute():
                    p = (root / p).resolve()
                if p.exists():
                    return op_name
    return None


def _validate_worktree_git_metadata(
    base_root: Path, wt_path: Path, expected_branch: str
) -> None:
    from flowgate.delivery.gate.merge import review as _gs

    if not (wt_path / ".git").exists():
        raise GitServiceError(
            409, "branch_merge_worktree_identity_mismatch", "directory is not a Git worktree"
        )
    proc = _gs._run_git(["rev-parse", "--is-inside-work-tree"], cwd=wt_path)
    if proc.returncode != 0 or (proc.stdout or "").strip() != "true":
        raise GitServiceError(
            409, "branch_merge_worktree_identity_mismatch", "directory is not inside a Git worktree"
        )
    proc_base_common = _gs._run_git(["rev-parse", "--git-common-dir"], cwd=base_root)
    proc_wt_common = _gs._run_git(["rev-parse", "--git-common-dir"], cwd=wt_path)
    if proc_base_common.returncode != 0 or proc_wt_common.returncode != 0:
        raise GitServiceError(
            409, "branch_merge_worktree_identity_mismatch", "failed to resolve common Git directory"
        )
    base_common_raw = (proc_base_common.stdout or "").strip()
    wt_common_raw = (proc_wt_common.stdout or "").strip()
    base_common = Path(base_common_raw if Path(base_common_raw).is_absolute() else (base_root / base_common_raw)).resolve()
    wt_common = Path(wt_common_raw if Path(wt_common_raw).is_absolute() else (wt_path / wt_common_raw)).resolve()
    if os.path.normcase(str(base_common)) != os.path.normcase(str(wt_common)):
        raise GitServiceError(
            409,
            "branch_merge_worktree_identity_mismatch",
            "worktree does not share common Git directory with project base repository",
        )
    proc_list, entries = read_worktrees(base_root)
    if proc_list.returncode != 0:
        raise GitServiceError(
            409, "branch_merge_worktree_identity_mismatch", "failed to list repository worktrees"
        )
    reg_wts = {os.path.normcase(str(Path(entry.path).resolve())) for entry in entries}
    if os.path.normcase(str(wt_path.resolve())) not in reg_wts:
        raise GitServiceError(
            409,
            "branch_merge_worktree_identity_mismatch",
            "directory is not a registered worktree of the project base repository",
        )
    proc_branch = _gs._run_git(["symbolic-ref", "--short", "HEAD"], cwd=wt_path)
    if proc_branch.returncode != 0 or (proc_branch.stdout or "").strip() != expected_branch:
        raise GitServiceError(
            409,
            "branch_merge_worktree_identity_mismatch",
            f"worktree HEAD ref does not match registered branch '{expected_branch}'",
        )


def _resolve_worktree_endpoint(
    project_id: str,
    base_root: Path,
    endpoint: MergeEndpointIdentity,
    role: Literal["source", "target"],
) -> tuple[str, Path, str]:
    from flowgate.delivery.gate.merge import review as _gs
    from flowgate.workspace.project.repository import groups as db_groups

    group_id = endpoint.group_id
    if not group_id:
        raise GitServiceError(
            422,
            "branch_merge_worktree_group_required",
            f"group_id is required for worktree merge {role}",
        )
    group_rec = db_groups.get_by_id(group_id)
    if group_rec is None or group_rec.get("deleted_at") is not None:
        raise GitServiceError(
            404,
            "branch_merge_worktree_group_not_found",
            f"group '{group_id}' not found or deleted",
        )
    if group_rec.get("project_id") != project_id:
        raise GitServiceError(
            409,
            "branch_merge_worktree_project_mismatch",
            f"group '{group_id}' does not belong to project '{project_id}'",
        )
    state = _gs.db_git.get_state(group_id)
    if state is None:
        raise GitServiceError(
            404,
            "branch_merge_worktree_group_not_found",
            f"group '{group_id}' git state not found",
        )
    if state.get("project_id") != project_id:
        raise GitServiceError(
            409,
            "branch_merge_worktree_project_mismatch",
            f"group '{group_id}' does not belong to project '{project_id}'",
        )
    if not state.get("worktree_registered"):
        raise GitServiceError(
            409,
            "branch_merge_worktree_not_registered",
            f"worktree is not registered for group '{group_id}'",
        )
    ledger_branch = (state.get("branch") or "").strip()
    if not ledger_branch or ledger_branch != endpoint.branch:
        raise GitServiceError(
            409,
            "branch_merge_worktree_branch_mismatch",
            f"requested branch '{endpoint.branch}' does not match registered group branch '{ledger_branch}'",
        )
    project_name = _gs._project_name(project_id)
    if not project_name:
        raise GitServiceError(404, "not_found", f"project '{project_id}' not found")
    wt_path = _gs.src_root(project_name, ledger_branch)
    if wt_path is None or not wt_path.exists() or not wt_path.is_dir():
        raise GitServiceError(
            404,
            "branch_merge_worktree_not_found",
            f"worktree directory not found for group '{group_id}'",
        )
    _validate_worktree_git_metadata(base_root, wt_path, ledger_branch)
    op = check_git_operation_in_progress(wt_path)
    if op:
        raise GitServiceError(
            409,
            "branch_merge_worktree_git_operation_in_progress",
            f"Git operation '{op}' in progress on {role} worktree",
            {"operation": op, "role": role, "group_id": group_id},
        )
    return group_id, wt_path, ledger_branch


def resolve_source(
    project_id: str,
    base_root: Path,
    base_branch: str,
    endpoint: MergeEndpointIdentity,
) -> ResolvedSource:
    """Resolve and validate merge source endpoint."""
    from flowgate.delivery.gate.merge import review as _gs

    kind = endpoint.kind or "branch"
    if kind == "branch":
        _validate_merge_branch(project_id, base_root, endpoint.branch, "source")
        head_sha = _gs._rev_parse(base_root, f"refs/heads/{endpoint.branch}")
        if not head_sha:
            raise GitServiceError(404, "branch_merge_source_not_found", "source branch was not found")
        return ResolvedSource(
            kind="branch",
            branch=endpoint.branch,
            group_id=None,
            head_sha=head_sha,
            root=base_root,
        )

    if kind == "worktree":
        group_id, wt_path, ledger_branch = _resolve_worktree_endpoint(
            project_id, base_root, endpoint, "source"
        )
        head_sha = _gs._rev_parse(wt_path, "HEAD")
        if not head_sha:
            raise GitServiceError(500, "branch_merge_failed", "could not resolve HEAD of source worktree")
        return ResolvedSource(
            kind="worktree",
            branch=endpoint.branch,
            group_id=group_id,
            head_sha=head_sha,
            root=wt_path.resolve(),
        )

    raise GitServiceError(422, "branch_merge_invalid_kind", f"unsupported source kind '{kind}'")


def _validate_worktree_target_mutable(
    group_id: str,
    wt_path: Path,
    *,
    allow_merge_id: Optional[int] = None,
) -> None:
    """Re-check mutable target-worktree state.

    ``resolve_target`` calls this as the early preflight.  A worktree merge calls it
    again *after* ``open_attempt`` has made the branch-merge claim durable, closing
    the preflight -> claim ownership gap.  Only that attempt's own claim may pass
    the second check; every other claim remains a conflict.
    """
    from flowgate.delivery.gate.merge.branches import merge as branch_merge
    from flowgate.infra.git.refs import _dirty, _dirty_files
    from flowgate.delivery.gate.merge import review as _gs
    from flowgate.ai.invoke.repository import group_ai_leases
    from flowgate.ai.invoke import service as ai_invoke_service

    claim = branch_merge.get_branch_merge_group_claim(group_id)
    if allow_merge_id is None:
        if claim is not None:
            raise GitServiceError(
                409,
                "branch_merge_target_group_busy",
                f"target group '{group_id}' has an active branch merge claim",
                {"group_id": group_id, "claim": claim},
            )
    else:
        if claim is None:
            raise GitServiceError(
                409,
                "branch_merge_target_claim_missing",
                f"target group '{group_id}' did not retain this branch merge claim",
                {"group_id": group_id, "merge_id": allow_merge_id},
            )
        try:
            claimed_merge_id = int(claim.get("merge_id"))
        except (TypeError, ValueError):
            claimed_merge_id = -1
        if claimed_merge_id != int(allow_merge_id):
            raise GitServiceError(
                409,
                "branch_merge_target_group_busy",
                f"target group '{group_id}' is claimed by another branch merge",
                {"group_id": group_id, "claim": claim, "merge_id": allow_merge_id},
            )

    if _gs.db_git.get_open_session_by_group(group_id) is not None:
        raise GitServiceError(
            409,
            "branch_merge_target_group_busy",
            f"target group '{group_id}' has an open merge session",
            {"group_id": group_id},
        )
    if _dirty(wt_path, include_untracked=True):
        dirty_files = _dirty_files(wt_path, include_untracked=True)
        raise GitServiceError(
            409,
            "branch_merge_target_worktree_dirty",
            "target worktree has uncommitted changes",
            {"files": dirty_files, "group_id": group_id},
        )
    if (
        ai_invoke_service.has_active_run(group_id)
        or group_ai_leases.get_active(group_id) is not None
    ):
        raise GitServiceError(
            409,
            "branch_merge_target_group_ai_active",
            f"an AI run or lease is active for target group '{group_id}'",
            {"group_id": group_id},
        )


def resolve_target(
    project_id: str,
    base_root: Path,
    base_branch: str,
    endpoint: MergeEndpointIdentity,
    source: ResolvedSource,
) -> ResolvedTarget:
    """Resolve and validate merge target endpoint with preflight checks."""
    from flowgate.delivery.gate.merge.finalize import target as merge_target
    from flowgate.infra.git.refs import _dirty, _dirty_files

    kind = endpoint.kind or "branch"
    if source.kind == "worktree" and kind == "worktree":
        if source.group_id == endpoint.group_id:
            raise GitServiceError(
                409, "branch_merge_same_worktree", "source and target worktrees must differ"
            )
    if source.branch == endpoint.branch:
        if source.kind == "worktree" and kind == "worktree":
            raise GitServiceError(
                409, "branch_merge_same_worktree", "source and target worktrees must differ"
            )
        raise GitServiceError(409, "branch_merge_same_branch", "source and target must differ")

    if kind == "branch":
        _validate_merge_branch(project_id, base_root, endpoint.branch, "target")
        # a base target merges in the detached folder (see run_merge), never in the base checkout.
        root = merge_target.merge_tree_dir(project_id, endpoint.branch,
                                           detached=endpoint.branch == base_branch)
        return ResolvedTarget(
            kind="branch",
            branch=endpoint.branch,
            group_id=None,
            root=root,
            managed_workspace=True,
        )

    if kind == "worktree":
        group_id, wt_path, ledger_branch = _resolve_worktree_endpoint(
            project_id, base_root, endpoint, "target"
        )
        _validate_worktree_target_mutable(group_id, wt_path)

        return ResolvedTarget(
            kind="worktree",
            branch=endpoint.branch,
            group_id=group_id,
            root=wt_path.resolve(),
            managed_workspace=False,
        )

    raise GitServiceError(422, "branch_merge_invalid_kind", f"unsupported target kind '{kind}'")


def merge_branches(
    project_id: str, source_branch: str, target_branch: str, push: bool = True,
    *,
    source_kind: str = "branch",
    source_group_id: Optional[str] = None,
    target_kind: str = "branch",
    target_group_id: Optional[str] = None,
    requested_by: Optional[str] = None,
    provider_id: Optional[str] = None,
) -> dict:
    """Merge one ordinary local branch into another, optionally publishing it.

    every merge that passes the preconditions first
    writes a persistent ``branch_merge`` attempt (``git_merge_session``, owner
    ``branch_merge``, no group) and runs in a managed target workspace — a detached one for
    the project base, which Git refuses to check out twice.

    * clean  → the existing merge/push result, the attempt closes ``completed`` and its
               workspace is cleaned up.
    * conflict → NOT an error any more: the workspace keeps MERGE_HEAD/index/markers, the
               conflict files are attached to the attempt, and the answer is the live
               attempt (``status: conflict`` + ``merge_id``) that the existing resolver and
               merge review take over. Nothing is committed, moved or pushed until a person
               approves the reviewed candidate.

    Failures that mean the merge could not even start (invalid branch, dirty base
    checkout, remote divergence, workspace ownership, git failure) keep their errors; an
    attempt row already written for them is closed ``failed``.

    (kept): ``push=False`` never contacts origin. For the project base target the
    merge commit is applied to the shared base checkout by fast-forward, so the local ref
    and the checked-out tree land together. the earlier implementation (kept): that base-checkout write is
    blocked while an unresolved merge session holds the base checkout, and git's untracked
    collision refusal is the named, non-destructive 409 — never an abort failure.
    """
    from flowgate.delivery.gate.merge import review as _gs

    _, base_root, base_branch = _branch_context(project_id)
    source_ep = MergeEndpointIdentity(
        kind=source_kind or "branch", branch=source_branch, group_id=source_group_id
    )
    target_ep = MergeEndpointIdentity(
        kind=target_kind or "branch", branch=target_branch, group_id=target_group_id
    )
    source_resolved = resolve_source(project_id, base_root, base_branch, source_ep)
    target_resolved = resolve_target(project_id, base_root, base_branch, target_ep, source_resolved)

    is_base_target = (target_resolved.kind == "branch" and target_branch == base_branch)
    if is_base_target and not push:
        _gs.guard_base_free(project_id)   # — 1st gate (before lock)

    # unit 8a: no project mutex any more — a branch_merge_publish job runs the merge
    # below (run_merge) under its own G/W/B + R, once right here and otherwise later.
    from flowgate.delivery.gate.publish import branch_merge as branch_merge_publish
    return branch_merge_publish.request(
        project_id, source_ep, target_ep, push=push, source_head=source_resolved.head_sha,
        target_root=target_resolved.root, base_branch=base_branch,
        requested_by=requested_by, provider_id=provider_id,
    )


def merge_no_ff(merge_root: Path, source_head: str, message: str,
                source_branch: str, target_branch: str, *, merge_id: Optional[int] = None) -> list[str]:
    """``git merge --no-ff`` of ``source_head`` into the checkout at ``merge_root``: the conflicted paths (the merge
    left in flight, MERGE_HEAD / index / markers kept), or [] when it committed. A merge git never started (an
    untracked collision, any other refusal) is aborted and raised. Shared by ``run_merge`` and the Graph attempt
    integration; the caller holds the target's lock."""
    from flowgate.delivery.gate.merge import review as _gs
    merged = _gs._run_session_git(
        merge_id, None, "merge", "branch_merge",
        [*_gs._GIT_IDENT, "-c", "merge.conflictStyle=zdiff3", "merge", "--no-ff",
         "-m", message, source_head],
        cwd=merge_root,
    )
    if merged.returncode == 0:
        return []
    files_proc = _gs._run_git(["diff", "--name-only", "--diff-filter=U"], cwd=merge_root)
    files = [line for line in (files_proc.stdout or "").splitlines() if line]
    if not files:
        # No conflict markers means git never started the merge at all — an
        # untracked collision refuses BEFORE MERGE_HEAD exists. Nothing to keep.
        blockers = _gs._untracked_merge_blockers(merged.stderr)
        _gs._abort_merge(merge_root, merge_id=merge_id, reason="branch_merge_failed_abort")
        if blockers is not None:
            raise GitServiceError(
                409, "branch_merge_untracked_conflict",
                "branch merge is blocked by untracked files that collide "
                "with the source branch",
                {"source_branch": source_branch, "target_branch": target_branch,
                 "files": blockers},
            )
        raise GitServiceError(
            500, "branch_merge_failed", "Git could not merge the branches",
            diagnostic=_one_line(merged.stderr),
        )
    return files


def _sync_pushed_base(project_id: str, base_branch: str, merge_root: Path, commit: str, merge_id: int) -> None:
    """Fast-forward the local base to ``commit``, which origin already has.

    A base checkout that another merge holds, that is on another branch or that Git will not
    fast-forward stays as it is: the merge is done, so this is logged and never raised."""
    from flowgate.delivery.gate.merge import review as _gs
    from flowgate.delivery.gate.merge.branches import merge as branch_merge
    from flowgate.delivery.gate.merge.finalize import target as merge_target
    try:
        _gs.guard_base_free(project_id)
        merge_target.raise_if_base_checkout_off_branch(project_id, base_branch)
    except GitServiceError as exc:
        _log.warning("branch merge %s: base checkout not moved to %s: %s", merge_id, commit, exc.code)
        return
    branch_merge._apply_local_target(project_id, {"target_is_base": True}, merge_root, commit,
                                     required=False, merge_id=merge_id)


def run_merge(
    project_id: str, source_ep: MergeEndpointIdentity, target_ep: MergeEndpointIdentity,
    push: bool, *, holder: str, requested_by: Optional[str] = None,
    provider_id: Optional[str] = None, on_phase=None,
) -> dict:
    """The merge itself (the old merge_branches body after its lock), for the
    branch_merge_publish job (0669 unit 8a). The caller holds the target's G/W/B and R;
    ``holder`` (``job:{id}``) is the attempt's lock holder, and ``on_phase(phase,
    **evidence)`` records the job phase before the next Git step."""
    from flowgate.delivery.gate.merge import review as _gs
    from flowgate.delivery.gate.merge.branches import merge as branch_merge
    from flowgate.delivery.gate.merge.finalize import target as merge_target

    def phase(name: str, **evidence) -> None:
        if on_phase is not None:
            on_phase(name, **evidence)

    cfg, base_root, base_branch = _branch_context(project_id)
    source_branch, target_branch = source_ep.branch, target_ep.branch
    source_resolved = resolve_source(project_id, base_root, base_branch, source_ep)
    target_resolved = resolve_target(project_id, base_root, base_branch, target_ep, source_resolved)
    is_base_target = (target_resolved.kind == "branch" and target_branch == base_branch)
    apply_to_base_checkout = is_base_target and not push
    owner = f"branch-merge:{uuid.uuid4()}"
    attempt_open = False
    prepared = False
    keep_workspace = False
    try:
        if target_resolved.kind == "worktree":
            ctx = merge_target.MergeTargetContext(
                project_id=project_id, base_branch=base_branch, target_branch=target_branch,
                is_project_base=False, root=target_resolved.root,
                workspace_dir=None, workspace_key=None,
                owner=owner, lock_holder=holder,
                target_kind="worktree", target_group_id=target_resolved.group_id,
                managed_workspace=False,
            )
        else:
            if apply_to_base_checkout:
                _gs.guard_base_free(project_id)   # — 2nd gate (race close, after lock)
                if _gs._dirty(base_root, include_untracked=False):
                    raise GitServiceError(
                        409, "branch_merge_target_dirty",
                        "target branch checkout has uncommitted changes",
                    )
            # One live attempt per target workspace: another open branch merge or finalize
            # attempt on the same target is refused before anything is written.
            merge_target.raise_if_workspace_unavailable(project_id, target_branch)
            ctx = merge_target.MergeTargetContext(
                project_id=project_id, base_branch=base_branch, target_branch=target_branch,
                is_project_base=False,
                root=merge_target.merge_tree_dir(project_id, target_branch, detached=is_base_target),
                workspace_dir=merge_target.marker_dir(project_id, target_branch),
                workspace_key=merge_target.workspace_key(target_branch),
                owner=owner, lock_holder=holder,
                target_kind="branch", target_group_id=None,
                managed_workspace=True,
            )
        local_target_head = _gs._rev_parse(base_root, f"refs/heads/{target_branch}")
        ctx = branch_merge.open_attempt(
            ctx, source_branch=source_branch, push=push, base_branch=base_branch,
            target_is_base=is_base_target, requested_by=requested_by, provider_id=provider_id,
            source_kind=source_resolved.kind, source_group_id=source_resolved.group_id,
        )
        attempt_open = True
        if target_resolved.kind == "worktree":
            # The open attempt above is the durable ownership claim.  Re-resolve the
            # identity and re-check every mutable guard *after* that claim is visible.
            # If an AI lease/source mutation won the former preflight->claim gap, this
            # fails before fetch/ff/merge can mutate the target.
            final_group_id, final_root, final_branch = _resolve_worktree_endpoint(
                project_id, base_root, target_ep, "target"
            )
            if (
                final_group_id != target_resolved.group_id
                or final_branch != target_resolved.branch
                or final_root.resolve() != target_resolved.root.resolve()
            ):
                raise GitServiceError(
                    409,
                    "branch_merge_worktree_identity_mismatch",
                    "target worktree identity changed after the branch merge claim was acquired",
                    {"group_id": target_resolved.group_id, "merge_id": ctx.merge_id},
                )
            _validate_worktree_target_mutable(
                final_group_id, final_root, allow_merge_id=ctx.merge_id
            )
        # Git refuses a second checkout of the project base. A detached managed worktree
        # preserves the shared checkout while HEAD is pushed / applied explicitly.
        if ctx.managed_workspace:
            merge_target.prepare_workspace(ctx, detached=is_base_target)
            prepared = True
        phase("workspace_registered", merge_id=ctx.merge_id)
        merge_root = ctx.root
        username = cfg.get("username")
        secret = _gs._load_secret_for(cfg) or ""
        # a cross-branch merge fetches and
        # later pushes through this same repository's `origin` — sync it first so
        # a repo_url change is not silently ignored by this entry point either.
        _gs.ensure_origin_matches_config(base_root, (cfg.get("repo_url") or "").strip())
        fetch = _gs._run_session_git(
            ctx.merge_id, None, "fetch", "branch_remote_sync",
            ["fetch", "origin"], cwd=base_root, timeout=_gs.GIT_NET_TIMEOUT_SEC,
            username=username, secret=secret,
        )
        if fetch.returncode != 0:
            raise GitServiceError(500, "git_error", "Git fetch failed", diagnostic=_one_line(fetch.stderr))
        if _gs._ref_exists(merge_root, f"refs/remotes/origin/{target_branch}"):
            update = _gs._run_session_git(ctx.merge_id, None, "merge", "branch_remote_sync",
                                         ["merge", "--ff-only", f"origin/{target_branch}"], cwd=merge_root)
            if update.returncode != 0:
                # An untracked collision makes git refuse before touching HEAD at
                # all — that is not divergence (the branch really could fast-
                # forward) and there is nothing to abort or clean up.
                blockers = _gs._untracked_merge_blockers(update.stderr)
                if blockers is not None:
                    raise GitServiceError(
                        409, "branch_merge_untracked_conflict",
                        "branch merge is blocked by untracked files that collide "
                        "with the target branch's remote counterpart",
                        {"source_branch": source_branch, "target_branch": target_branch,
                         "files": blockers},
                    )
                raise GitServiceError(
                    409, "branch_merge_target_diverged",
                    "target branch cannot fast-forward to its remote counterpart",
                    diagnostic=_one_line(update.stderr),
                )
        source_before = source_resolved.head_sha
        target_before = _gs._rev_parse(merge_root, "HEAD")
        expected_remote_head = _gs._rev_parse(merge_root, f"refs/remotes/origin/{target_branch}")
        # pinned BEFORE `git merge`, so recovery can tell "never merged" from
        # "the merge commit landed" after a crash in between.
        merge_target.record_merge_inputs(
            ctx, pre_head=target_before, source_head=source_before,
            expected_remote_head=expected_remote_head,
        )
        files = merge_no_ff(merge_root, source_before, f"Merge branch '{source_branch}' into {target_branch}",
                            source_branch, target_branch, merge_id=ctx.merge_id)
        if files:
            # the conflict is KEPT — no `merge --abort`, no workspace cleanup.
            branch_merge.mark_conflict(
                ctx, files, source_head=source_before, target_head=target_before,
                merge_head=_gs._rev_parse(merge_root, "MERGE_HEAD"),
                expected_remote_head=expected_remote_head,
                local_target_head=local_target_head,
            )
            keep_workspace = True
            return branch_merge.conflict_response(ctx, files)
        phase("merged", merge_commit=_gs._rev_parse(merge_root, "HEAD"))
        if push:
            push_proc = _gs._run_session_git(
                ctx.merge_id, None, "push", "branch_publish",
                ["push", "origin", f"HEAD:{target_branch}"], cwd=merge_root,
                timeout=_gs.GIT_NET_TIMEOUT_SEC, username=username, secret=secret,
            )
            if push_proc.returncode != 0:
                _gs._run_session_git(ctx.merge_id, None, "reset", "branch_push_failed",
                                     ["reset", "--hard", target_before], cwd=merge_root)
                raise GitServiceError(
                    500, "branch_merge_push_failed", "Git push was rejected",
                    diagnostic=_one_line(push_proc.stderr),
                )
            phase("pushed", remote_head=_gs._rev_parse(merge_root, "HEAD"))
        target_after = _gs._rev_parse(merge_root, "HEAD")
        if apply_to_base_checkout:
            # The local base ref and the shared checkout's tree advance together, exactly
            # as when this combination merged in the base checkout itself.
            applied = _gs._run_session_git(ctx.merge_id, None, "merge", "branch_apply_local_target",
                                           ["merge", "--ff-only", target_after], cwd=base_root)
            if applied.returncode != 0:
                blockers = _gs._untracked_merge_blockers(applied.stderr)
                if blockers is not None:
                    raise GitServiceError(
                        409, "branch_merge_untracked_conflict",
                        "branch merge is blocked by untracked files in the base checkout "
                        "that collide with the merge result",
                        {"source_branch": source_branch, "target_branch": target_branch,
                         "files": blockers},
                    )
                raise GitServiceError(
                    409, "branch_merge_target_diverged",
                    "the base checkout could not fast-forward to the merge result",
                    diagnostic=_one_line(applied.stderr),
                )
        elif is_base_target:
            _sync_pushed_base(project_id, base_branch, merge_root, target_after, ctx.merge_id)
        branch_merge.complete_clean(ctx, merge_commit=target_after, pushed=push)
        prepared = False
        if ctx.managed_workspace and ctx.workspace_dir and merge_target.read_owner_marker(ctx.workspace_dir) is not None:
            raise GitServiceError(
                500, "branch_merge_cleanup_failed",
                "branch merge succeeded but its managed workspace could not be cleaned",
                {"target_branch": target_branch, "target_head": target_after,
                 "merge_id": ctx.merge_id},
            )
        return {
            "ok": True, "status": "merged", "merge_id": ctx.merge_id,
            "source_branch": source_branch, "target_branch": target_branch,
            "source_head": source_before, "target_before": target_before,
            "target_head": target_after, "pushed": push,
            "workspace_cleaned": bool(ctx.managed_workspace),
        }
    except GitServiceError as exc:
        if attempt_open and not keep_workspace:
            branch_merge.fail_in_progress(ctx, {"code": exc.code, "message": exc.message})
            prepared = False
        raise
    except Exception as exc:
        if attempt_open and not keep_workspace:
            branch_merge.fail_in_progress(ctx, {"code": "unexpected_error",
                                                "message": exc.__class__.__name__})
            prepared = False
        raise
    finally:
        if prepared and not keep_workspace:
            merge_target.release_workspace(ctx)
