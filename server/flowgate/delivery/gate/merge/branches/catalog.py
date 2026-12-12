"""Project branch catalog and local-only branch lifecycle operations."""
from __future__ import annotations

import logging
import os
import uuid
from contextlib import contextmanager
from pathlib import Path
from dataclasses import dataclass
from typing import Literal, Optional

from flowgate.infra.git.credentials import GitServiceError

_log = logging.getLogger(__name__)


def _one_line(value: str) -> str:
    return " ".join((value or "").splitlines()).strip()


@contextmanager
def _meta_lock(project_id: str):
    """0669 unit 8a: a local branch create/delete is a ref change in the shared gitdir —
    M (leaf, short), not the project mutex (D §7 "branch create/delete": local only, no
    queue). A refusal is the old git_busy 409 with the lock manager's reason and blocker."""
    from flowgate.infra.git.locks import manager as locks
    ctx = locks.current_context() or locks.new_context("req")
    o = locks.acquire("M", project_id, ctx=ctx, holder_kind="branch_meta")
    if not o.ok:
        raise GitServiceError(409, "git_busy", "another Git operation is in progress",
                              details=locks.outcome_details(o))
    try:
        yield
    finally:
        if ctx.find_held(o.lock_key) is not None:
            locks.release(ctx, o.lock_key)


def _branch_context(project_id: str) -> tuple[dict, Path, str]:
    from flowgate.delivery.gate.merge import review as _gs
    cfg = _gs._require_enabled_config(project_id)
    base_root = _gs._base_root_of(project_id)
    base_branch = _gs.base_branch_for(project_id)
    if base_root is None or not base_branch:
        raise GitServiceError(
            409, "invalid_state", f"git checkout is not available for project '{project_id}'"
        )
    return cfg, base_root, base_branch


def internal_slot_owner(project_id: str, branch_name: str) -> Optional[dict]:
    """Return the registered group-worktree ledger row owning ``branch_name``."""
    from flowgate.delivery.gate.merge import review as _gs
    for row in _gs.db_git.list_states_of_project(project_id):
        if row.get("branch") == branch_name:
            return row
    return None


def _attempt_branch_names(project_id: str) -> set[str]:
    """D-1b: ownership evidence, never a name-prefix heuristic.

    The ledger also covers missing/broken markers and detached attempt branches;
    valid owner markers cover a Git preparation not yet journaled. No cleanup here.
    """
    from flowgate.flow.graph.store import run_store
    from flowgate.delivery.gate.merge import review as _gs
    from flowgate.infra.storage.paths import project_dir_name
    from flowgate.delivery.gate.merge.finalize import target as merge_target
    names = set()
    store = run_store.get_store()
    if store.table_exists("graph_node_attempts"):
        for row in run_store._all(
                "SELECT a.attempt_id FROM graph_node_attempts a JOIN graph_runs r ON r.run_id = a.run_id "
                "JOIN groups g ON g.group_id = r.group_id WHERE g.project_id = ?", [project_id]):
            names.add(merge_target.GRAPH_ATTEMPT_BRANCH_PREFIX + merge_target.workspace_key(row["attempt_id"]))
    directory = _gs.get_storage_root() / "graph_attempts" / project_dir_name(project_id)
    if directory.is_dir():
        for child in directory.iterdir():
            if not child.is_dir():
                continue
            marker = merge_target.read_owner_marker(child) or {}
            attempt_id = marker.get("attempt_id")
            if (marker.get("owner") != "graph_node_attempt" or marker.get("project_id") != project_id
                    or not isinstance(attempt_id, str) or not attempt_id):
                continue
            key = merge_target.workspace_key(attempt_id)
            expected = merge_target.GRAPH_ATTEMPT_BRANCH_PREFIX + key
            if child.name == key and marker.get("branch") == expected:
                names.add(expected)
    return names


_WORKTREE_REGISTRY_UNSET = object()


def _resource_branch_kind(project_id: str, base_root: Path, name: str, *,
                          worktrees=_WORKTREE_REGISTRY_UNSET, attempt_names=None,
                          base_branch=None) -> Optional[str]:
    from flowgate.delivery.gate.merge.finalize.target import GRAPH_ATTEMPT_BRANCH_PREFIX
    if name.startswith(GRAPH_ATTEMPT_BRANCH_PREFIX):
        owned = _attempt_branch_names(project_id) if attempt_names is None else attempt_names
        if name in owned:
            return "internal_attempt"
    entries = (_registered_worktrees_for_delete(base_root)
               if worktrees is _WORKTREE_REGISTRY_UNSET else worktrees)
    if entries is None:
        # Unknown registration is not evidence that this is an ordinary branch.
        # Base identity and ledger/marker ownership remain independently known.
        base_branch = base_branch or _branch_context(project_id)[2]
        return None if name == base_branch else "worktree_state_unknown"
    for row in entries:
        if row.get("branch") != name or Path(row["path"]).resolve() == base_root.resolve():
            continue
        # A registered merge-target workspace holds an ordinary user branch, not
        # an external agent branch: the idle dedicated tree (free), an open attempt
        # (busy) or a closed attempt's leftover (stale). Keep its merge/session guards.
        if _dedicated_tree_verdict(project_id, name, row["path"]) in ("free", "busy", "stale"):
            continue
        return "external_worktree"
    return None


