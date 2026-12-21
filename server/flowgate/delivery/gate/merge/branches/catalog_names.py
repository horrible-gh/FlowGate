"""Branch catalog helpers shared by the create, merge and delete paths: the branch meta lock,
the project's branch context, resource-branch kinds, name and source validation, and the
Git worktree registrations a delete or a resource check reads.

Split out of ``catalog.py``, which imports every name here back, so
``flowgate.delivery.gate.merge.branches.catalog`` still exports them. This module must not
import ``catalog`` (that would add an import cycle).
"""
from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
from typing import Optional

from flowgate.infra.git.credentials import GitServiceError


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
