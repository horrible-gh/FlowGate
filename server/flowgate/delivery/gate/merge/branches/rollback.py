"""F161-10: take a merge origin did not accept back out of the local target branch.

GET previews what is only local (first-parent merges, which Flow each one is); POST moves
``refs/heads/<target>`` back to origin's tip under the push's locks (G -> B/W -> R), keeps the
old tip in ``refs/flowgate/backup/<Flow>/<time>`` and marks the rolled-back manual merges as
not merged. The Flow branch and origin are never touched.
"""
from __future__ import annotations

import logging
import re
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from flowgate.delivery.gate.merge.branches import manual as manual_merge
from flowgate.delivery.gate.merge.finalize import target as merge_target
from flowgate.infra.git.credentials import GitServiceError
from flowgate.infra.git.locks import manager as locks
from flowgate.infra.db.connection import now_iso
from flowgate.infra.process.route_logging import forward_to_file_log

_SHA_RE = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")
_REF_PART_RE = re.compile(r"[^A-Za-z0-9._-]+")
_MAX_COMMITS = 200

_log = forward_to_file_log(logging.getLogger(__name__))


def _gs():
    from flowgate.delivery.gate.merge import review as git_service
    return git_service


def _git(repo: Path, args: list[str]):
    gs = _gs()
    return gs._run_git(args, cwd=repo, timeout=gs.GIT_LOCAL_TIMEOUT_SEC)


def _git_error(proc, stage: str) -> GitServiceError:
    return GitServiceError(500, "git_error", "Git command failed", details={"stage": stage},
                           diagnostic=_gs()._last_line(proc.stderr))


def _lines(proc, stage: str) -> list[str]:
    if proc.returncode != 0:
        raise _git_error(proc, stage)
    return [line for line in (proc.stdout or "").splitlines() if line]


def _require_target(project_id: str, base_root: Path, branch: str, is_base: bool) -> None:
    """A non-base target passes the merge path's allow-list (a Flow work branch is refused)."""
    if not is_base:
        merge_target.validate_target_branch(project_id, base_root, branch)


def _context(group_id: str, target: Optional[str]) -> tuple[str, dict, Path, str, bool]:
    gs = _gs()
    project_id = gs._project_of_group(group_id)
    cfg = gs._require_enabled_config(project_id)
    base_root = gs._base_root_of(project_id)
    if base_root is None or not (base_root / ".git").exists():
        raise GitServiceError(409, "invalid_state", "base checkout is not available")
    branch = merge_target.normalize_requested_target(target) or \
        merge_target.default_target_of_group(project_id, group_id, cfg)
    if not branch or not gs._ref_exists(base_root, f"refs/heads/{branch}"):
        raise GitServiceError(409, "merge_target_missing", "the target branch does not exist locally",
                              details={"target_branch": branch})
    is_base = branch == merge_target.project_base_branch(cfg)
    _require_target(project_id, base_root, branch, is_base)
    if not gs.git_available():
        raise GitServiceError(500, "git_unavailable",
                              "git binary not found on server (install git in the runtime image)")
    return project_id, cfg, base_root, branch, is_base


def _fetch(project_id: str, base_root: Path) -> None:
    if not merge_target.fetch_origin_pruned(project_id, base_root):
        raise GitServiceError(500, "git_error", "Git fetch failed", details={"stage": "fetch"})


def _full_in(removed: set[str], sha: Optional[str]) -> Optional[str]:
    sha = (sha or "").strip().lower()
    if sha in removed:
        return sha
    if len(sha) >= 7 and len(sha) not in (40, 64):
        return next((s for s in removed if s.startswith(sha)), None)
    return None