def _dedicated_tree_verdict(project_id: str, name: str, path) -> Optional[str]:
    """``inspect_workspace`` verdict when ``path`` is ``name``'s dedicated merge-target
    folder (``merge_tree_dir``, the branch's source folder), else ``None`` (some other
    worktree, or a name that has no dedicated folder)."""
    from flowgate.delivery.gate.merge.finalize import target as merge_target
    try:
        managed = merge_target.merge_tree_dir(project_id, name)
    except GitServiceError:
        return None
    if Path(path).resolve() != managed.resolve():
        return None
    verdict, _ = merge_target.inspect_workspace(project_id, name)
    return verdict


def validate_new_branch_name(
    project_id: str, base_root: Path, base_branch: str, name: str
) -> None:
    """Validate a requested branch name without rewriting it."""
    from flowgate.delivery.gate.merge import review as _gs
    from flowgate.infra.git.branch_namespace import is_fg_branch
    if is_fg_branch(name):
        raise GitServiceError(
            409, "branch_name_reserved_namespace", "branch names under fg/ are reserved for FlowGate")
    if name == base_branch or name == "HEAD":
        raise GitServiceError(409, "branch_reserved_name", "branch name is reserved")
    if _gs._ref_exists(base_root, f"refs/heads/{name}"):
        raise GitServiceError(409, "branch_name_exists", "local branch already exists")
    proc = _gs._run_git(["check-ref-format", "--branch", name], cwd=base_root)
    if proc.returncode != 0:
        diagnostic = _one_line(proc.stderr)
        raise GitServiceError(
            422,
            "branch_ref_format_invalid",
            "branch name is not a valid Git branch name",
            {"git_stderr": diagnostic},
            diagnostic=diagnostic,
        )


def _validate_create_source(project_id: str, base_root: Path, source_branch: str) -> None:
    from flowgate.delivery.gate.merge import review as _gs
    if not _gs._ref_exists(base_root, f"refs/heads/{source_branch}"):
        if _gs._ref_exists(base_root, f"refs/remotes/origin/{source_branch}"):
            raise GitServiceError(
                409, "branch_source_remote_only", "remote-only branch is read-only"
            )
        raise GitServiceError(404, "branch_source_not_found", "source branch was not found")
    owner = internal_slot_owner(project_id, source_branch)
    if owner is not None:
        raise GitServiceError(
            409,
            "branch_source_internal_slot",
            "registered group worktree branch cannot be a branch source",
            {"connected_group_id": owner.get("group_id")},
        )

    kind = _resource_branch_kind(project_id, base_root, source_branch)
    if kind:
        raise GitServiceError(409, "branch_source_" + kind, "resource branch cannot be a branch source")


def _validate_merge_branch(
    project_id: str, base_root: Path, branch: str, role: str,
) -> None:
    """Validate a local ordinary branch at the branch-merge execution boundary."""
    from flowgate.delivery.gate.merge import review as _gs
    if not _gs._ref_exists(base_root, f"refs/heads/{branch}"):
        remote_only = _gs._ref_exists(base_root, f"refs/remotes/origin/{branch}")
        code = f"branch_merge_{role}_remote_only" if remote_only else f"branch_merge_{role}_not_found"
        raise GitServiceError(
            409 if remote_only else 404, code,
            f"{role} branch is not an allowed local branch",
        )
    owner = internal_slot_owner(project_id, branch)
    if owner is not None:
        raise GitServiceError(
            409, f"branch_merge_{role}_internal_slot",
            f"registered group worktree branch cannot be the merge {role}",
            {"connected_group_id": owner.get("group_id")},
        )

    kind = _resource_branch_kind(project_id, base_root, branch)
    if kind:
        raise GitServiceError(409, f"branch_merge_{role}_{kind}", "resource branch cannot be merged")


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
    proc_list = _gs._run_git(["worktree", "list", "--porcelain"], cwd=base_root)
    if proc_list.returncode != 0:
        raise GitServiceError(
            409, "branch_merge_worktree_identity_mismatch", "failed to list repository worktrees"
        )
    reg_wts = {
        os.path.normcase(str(Path(line[len("worktree "):].strip()).resolve()))
        for line in proc_list.stdout.splitlines()
        if line.startswith("worktree ")
    }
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


