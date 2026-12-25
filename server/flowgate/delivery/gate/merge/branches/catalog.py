"""Project branch catalog and local-only branch lifecycle operations."""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Optional

from flowgate.infra.git.credentials import GitServiceError

# Code that moved to the modules below is imported back, so every name keeps being
# importable from this module. They import nothing that imports this module.
from flowgate.delivery.gate.merge.branches.catalog_names import (  # noqa: F401 (re-exported)
    _one_line, _meta_lock, _branch_context, internal_slot_owner, _attempt_branch_names,
    _WORKTREE_REGISTRY_UNSET, _resource_branch_kind, _dedicated_tree_verdict, validate_new_branch_name,
    _validate_create_source, _validate_merge_branch, _registered_worktrees_for_delete,
)
from flowgate.delivery.gate.merge.branches.catalog_delete import (  # noqa: F401 (re-exported)
    _invalidate_check_targets, _worktree_delete_guard, _delete_guard, check_branch_delete, _DELETE_ERRORS,
    _raise_delete_guard, _unmerged_commits, delete_branch, _merged_for_delete, _remove_dedicated_workspace,
    _raise_workspace_cleanup_failed,
)
from flowgate.delivery.gate.merge.branches.catalog_merge import (  # noqa: F401 (re-exported)
    MergeEndpointIdentity, ResolvedSource, ResolvedTarget, check_git_operation_in_progress,
    _validate_worktree_git_metadata, _resolve_worktree_endpoint, resolve_source,
    _validate_worktree_target_mutable, resolve_target, merge_branches, merge_no_ff, run_merge,
)

_log = logging.getLogger(__name__)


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


def _remote_ahead_behind(base_root: Path, base_oid: Optional[str]) -> dict[str, tuple[int, int]]:
    """``{name: (ahead, behind)}`` of every ``origin`` branch against the base, read in one git call.

    Empty when git cannot tell (one older than 2.41 does not know the field)."""
    from flowgate.delivery.gate.merge import review as _gs
    if not base_oid:
        return {}
    proc = _gs._run_git(
        ["for-each-ref", f"--format=%(refname)%00%(ahead-behind:{base_oid})%00", "refs/remotes/origin"],
        cwd=base_root,
    )
    counts: dict[str, tuple[int, int]] = {}
    if proc.returncode != 0:
        return counts
    for line in (proc.stdout or "").split("\n"):
        ref, _, numbers = line.rstrip("\0").partition("\0")
        pair = numbers.split()
        if len(pair) == 2 and all(value.isdecimal() for value in pair):
            counts[ref.removeprefix("refs/remotes/origin/")] = (int(pair[0]), int(pair[1]))
    return counts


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
    # NUL after every field: ``_run_git`` masks "token <word>" across blanks and line ends, so a
    # branch name ending in "token", "basic" or "bearer" would swallow whatever follows it.
    proc = _gs._run_git(
        ["for-each-ref", "--format=%(objectname)%00%(refname)%00", "refs/heads", "refs/remotes/origin"],
        cwd=base_root,
    )
    if proc.returncode != 0:
        raise GitServiceError(
            500, "branch_catalog_failed", "Git could not list branches", diagnostic=_one_line(proc.stderr)
        )

    locals_by_name: dict[str, str] = {}
    remote_names: set[str] = set()
    for line in (proc.stdout or "").split("\n"):
        oid, _, ref = line.rstrip("\0").partition("\0")
        if ref.startswith("refs/heads/"):
            locals_by_name[ref[len("refs/heads/"):]] = oid
        elif ref.startswith("refs/remotes/origin/") and ref != "refs/remotes/origin/HEAD":
            remote_names.add(ref[len("refs/remotes/origin/"):])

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

    remote_only = sorted(remote_names - set(locals_by_name))
    remote_counts = _remote_ahead_behind(base_root, locals_by_name.get(base_branch)) if remote_only else {}
    for name in remote_only:
        ahead, behind = remote_counts.get(name, (None, None))
        branches.append({
            "name": name,
            "kind": "remote_only",
            "oid": None,
            "ahead_of_base": ahead,
            "behind_base": behind,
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