def _absorbed_flows(project_id: str, base_root: Path, branch: str, first_parent: list[str],
                    owner: dict[str, dict]) -> list[dict]:
    """Flow work branches that already hold another Flow's (or a direct) commit of the removed
    first-parent line, e.g. through a group update (pull) from the local target: merging them again would
    carry the removed commits back."""
    gs = _gs()
    out = []
    for state in gs.db_git.list_states_of_project(project_id):
        work, gid = state.get("branch"), state.get("group_id")
        if not work or work == branch or not gs._ref_exists(base_root, f"refs/heads/{work}"):
            continue
        foreign = next((sha for sha in first_parent if (owner.get(sha) or {}).get("group_id") != gid), None)
        if foreign is None:
            continue
        hit = gs._is_ancestor(base_root, foreign, f"refs/heads/{work}")
        if hit is None:
            raise GitServiceError(500, "git_error", "Git command failed", details={"stage": "ancestry"})
        if hit:
            out.append({"group_id": gid, "branch": work})
    return out


def _measure(project_id: str, group_id: str, base_root: Path, branch: str) -> tuple[dict, list[dict]]:
    """Local refs only (call after a fetch): the preview answer and the manual merge records
    of the whole removed range."""
    gs = _gs()
    local = gs._rev_parse(base_root, f"refs/heads/{branch}")
    remote_ref = f"refs/remotes/origin/{branch}"
    remote = gs._rev_parse(base_root, remote_ref) if gs._ref_exists(base_root, remote_ref) else None
    out = {"target_branch": branch, "available": False, "reason": None, "local_tip": local,
           "remote_tip": remote, "local_ahead_count": 0, "commits": [], "commits_truncated": False,
           "flows": [], "other_flows": [], "absorbed_flows": []}
    if not local:
        raise GitServiceError(500, "git_error", "Git command failed", details={"stage": "rev_parse"})
    if remote is None:
        out["reason"] = "remote_branch_missing"
        return out, []
    if local == remote:
        out["reason"] = "not_ahead"
        return out, []
    contained = gs._is_ancestor(base_root, remote, local)
    if contained is None:
        raise GitServiceError(500, "git_error", "Git command failed", details={"stage": "ancestry"})
    if not contained:
        out["reason"] = "not_fast_forward"
        return out, []
    span = f"{remote}..{local}"
    removed = set(_lines(_git(base_root, ["rev-list", span]), "rev_list"))
    first_parent = _lines(_git(base_root, ["rev-list", "--first-parent", "--reverse", span]), "first_parent")
    out["local_ahead_count"] = len(removed)
    out["commits_truncated"] = len(first_parent) > _MAX_COMMITS

    def merged_count(sha: str) -> Optional[int]:
        proc = _git(base_root, ["rev-list", "--count", sha, "--not", f"{sha}^1", remote])
        text = (proc.stdout or "").strip()
        return max(int(text) - 1, 0) if proc.returncode == 0 and text.isdigit() else None

    owner: dict[str, dict] = {}
    for rec in merge_target.manual_records_of_target(project_id, branch):
        full = None if rec["rolled_back"] else _full_in(removed, rec["merge_commit"])
        if full is not None:
            owner[full] = rec
    counts: dict[str, Optional[int]] = {}
    flows: dict[str, dict] = {}
    for full, rec in owner.items():
        counts[full] = merged_count(full)
        flow = flows.setdefault(rec["group_id"], {"group_id": rec["group_id"], "merge_ids": [],
                                                  "commit_count": 0})
        flow["merge_ids"].append(rec["merge_id"])
        flow["commit_count"] += counts[full] or 0
    out["flows"] = list(flows.values())
    out["other_flows"] = [f for f in out["flows"] if f["group_id"] != group_id]

    lines = _lines(_git(base_root, ["log", "--first-parent", f"-n{_MAX_COMMITS}",
                                    "--format=%H%x1f%P%x1f%s", span]), "log")
    for line in lines:
        sha, parents, subject = (line.split("\x1f", 2) + ["", ""])[:3]
        entry = {"sha": sha, "subject": subject, "merge": len(parents.split()) > 1, "group_id": None,
                 "merge_id": None, "commit_count": 1}
        if entry["merge"]:
            entry["commit_count"] = counts[sha] if sha in counts else merged_count(sha)
            rec = owner.get(sha)
            if rec is not None:
                entry.update(group_id=rec["group_id"], merge_id=rec["merge_id"])
        out["commits"].append(entry)

    out["absorbed_flows"] = _absorbed_flows(project_id, base_root, branch, first_parent, owner)
    if out["absorbed_flows"]:
        out["reason"] = "absorbed_by_flow"
        return out, []
    out["available"] = True
    return out, list(owner.values())