def import_remote_branch(project_id: str, name: str) -> dict:
    """Fetch one origin ref, then create a tracking branch without checking it out."""
    from flowgate.delivery.gate.merge import review as _gs
    from flowgate.infra.git.base import slot as base_slot
    cfg, base_root, base_branch = _branch_context(project_id)
    if not name or name != name.strip() or name.startswith("-") or name == "HEAD":
        raise GitServiceError(422, "branch_ref_format_invalid", "Invalid branch name")
    validate_new_branch_name(project_id, base_root, base_branch, name)
    if _gs.db_git.get_state_by_branch(project_id, name) is not None:
        raise GitServiceError(409, "branch_source_internal_slot", "Internal branch cannot be imported")
    remote_ref = f"refs/remotes/origin/{name}"
    with base_slot._domain_locks(project_id, "R"):
        _gs.ensure_origin_matches_config(base_root, (cfg.get("repo_url") or "").strip())
        fetched = _gs._run_git(["fetch", "--no-tags", "origin", f"refs/heads/{name}:{remote_ref}"],
                              cwd=base_root, timeout=_gs.GIT_NET_TIMEOUT_SEC,
                              username=cfg.get("username"), secret=_gs._load_secret_for(cfg) or "")
        if fetched.returncode != 0:
            raise GitServiceError(409, "branch_import_failed", "Could not fetch the remote branch")
        with _meta_lock(project_id):
            validate_new_branch_name(project_id, base_root, base_branch, name)
            if _gs.db_git.get_state_by_branch(project_id, name) is not None:
                raise GitServiceError(409, "branch_source_internal_slot", "Internal branch cannot be imported")
            made = _gs._run_git(["branch", "--track", name, remote_ref], cwd=base_root)
            if made.returncode != 0:
                raise GitServiceError(409, "branch_import_failed", "Could not create the local tracking branch")
    return {"ok": True, "branch": name, "published": False}


def create_branch(project_id: str, name: str, source_branch: str) -> dict:
    """Create one local branch. This operation intentionally never publishes it."""
    from flowgate.delivery.gate.merge import review as _gs
    _, base_root, base_branch = _branch_context(project_id)
    validate_new_branch_name(project_id, base_root, base_branch, name)
    _validate_create_source(project_id, base_root, source_branch)

    with _meta_lock(project_id):
        # Fail closed after lock acquisition: both the destination ref and the
        # source's registered-slot ownership can have changed while we waited.
        validate_new_branch_name(project_id, base_root, base_branch, name)
        _validate_create_source(project_id, base_root, source_branch)
        proc = _gs._run_git(["branch", name, source_branch], cwd=base_root)
        if proc.returncode != 0:
            diagnostic = _one_line(proc.stderr)
            raise GitServiceError(
                500, "branch_create_failed", "Git could not create the branch",
                diagnostic=diagnostic,
            )
        workspace_created = _add_dedicated_workspace(project_id, base_root, name)
        return {
            "ok": True,
            "branch": name,
            "source_branch": source_branch,
            "published": False,
            "workspace_created": workspace_created,
        }


def _add_dedicated_workspace(project_id: str, base_root: Path, name: str) -> bool:
    """Add ``name``'s dedicated merge-target worktree (``merge_tree_dir``, the branch's
    source folder; no ``owner.json``) right after the branch was created. Never raises:
    on any failure the branch stays created, a warning is logged and the first merge
    into the branch makes the folder instead. An empty folder at either path (for example
    the ``topic`` folder a deleted ``topic/one`` left behind) holds nothing and is removed
    first; any other existing folder or marker folder is left as it is."""
    from flowgate.delivery.gate.merge import review as _gs
    from flowgate.delivery.gate.merge.finalize import target as merge_target
    from flowgate.delivery.gate.merge.finalize.target_workspace import _absent_or_emptied, _remove_workspace
    created = False
    try:
        wdir = merge_target.marker_dir(project_id, name)
        tree = merge_target.merge_tree_dir(project_id, name)
        for existing in (tree, wdir):
            if not _absent_or_emptied(existing):
                _log.warning("dedicated worktree of branch %s not created: %s already exists", name, existing)
                return False
        _gs._run_git(["worktree", "prune"], cwd=base_root)
        proc = _gs._run_git(["worktree", "add", str(tree), name], cwd=base_root)
        created = proc.returncode == 0 and tree.is_dir()
        if not created:
            _log.warning("dedicated worktree of branch %s not created: %s", name, _one_line(proc.stderr))
            if tree.exists() or tree.is_symlink() or wdir.exists():
                _remove_workspace(wdir, base_root, tree=tree, branch=name)
    except Exception:  # noqa: BLE001 -- the branch itself is already created
        _log.warning("dedicated worktree of branch %s not created", name, exc_info=True)
    _invalidate_check_targets(project_id)
    return created


def _invalidate_check_targets(project_id: str) -> None:
    try:
        from flowgate.delivery.gate.merge.finalize.target_view import invalidate_check_targets
        invalidate_check_targets(project_id)
    except Exception:  # noqa: BLE001 -- a cache mark never fails the branch operation
        _log.warning("check target cache invalidation failed for %s", project_id, exc_info=True)


def _registered_worktrees_for_delete(base_root: Path) -> Optional[list[dict]]:
    """Return Git worktree registrations relevant to branch deletion.

    This intentionally differs from git_service._registered_worktrees(), whose cleanup
    semantics exclude prunable entries. Git still pins a branch until the stale
    registration is pruned, so delete protection must keep prunable records.
    """
    from flowgate.delivery.gate.merge import review as _gs

    proc = _gs._run_git(["worktree", "list", "--porcelain"], cwd=base_root)
    if proc.returncode != 0:
        return None

    records: list[dict] = []
    current: dict = {}
    for line in [*(proc.stdout or "").splitlines(), ""]:
        if not line:
            if current.get("path"):
                records.append({
                    "path": current.get("path"),
                    "branch": current.get("branch"),
                    "prunable": bool(current.get("prunable")),
                })
            current = {}
            continue
        if line.startswith("worktree "):
            current["path"] = line[len("worktree "):].strip()
        elif line.startswith("branch refs/heads/"):
            current["branch"] = line[len("branch refs/heads/"):].strip()
        elif line == "prunable" or line.startswith("prunable "):
            current["prunable"] = True
    return records


def _worktree_delete_guard(
    base_root: Path,
    name: str,
    worktrees=_WORKTREE_REGISTRY_UNSET,
    project_id: Optional[str] = None,
) -> tuple[Optional[str], dict]:
    """With ``project_id``, the branch's own dedicated merge-target tree does not
    block when it is idle (free) or a closed attempt's leftover (stale): the delete
    removes it first. Any other worktree holding the branch blocks."""
    if worktrees is _WORKTREE_REGISTRY_UNSET:
        worktrees = _registered_worktrees_for_delete(base_root)
    if worktrees is None:
        return "branch_worktree_state_unknown", {}
    for row in worktrees:
        if row.get("branch") == name:
            if project_id is not None and _dedicated_tree_verdict(
                    project_id, name, row["path"]) in ("free", "stale"):
                continue
            return "branch_checked_out_in_worktree", {
                "worktree_prunable": bool(row.get("prunable")),
            }
    return None, {}


def _delete_guard(
    project_id: str,
    name: str,
    *,
    worktrees=_WORKTREE_REGISTRY_UNSET,
) -> tuple[Optional[str], dict]:
    from flowgate.delivery.gate.merge import review as _gs
    cfg, base_root, base_branch = _branch_context(project_id)
    if not _gs._ref_exists(base_root, f"refs/heads/{name}"):
        return "branch_not_found", {}
    if name == base_branch:
        return "branch_is_base", {}
    owner = internal_slot_owner(project_id, name)
    if owner is not None:
        return "branch_is_internal_slot", {"connected_group_id": owner.get("group_id")}
    from flowgate.delivery.gate.merge.finalize.target import GRAPH_ATTEMPT_BRANCH_PREFIX
    if name.startswith(GRAPH_ATTEMPT_BRANCH_PREFIX) and name in _attempt_branch_names(project_id):
        return "branch_is_internal_attempt", {}
    # the branch currently pinned as this project's merge-target
    # suggestion cannot be deleted out from under it — it must be retargeted
    # or cleared (mt.set_project_default_target) first, same as base/internal
    # slot above.
    if (cfg or {}).get("default_merge_target") == name:
        return "branch_is_default_merge_target", {}
    # a group's durable work base is re-read for the
    # whole group lifecycle (provisioning, retry, reprovision, reopen); deleting it
    # would strand that group, so it is protected until the group is terminal.
    from flowgate.infra.git.base.group_work import groups_pinning_work_base
    pinning = groups_pinning_work_base(project_id, name)
    if pinning:
        return "branch_is_group_work_base", {"connected_group_ids": pinning}

    # every open finalize attempt pins its target (base or not), and a
    # non-base attempt no longer shows up as the base checkout's blocking session —
    # scan all of them, plus the one session that holds the base checkout.
    from flowgate.delivery.gate.merge.finalize.target import open_merge_attempts
    sessions = list(open_merge_attempts(project_id))
    base_holder = _gs.open_merge_session_of_project(project_id)
    if base_holder is not None and all(
        s.get("merge_id") != base_holder.get("merge_id") for s in sessions
    ):
        sessions.append(base_holder)
    for session in sessions:
        group_id = session.get("group_id")
        state = _gs.db_git.get_state(group_id) if group_id else None
        context = _gs.db_git.session_context(session)
        target = context.get("target_branch")
        # an open ordinary branch merge pins BOTH its branches —
        # the target it will land on and the source it merges from.
        source = (context.get("branch_merge") or {}).get("source_branch")
        if (state or {}).get("branch") == name or target == name or source == name:
            details = {
                "blocking_group_id": group_id,
                "merge_id": session.get("merge_id"),
            }
            if _gs.db_git.is_branch_merge_session(session):
                details["blocking_owner_type"] = _gs.db_git.OWNER_BRANCH_MERGE
                details["role"] = "target" if target == name else "source"
            return "branch_in_use", details

    worktree_reason, worktree_details = _worktree_delete_guard(
        base_root, name, worktrees, project_id=project_id
    )
    if worktree_reason:
        return worktree_reason, worktree_details
    return None, {}