def preview(group_id: str, target: Optional[str] = None) -> dict:
    """GET …/merge-result/rollback."""
    project_id, _, base_root, branch, is_base = _context(group_id, target)
    from flowgate.infra.git.base import slot as base_slot
    with base_slot._domain_locks(project_id, "R"):
        _fetch(project_id, base_root)
    out, _ = _measure(project_id, group_id, base_root, branch)
    out["is_project_base"] = is_base
    return out


@contextmanager
def _push_locks(project_id: str, group_id: str, branch: str, is_base: bool):
    """The push's locks: G -> B (project base) or W (other target) -> R."""
    ctx = locks.current_context() or locks.new_context("req")
    taken: list[str] = []
    wanted = [("G", group_id, None), ("B", None, None) if is_base else ("W", None, branch), ("R", None, None)]
    try:
        for domain, gid, target_key in wanted:
            o = locks.acquire(domain, project_id, group_id=gid, target_key=target_key,
                              holder_kind="publish", ctx=ctx)
            if not o.ok:
                raise GitServiceError(409, "git_busy", "Another git operation is in progress",
                                      details=locks.outcome_details(o))
            taken.append(o.lock_key)
        yield
    finally:
        for key in reversed(taken):
            if ctx.find_held(key) is not None:
                locks.release(ctx, key)


def _checkouts_of(base_root: Path, branch: str) -> list[Path]:
    proc = _git(base_root, ["worktree", "list", "--porcelain"])
    if proc.returncode != 0:
        raise _git_error(proc, "worktree_list")
    out, path, ref, prunable = [], None, None, False
    for line in [*(proc.stdout or "").splitlines(), ""]:
        if line.startswith("worktree "):
            path, ref, prunable = Path(line[len("worktree "):].strip()), None, False
        elif line.startswith("branch "):
            ref = line[len("branch "):].strip()
        elif line.startswith("prunable"):
            prunable = True
        elif not line and path is not None:
            if ref == f"refs/heads/{branch}" and not prunable:
                out.append(path)
            path = None
    return out


def _require_clean(tree: Path, local: str, remote: str) -> None:
    """No tracked change, and no untracked file in the way of the tree origin's tip restores."""
    gs = _gs()
    head = gs._rev_parse(tree, "HEAD")
    proc = _git(tree, ["status", "--porcelain", "--untracked-files=no"])
    if proc.returncode != 0 or head is None:
        raise _git_error(proc, "status")
    if head != local or (proc.stdout or "").strip():
        raise GitServiceError(409, "target_worktree_dirty",
                              "the worktree of the target branch has local changes")
    proc = _git(tree, ["read-tree", "-n", "-m", "-u", local, remote])
    if proc.returncode != 0:
        raise GitServiceError(409, "target_worktree_dirty",
                              "files in the worktree of the target branch block the rollback",
                              details={"reason": "untracked_in_way"}, diagnostic=gs._last_line(proc.stderr))


def _backup_ref(group_id: str) -> str:
    flow = _REF_PART_RE.sub("_", group_id).strip("._") or "flow"
    flow = re.sub(r"\.{2,}", ".", flow)
    if flow.endswith(".lock"):
        flow = flow[:-5] + "_lock"
    return f"refs/flowgate/backup/{flow}/{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')}"