def check_branch_delete(project_id: str, name: str) -> Optional[str]:
    """Return the first non-destructive deletion guard code, or ``None``."""
    reason, _ = _delete_guard(project_id, name)
    return reason


_DELETE_ERRORS = {
    "branch_not_found": (404, "local branch was not found"),
    "branch_is_base": (409, "base branch cannot be deleted"),
    "branch_is_internal_attempt": (409, "Graph attempt branch cannot be deleted"),
    "branch_is_internal_slot": (409, "registered group worktree branch cannot be deleted"),
    "branch_is_default_merge_target": (
        409, "branch set as the current integration target cannot be deleted",
    ),
    "branch_is_group_work_base": (
        409, "branch is the work base of an active group and cannot be deleted",
    ),
    "branch_in_use": (409, "branch is in use by an open merge"),
    "branch_checked_out_in_worktree": (
        409, "branch is checked out by a linked Git worktree",
    ),
    "branch_worktree_state_unknown": (
        409, "Git worktree state could not be verified; branch deletion is blocked",
    ),
}


def _raise_delete_guard(reason: str, details: dict) -> None:
    status, message = _DELETE_ERRORS[reason]
    raise GitServiceError(status, reason, message, details or None)


def _unmerged_commits(base_root: Path, base_branch: str, name: str) -> tuple[list[dict], bool]:
    from flowgate.delivery.gate.merge import review as _gs
    proc = _gs._run_git(
        ["log", "--format=%H%x1f%cI%x1f%s", f"{base_branch}..{name}"], cwd=base_root
    )
    if proc.returncode != 0:
        return [], False
    lines = [line for line in (proc.stdout or "").splitlines() if line]
    commits = []
    for line in lines[:20]:
        parts = line.split("\x1f", 2)
        if len(parts) == 3:
            commits.append({"sha": parts[0], "committed_at": parts[1], "subject": parts[2]})
    return commits, len(lines) > 20


def delete_branch(project_id: str, name: str) -> dict:
    """Delete one local, merged branch; the corresponding remote ref is untouched."""
    from flowgate.delivery.gate.merge import review as _gs
    _, base_root, base_branch = _branch_context(project_id)
    reason, details = _delete_guard(project_id, name)
    if reason:
        _raise_delete_guard(reason, details)

    with _meta_lock(project_id):
        reason, details = _delete_guard(project_id, name)
        if reason:
            _raise_delete_guard(reason, details)
        had_remote = _gs._ref_exists(base_root, f"refs/remotes/origin/{name}")
        _remove_dedicated_workspace(project_id, base_root, base_branch, name)
        proc = _gs._run_git(["branch", "-d", name], cwd=base_root)
        if proc.returncode != 0:
            diagnostic = _one_line(proc.stderr)
            # The project lock only serializes FlowGate operations. An external Git
            # process can attach the branch to a worktree after our locked preflight,
            # so re-probe Git's registry before flattening the refusal to a generic 500.
            worktree_reason, worktree_details = _worktree_delete_guard(base_root, name)
            if worktree_reason:
                _raise_delete_guard(worktree_reason, worktree_details)
            if "not fully merged" in (proc.stderr or "").lower():
                commits, truncated = _unmerged_commits(base_root, base_branch, name)
                raise GitServiceError(
                    409,
                    "branch_unmerged_commits",
                    "branch has commits that are not merged into the base branch",
                    {"commits": commits, "truncated": truncated},
                    diagnostic=diagnostic,
                )
            raise GitServiceError(
                500, "branch_delete_failed", "Git could not delete the branch",
                diagnostic=diagnostic,
            )
        return {
            "ok": True,
            "branch": name,
            "deleted": True,
            "remote_counterpart_remains": had_remote,
        }


def _merged_for_delete(base_root: Path, name: str) -> Optional[bool]:
    """What ``git branch -d`` will decide: is ``name`` merged into its upstream (when
    it has one) or else into the base checkout's HEAD. ``None`` = not provable."""
    from flowgate.delivery.gate.merge import review as _gs
    upstream = _gs._run_git(
        ["rev-parse", "--verify", "--quiet", f"refs/heads/{name}@{{upstream}}"], cwd=base_root
    )
    reference = (upstream.stdout or "").strip() if upstream.returncode == 0 else ""
    proc = _gs._run_git(
        ["merge-base", "--is-ancestor", f"refs/heads/{name}", reference or "HEAD"], cwd=base_root
    )
    if proc.returncode == 0:
        return True
    if proc.returncode == 1:
        return False
    return None


def _remove_dedicated_workspace(project_id: str, base_root: Path, base_branch: str, name: str) -> None:
    """Before ``git branch -d`` (under the lock, after every delete guard passed):
    remove the branch's dedicated merge-target folder when it is idle (free) or a
    closed attempt's leftover (stale). busy/mismatch is never touched (the guards
    already refused a busy one or a registered mismatched tree). An unmerged branch
    is refused here, before its folder is removed; the folder is never re-created
    after a later ``git branch -d`` refusal (the next merge makes it).

    The branch and its folder go away together: when the folder cannot be fully
    removed, or a folder that must not be touched (mismatch with no registered tree;
    busy is refused earlier as ``branch_in_use``) is still there, this raises
    ``branch_workspace_cleanup_failed`` and ``git branch -d`` is never run.

    The folder is the branch's source folder (``src_root``): only a provable dedicated
    worktree of the branch (or an empty folder) is removed. Anything else found there —
    an unregistered folder, a link, a worktree of another branch — is left with its
    content and the delete is refused with ``branch_workspace_path_conflict``."""
    from flowgate.delivery.gate.merge.finalize import target as merge_target
    from flowgate.delivery.gate.merge.finalize.target_workspace import (
        _absent_or_emptied, _dedicated_tree, _remove_workspace,
    )
    wdir = merge_target.marker_dir(project_id, name)
    tree = merge_target.merge_tree_dir(project_id, name)
    resolved_tree = tree.resolve()
    registered = any(
        row.get("branch") == name and Path(row["path"]).resolve() == resolved_tree
        for row in (_registered_worktrees_for_delete(base_root) or [])
    )

    def on_disk() -> bool:
        return tree.exists() or tree.is_symlink() or wdir.exists()

    if not on_disk() and not registered:
        return
    if not _absent_or_emptied(tree) and not _dedicated_tree(tree, name, base_root):
        raise GitServiceError(
            409,
            "branch_workspace_path_conflict",
            "the branch's folder is not its dedicated worktree; it was left as it is and the branch was not deleted",
            {"reason": "not_dedicated_worktree"},
        )
    verdict, _ = merge_target.inspect_workspace(project_id, name)
    if verdict not in ("free", "stale"):
        if on_disk():
            _raise_workspace_cleanup_failed(name, verdict)
        return
    if _merged_for_delete(base_root, name) is False:
        commits, truncated = _unmerged_commits(base_root, base_branch, name)
        raise GitServiceError(
            409,
            "branch_unmerged_commits",
            "branch has commits that are not merged into the base branch",
            {"commits": commits, "truncated": truncated},
        )
    removed = _remove_workspace(wdir, base_root, tree=tree, branch=name)
    _invalidate_check_targets(project_id)
    if not removed or on_disk():
        _log.warning("dedicated worktree of branch %s was not fully removed: %s, %s", name, tree, wdir)
        _raise_workspace_cleanup_failed(name, verdict)


def _raise_workspace_cleanup_failed(name: str, verdict: str) -> None:
    """Refuse the delete while ``name``'s dedicated folder is still on disk: deleting
    the branch alone would leave the folder behind, and a later branch of the same
    name would then skip its dedicated worktree (the folder already exists)."""
    raise GitServiceError(
        409,
        "branch_workspace_cleanup_failed",
        "the branch's dedicated merge-target folder could not be removed; the branch was not deleted",
        {"workspace_verdict": verdict},
    )


def _ahead_behind(base_root: Path, base_branch: str, name: str) -> tuple[Optional[int], Optional[int]]:
    from flowgate.delivery.gate.merge import review as _gs
    if name == base_branch:
        return 0, 0
    proc = _gs._run_git(
        ["rev-list", "--left-right", "--count", f"{base_branch}...{name}"],
        cwd=base_root,
    )
    if proc.returncode != 0:
        return None, None
    try:
        behind, ahead = (int(value) for value in proc.stdout.split())
        return ahead, behind
    except (TypeError, ValueError):
        return None, None