def _undo(steps: list, backup: str) -> None:
    """Put back what a failed rollback already changed (newest first)."""
    for label, step in reversed(steps):
        try:
            proc = step()
            if proc is not None and proc.returncode != 0:
                _log.warning("merge rollback undo failed: step=%s backup=%s git=%s",
                             label, backup, _gs()._last_line(proc.stderr))
        except Exception:  # noqa: BLE001 - keep undoing the rest
            _log.warning("merge rollback undo failed: step=%s backup=%s", label, backup, exc_info=True)


def execute(group_id: str, expected_local_tip=None, target: Optional[str] = None) -> dict:
    """POST …/merge-result/rollback: local target back to origin's tip; old tip kept in a backup ref."""
    gs = _gs()
    expected = expected_local_tip.strip().lower() if isinstance(expected_local_tip, str) else ""
    if not _SHA_RE.match(expected):
        raise GitServiceError(422, "invalid_request", "expected_local_tip must be a full commit sha")
    project_id, _, base_root, branch, is_base = _context(group_id, target)
    with _push_locks(project_id, group_id, branch, is_base):
        manual_merge._require_target_owner(project_id, branch, is_base)
        _require_target(project_id, base_root, branch, is_base)
        _fetch(project_id, base_root)
        state, records = _measure(project_id, group_id, base_root, branch)
        if not state["available"]:
            raise GitServiceError(409, "rollback_unavailable", "nothing to roll back",
                                  details={"reason": state["reason"], "target_branch": branch,
                                           "absorbed_flows": state["absorbed_flows"]})
        local, remote = state["local_tip"], state["remote_tip"]
        if local != expected:
            raise GitServiceError(409, "stale_target", "the local target branch moved since the preview",
                                  details={"reason": "local_tip_changed", "target_branch": branch,
                                           "local_tip": local})
        trees = _checkouts_of(base_root, branch)
        for tree in trees:
            _require_clean(tree, local, remote)
        backup = _backup_ref(group_id)
        proc = _git(base_root, ["update-ref", "-m", "flowgate: rollback backup", backup, local, ""])
        if proc.returncode != 0:
            raise _git_error(proc, "backup_ref")
        done: list = []
        marked: list[dict] = []
        record = {"at": now_iso(), "by_group_id": group_id, "backup_ref": backup,
                  "local_tip": local, "remote_tip": remote}
        try:
            for tree in trees:
                proc = _git(tree, ["read-tree", "-m", "-u", local, remote])
                if proc.returncode != 0:
                    raise _git_error(proc, "read_tree")
                done.append(("read_tree", lambda t=tree: _git(t, ["read-tree", "-m", "-u", remote, local])))
            proc = _git(base_root, ["update-ref", "-m", "flowgate: rollback local merge",
                                    f"refs/heads/{branch}", remote, local])
            if proc.returncode != 0:
                raise _git_error(proc, "update_ref")
            done.append(("update_ref", lambda: _git(base_root, ["update-ref", "-m", "flowgate: rollback undone",
                                                                f"refs/heads/{branch}", local, remote])))
            for rec in records:
                merge_target.mark_manual_rolled_back(rec["merge_id"], record)
                done.append(("mark", lambda m=rec["merge_id"]: merge_target.mark_manual_rolled_back(m, None)))
                marked.append({"group_id": rec["group_id"], "merge_id": rec["merge_id"]})
        except Exception as exc:
            _undo(done, backup)
            if isinstance(exc, GitServiceError) and isinstance(exc.details, dict):
                exc.details["backup_ref"] = backup
            raise
    if is_base:
        gs._emit_pending_changed(project_id, None, None)
    return {"target_branch": branch, "is_project_base": is_base, "backup_ref": backup,
            "previous_local_tip": local, "local_tip": remote, "removed_count": state["local_ahead_count"],
            "commits": state["commits"], "flows": state["flows"], "other_flows": state["other_flows"],
            "rolled_back_merges": marked}