def resolve_local_branch_ref(project_id: str, branch: str) -> tuple[Path, str]:
    """(base_root, commit) for an ordinary local branch. Pure read: no
    lock, no worktree, no DB write. Rejects anything that is not a real
    ``refs/heads/<branch>`` -- a remote-only ref is a distinct 409, everything else
    (including a typo) is 404."""
    from flowgate.delivery.gate.merge import review as _gs
    _, base_root, _base_branch = _branch_context(project_id)
    if not _gs._ref_exists(base_root, f"refs/heads/{branch}"):
        if _gs._ref_exists(base_root, f"refs/remotes/origin/{branch}"):
            raise GitServiceError(409, "branch_read_remote_only", "remote-only branch is read-only")
        raise GitServiceError(404, "branch_not_found", "local branch was not found")
    if branch != _base_branch and internal_slot_owner(project_id, branch) is None:
        kind = _resource_branch_kind(project_id, base_root, branch)
        if kind:
            raise GitServiceError(409, "branch_read_" + kind, "resource branch is not an explorer branch")
    commit = _gs._rev_parse(base_root, f"refs/heads/{branch}")
    if not commit:
        raise GitServiceError(500, "git_error", "Git could not resolve the branch tip")
    return base_root, commit


def read_local_branch_tree(project_id: str, branch: str) -> dict:
    """Checkout-free recursive tree of an ordinary local branch's HEAD commit
. Same hidden-path rule as the group explorer's committed view
    (dotfiles / *.db). Unlike a group branch this has no live worktree behind it, so
    there is no untracked channel to merge in -- the tree is exactly what the branch
    has committed, and base checkout HEAD/index/worktree are never touched."""
    from flowgate.delivery.gate.merge import review as _gs
    base_root, commit = resolve_local_branch_ref(project_id, branch)
    proc = _gs._run_git(["ls-tree", "-r", "-z", commit], cwd=base_root, timeout=_gs.GIT_READ_TIMEOUT_SEC)
    if proc.returncode != 0:
        raise GitServiceError(500, "git_error", "Git tree lookup failed", diagnostic=_one_line(proc.stderr))
    visible_files: list[str] = []
    for record in (proc.stdout or "").split("\0"):
        if not record:
            continue
        meta, _, path = record.partition("\t")
        if not path:
            continue
        parts = meta.split()
        # entry: "<mode> <type> <sha>"; only blobs are files.
        if len(parts) < 2 or parts[1] != "blob":
            continue
        segments = path.split("/")
        if any(seg.startswith(".") for seg in segments) or segments[-1].lower().endswith(".db"):
            continue
        visible_files.append(path)
    nodes = _gs._build_tree_nodes(visible_files)
    return {"ok": True, "data": {
        "branch": branch, "commit": commit, "nodes": nodes, "read_only": True,
    }}


def read_local_branch_blob(
    project_id: str, branch: str, path: str, ref: Optional[str] = None
) -> dict:
    """Checkout-free single-file read from an ordinary local branch.
    No working-tree fallback: unlike a group branch a local branch has no live
    worktree, so an untracked (never-committed) file is never exposed here -- it is
    committed-tree read-only, exactly as the earlier implementation requires."""
    from flowgate.delivery.gate.merge import review as _gs
    _gs._validate_blob_path(path)
    base_root, head_commit = resolve_local_branch_ref(project_id, branch)
    commit = head_commit
    if ref:
        if not _gs._REF_PIN_RE.match(ref):
            raise GitServiceError(400, "invalid_ref", "ref must be a full 40-hex commit sha")
        tproc = _gs._run_git(["cat-file", "-t", ref], cwd=base_root, timeout=_gs.GIT_READ_TIMEOUT_SEC)
        if tproc.returncode != 0 or (tproc.stdout or "").strip() != "commit":
            raise GitServiceError(404, "not_found", f"commit '{ref}' not found")
        commit = ref
    entry = _gs._ls_tree_entry(base_root, commit, path)
    if entry is None or entry[0] != "blob":
        raise GitServiceError(404, "not_found", f"path '{path}' not found in commit {commit}")
    sha = entry[1]
    size = _gs._cat_file_size(base_root, sha)
    head = _gs._cat_file_blob_head(base_root, sha, _gs.BLOB_MAX_RETURN_BYTES)
    if b"\x00" in head[:_gs.BLOB_BINARY_SNIFF_BYTES]:
        return {"ok": True, "data": {
            "branch": branch, "commit": commit, "path": path,
            "size": size, "binary": True, "truncated": False,
            "encoding": None, "content": None,
        }}
    truncated = size > _gs.BLOB_MAX_RETURN_BYTES
    body = head[:_gs.BLOB_MAX_RETURN_BYTES] if truncated else head[:size]
    content = body.decode("utf-8", errors="replace")
    return {"ok": True, "data": {
        "branch": branch, "commit": commit, "path": path,
        "size": size, "binary": False, "truncated": truncated,
        "encoding": "utf-8", "content": content,
    }}


def list_branches(project_id: str) -> dict:
    """Return local branches plus read-only remote-only tracking refs."""
    from flowgate.delivery.gate.merge import review as _gs
    cfg, base_root, base_branch = _branch_context(project_id)
    local_proc = _gs._run_git(
        ["for-each-ref", "--format=%(refname:short)%09%(objectname)", "refs/heads"],
        cwd=base_root,
    )
    remote_proc = _gs._run_git(
        ["for-each-ref", "--format=%(refname:short)", "refs/remotes/origin"],
        cwd=base_root,
    )
    if local_proc.returncode != 0 or remote_proc.returncode != 0:
        diagnostic = _one_line(local_proc.stderr or remote_proc.stderr)
        raise GitServiceError(
            500, "branch_catalog_failed", "Git could not list branches", diagnostic=diagnostic
        )

    locals_by_name: dict[str, str] = {}
    for line in (local_proc.stdout or "").splitlines():
        name, separator, oid = line.partition("\t")
        if name and separator:
            locals_by_name[name] = oid
    remote_names = {
        ref[len("origin/"):]
        for ref in (remote_proc.stdout or "").splitlines()
        if ref.startswith("origin/") and ref != "origin/HEAD"
    }

    # One registry probe per catalog load. Reuse it for every local branch instead
    # of spawning `git worktree list` once per row.
    worktrees = _registered_worktrees_for_delete(base_root)

    from flowgate.delivery.gate.merge.finalize.target import GRAPH_ATTEMPT_BRANCH_PREFIX
    attempt_names = (_attempt_branch_names(project_id)
                     if any(name.startswith(GRAPH_ATTEMPT_BRANCH_PREFIX) for name in locals_by_name) else set())
    branches = []
    for name in sorted(locals_by_name):
        owner = internal_slot_owner(project_id, name)
        resource_kind = _resource_branch_kind(project_id, base_root, name, worktrees=worktrees,
                                              attempt_names=attempt_names, base_branch=base_branch)
        state_unknown = resource_kind == "worktree_state_unknown"
        kind = "base" if name == base_branch else ("internal_slot" if owner else
                "local" if state_unknown else resource_kind or "local")
        can_be_source = kind in ("base", "local") and not state_unknown
        reason, _ = _delete_guard(project_id, name, worktrees=worktrees)
        if kind in ("internal_attempt", "external_worktree") and reason is None:
            reason = kind
        if reason is None:
            ahead_hint = _gs._ahead_of_base(base_root, base_branch, name)
            if ahead_hint is not None and ahead_hint > 0:
                reason = "branch_unmerged_commits"
        ahead, behind = _ahead_behind(base_root, base_branch, name)
        row = {
            "name": name,
            "kind": kind,
            "oid": locals_by_name[name],
            "ahead_of_base": ahead,
            "behind_base": behind,
            "can_delete": reason is None,
            "delete_blocked_reason": reason,
            "can_be_create_source": can_be_source,
            "create_source_blocked_reason": (None if can_be_source else
                                             "worktree_state_unknown" if kind == "local" and state_unknown else kind),
            "has_remote_counterpart": name in remote_names,
        }
        if owner is not None:
            row["connected_group_id"] = owner.get("group_id")
        branches.append(row)

    for name in sorted(remote_names - set(locals_by_name)):
        branches.append({
            "name": name,
            "kind": "remote_only",
            "oid": None,
            "ahead_of_base": None,
            "behind_base": None,
            "can_delete": False,
            "delete_blocked_reason": "remote_only",
            "can_be_create_source": False,
            "create_source_blocked_reason": "remote_only",
            "has_remote_counterpart": True,
        })
    # the last non-base target a finalize actually merged into,
    # surfaced only while it still names a real local branch (never a dangling
    # suggestion for a branch that was since deleted).
    suggested_target = (cfg or {}).get("default_merge_target")
    allowed_targets = {row["name"] for row in branches if row["can_be_create_source"]}
    default_merge_target = suggested_target if suggested_target in allowed_targets else None
    return {
        "ok": True,
        "base_branch": base_branch,
        "default_merge_target": default_merge_target,
        "branches": branches,
        # open ordinary branch-merge attempts, so the Branch Manager can
        # re-enter a conflict after a reload without a second request.
        "open_branch_merges": _open_branch_merge_summaries(project_id),
    }


def _open_branch_merge_summaries(project_id: str) -> list[dict]:
    """Best-effort: a session-table problem must never break the branch catalog."""
    from flowgate.delivery.gate.merge.branches import merge as branch_merge
    try:
        attempts = branch_merge.list_attempts(project_id)["result"]["attempts"]
    except Exception:
        return []
    keys = ("merge_id", "source_branch", "target_branch", "source_kind", "source_group_id",
            "target_kind", "target_group_id", "state", "push", "file_count", "resolved_count")
    return [{key: attempt.get(key) for key in keys} for attempt in attempts]
