"""Managed target workspace: preparing, releasing and the ownership questions asked before any git write in it.

Split out of ``target.py``. ``target`` re-exports these names lazily (module ``__getattr__``), so importing them
from ``flowgate.delivery.gate.merge.finalize.target`` keeps working without an import cycle.
"""
from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Optional

from flowgate.infra.git.credentials import GitServiceError

from flowgate.delivery.gate.merge.finalize.target import (
    MergeTargetContext, OWNER_MARKER, OWN_ABSENT, OWN_MISMATCH, OWN_OWNED, OWN_STALE,
    _target_error, _write_owner_marker, read_owner_marker, resolve_session_target, target_record,
)
from flowgate.delivery.gate.merge.finalize.target_view import invalidate_check_targets

# The logger of ``target.py``, where this code lived: log records keep their logger name.
_log = logging.getLogger("flowgate.delivery.gate.merge.finalize.target")

# Timing of the managed workspace's own steps (worktree prune / add / remove, the rmtree fallback and the reset / clean
# of a reused dedicated tree: prepare.reset, prepare.clean, release.reset, release.clean): one INFO line
# per step in logs/default.log under the logger below. Measurement only — the session claim, the session context and
# every return value / exception of the steps are untouched (these calls stay outside ``_run_session_git``).
TIMING_LOGGER_NAME = "flowgate.merge_target.timing"
_timing_log = None


def _timing_logger():
    global _timing_log
    if _timing_log is None:
        from flowgate.infra.process.route_logging import forward_to_file_log
        logger = logging.getLogger(TIMING_LOGGER_NAME)
        logger.setLevel(logging.INFO)
        _timing_log = forward_to_file_log(logger, logging.INFO)
    return _timing_log


def _log_timing(step: str, started: float, wdir, returncode=None) -> None:
    """One timing line; never raises into the merge."""
    try:
        _timing_logger().info(
            "merge target workspace timing: step=%s ms=%d exit=%s workspace=%s",
            step, int((time.perf_counter() - started) * 1000), returncode, getattr(wdir, "name", wdir),
        )
    except Exception:  # noqa: BLE001 -- logging must never break the caller
        pass


def _timed_git(step: str, args: list, base_root, wdir, *, cwd=None):
    """``review._run_git(args, cwd=cwd or base_root)`` with its wall time logged (also when it raises)."""
    from flowgate.delivery.gate.merge import review as _gs
    started = time.perf_counter()
    returncode = None
    try:
        proc = _gs._run_git(args, cwd=cwd if cwd is not None else base_root)
        returncode = getattr(proc, "returncode", None)
        return proc
    finally:
        _log_timing(step, started, wdir, returncode)


def _attached_tree(tree: Path, branch: str, base_root: Path) -> bool:
    """``tree`` is a worktree of the base repository with ``branch`` checked out (not detached).

    Read-only; any failure to prove it (no tree, detached HEAD, another branch, a tree git no longer knows,
    a tree of another repository) is ``False`` and the caller removes / recreates the tree."""
    from flowgate.delivery.gate.merge import review as _gs
    try:
        if not tree.is_dir():
            return False
        head = _gs._run_git(["symbolic-ref", "-q", "HEAD"], cwd=tree)
        if head.returncode != 0 or (head.stdout or "").strip() != f"refs/heads/{branch}":
            return False
        own = _gs._run_git(["rev-parse", "--show-toplevel", "--git-common-dir"], cwd=tree)
        base = _gs._run_git(["rev-parse", "--git-common-dir"], cwd=base_root)
        if own.returncode != 0 or base.returncode != 0:
            return False
        lines = [line.strip() for line in (own.stdout or "").splitlines() if line.strip()]
        if len(lines) < 2 or Path(lines[0]).resolve() != tree.resolve():
            return False
        return (tree / lines[1]).resolve() == (base_root / (base.stdout or "").strip()).resolve()
    except Exception:  # noqa: BLE001 -- unprovable is "not reusable", never an error
        return False


def _registered_worktree(tree: Path, base_root: Path) -> bool:
    """``git worktree list`` of the base repository names ``tree`` itself (read-only; ``False`` when unprovable)."""
    from flowgate.delivery.gate.merge import review as _gs
    try:
        proc = _gs._run_git(["worktree", "list", "--porcelain"], cwd=base_root)
        if proc.returncode != 0:
            return False
        target = tree.resolve()
        return any(
            Path(line[len("worktree "):].strip()).resolve() == target
            for line in (proc.stdout or "").splitlines() if line.startswith("worktree ")
        )
    except Exception:  # noqa: BLE001 -- unprovable is "not registered"
        return False


def _dedicated_tree(tree: Path, branch: str, base_root: Path) -> bool:
    """``tree`` is provably ``branch``'s dedicated worktree: a real folder (never a link) that git lists as a
    worktree of the base repository, with ``branch`` checked out. Only such a folder in ``src`` is ever reused,
    reset or removed; anything else found there is left with its content."""
    if tree.is_symlink():
        return False
    return _attached_tree(tree, branch, base_root) and _registered_worktree(tree, base_root)


def _absent_or_emptied(path: Path) -> bool:
    """``True`` when nothing is at ``path``. An empty real folder (for example the ``topic`` folder a deleted
    ``topic/one`` left behind) holds nothing to keep and is removed first; anything else is left as it is."""
    if path.is_symlink():
        return False
    try:
        if path.is_dir() and not any(path.iterdir()):
            path.rmdir()
    except OSError:
        return False
    return not path.exists()


def _path_conflict(ctx: MergeTargetContext) -> GitServiceError:
    """The branch's source folder holds something that is not its dedicated worktree: kept, never removed."""
    return _target_error(
        409, "merge_target_path_conflict",
        "the target branch's folder exists but is not its dedicated worktree; it was left as it is",
        ctx.target_branch, reason="not_dedicated_worktree",
    )


def _reset_tree(tree: Path, base_root: Path, wdir: Path, phase: str) -> bool:
    """Bring an attached tree back to its branch tip with nothing of an earlier merge left.

    ``reset --hard HEAD`` (HEAD is the branch ref itself, so the ref never moves; a merge in progress —
    MERGE_HEAD, conflict stages — is dropped with it) then ``clean -ffdx`` (the second ``-f`` makes git also
    delete untracked nested repositories, which a single ``-f`` skips while still exiting 0). ``True`` only
    when both succeed, no merge is left in progress and ``status`` proves the tree holds nothing but the
    branch tip (no change, no untracked or ignored path left); anything else is ``False`` and the caller
    removes / recreates the tree."""
    from flowgate.delivery.gate.merge import review as _gs
    try:
        reset = _timed_git(f"{phase}.reset", ["reset", "--hard", "HEAD"], base_root, wdir, cwd=tree)
        if reset.returncode != 0:
            _log.warning("merge target workspace reset failed (%s): %s", tree, _gs._last_line(reset.stderr))
            return False
        clean = _timed_git(f"{phase}.clean", ["clean", "-ffdx"], base_root, wdir, cwd=tree)
        if clean.returncode != 0:
            _log.warning("merge target workspace clean failed (%s): %s", tree, _gs._last_line(clean.stderr))
            return False
        if _gs._merge_in_progress(tree):
            return False
        left = _gs._run_git(
            ["status", "--porcelain", "--ignored", "--untracked-files=all"], cwd=tree,
        )
        if left.returncode != 0 or (left.stdout or "").strip():
            _log.warning(
                "merge target workspace not clean after reset (%s): %s", tree,
                _gs._last_line(left.stderr) if left.returncode != 0 else _gs._last_line(left.stdout),
            )
            return False
        return True
    except Exception:  # noqa: BLE001 -- a failed reset falls back to remove / recreate
        _log.warning("merge target workspace reset failed: %s", tree, exc_info=True)
        return False


def prepare_workspace(ctx: MergeTargetContext, *, detached: bool = False) -> None:
    """Materialize the managed worktree for a non-base attempt (under the lock).

    The marker is written BEFORE the worktree is touched so a crash never leaves a tree
    with somebody's merge state and no marker. A tree already checked out on the target
    branch (the branch's dedicated worktree, kept by :func:`release_workspace`) is reused:
    it is reset to the branch tip (the ref may have moved outside it) and cleaned instead
    of being removed and added again. Any other leftover FlowGate owns — the detached tree
    of a base-target merge, a dedicated tree whose reset failed, or a stale marker of a
    closed attempt (verified by plan_finalize_target) — is removed and the tree is added
    again as before.

    The branch's merge folder is its source folder (``src_root``), so only a provable
    dedicated worktree (:func:`_dedicated_tree`) or an empty folder is ever removed there.
    Any other folder at that path — unregistered, a link, another branch, or one git
    refuses to remove — is left with its content and the attempt is refused with
    ``merge_target_path_conflict`` before its marker is written. The detached folder of a
    base-target merge sits inside the marker folder and is removed as before."""
    from flowgate.delivery.gate.merge import review as _gs
    if ctx.is_project_base or ctx.target_kind == "worktree" or not ctx.managed_workspace:
        return
    assert ctx.workspace_dir is not None and ctx.root is not None
    base_root = _gs._base_root_of(ctx.project_id)
    if base_root is None:
        raise GitServiceError(409, "invalid_state", "base checkout is not available")
    reuse = not detached and _dedicated_tree(ctx.root, ctx.target_branch, base_root)
    if not reuse and not detached and not _absent_or_emptied(ctx.root):
        raise _path_conflict(ctx)
    if not reuse and (read_owner_marker(ctx.workspace_dir) is not None or ctx.root.exists()
                      or ctx.root.is_symlink()):
        _remove_workspace(ctx.workspace_dir, base_root, tree=ctx.root)
    _write_owner_marker(ctx)
    invalidate_check_targets(ctx.project_id)
    if reuse:
        if _reset_tree(ctx.root, base_root, ctx.workspace_dir, "prepare"):
            return
        _log.warning("merge target workspace %s could not be reset — removed and added again", ctx.root)
        if not _remove_workspace(ctx.workspace_dir, base_root, tree=ctx.root, branch=ctx.target_branch) and (
                ctx.root.exists() or ctx.root.is_symlink()):
            raise _path_conflict(ctx)
        _write_owner_marker(ctx)
    _timed_git("prepare.prune", ["worktree", "prune"], base_root, ctx.workspace_dir)
    add_args = ["worktree", "add"]
    if detached:
        add_args.append("--detach")
    add_args.extend([str(ctx.root), ctx.target_branch])
    proc = _timed_git("prepare.add", add_args, base_root, ctx.workspace_dir)
    if proc.returncode != 0 or not ctx.root.is_dir():
        raise _target_error(
            409, "merge_target_checkout_failed",
            "could not prepare the target branch workspace", ctx.target_branch,
            diagnostic=_gs._last_line(proc.stderr),
        )


def _remove_workspace(wdir: Path, base_root: Path, *, tree: Path, branch: Optional[str] = None) -> bool:
    """Remove the worktree ``tree`` and the marker folder ``wdir`` (its ``owner.json`` with it).

    ``tree`` is passed separately: a branch's merge folder is its source folder, outside the
    marker folder (only a base-target merge's detached folder or a Graph attempt's tree sits
    inside it). ``True`` when neither is left on disk.

    A tree inside ``wdir`` is FlowGate's own folder: ``git worktree remove`` and, when git
    refuses, a recursive delete (a link there is unlinked, never followed). A tree outside
    ``wdir`` is removed only when it is provably ``branch``'s dedicated worktree
    (:func:`_dedicated_tree`), and only by ``git worktree remove``: without ``branch``, for any
    other folder, or when git refuses, it is left with its content, the marker is kept and
    ``False`` is returned."""
    from flowgate.infra.git.worktree.service import _force_rmtree
    inside = tree.parent == wdir and not wdir.is_symlink()
    if tree.is_symlink():
        if not inside:
            _log.warning("merge target workspace is a link — left intact: %s", tree)
            return False
        try:
            tree.unlink()  # the link itself, never what it points to
        except OSError:
            _log.warning("merge target workspace link could not be removed: %s", tree, exc_info=True)
            return False
    elif tree.exists():
        if not inside and (branch is None or not _dedicated_tree(tree, branch, base_root)):
            _log.warning("merge target workspace is not a dedicated worktree — left intact: %s", tree)
            return False
        _timed_git("remove.worktree_remove", ["worktree", "remove", "--force", "--force", str(tree)], base_root, wdir)
        if tree.exists() and not inside:
            _log.warning("git could not remove the dedicated worktree — left intact: %s", tree)
            return False
        if tree.exists():
            started = time.perf_counter()
            try:
                removed = _force_rmtree(tree)
            finally:
                _log_timing("remove.rmtree_fallback", started, wdir)
            if not removed:
                _log.warning("merge target workspace could not be removed: %s", tree)
                return False
    _timed_git("remove.prune", ["worktree", "prune"], base_root, wdir)
    try:
        (wdir / OWNER_MARKER).unlink()
    except FileNotFoundError:
        pass
    try:
        wdir.rmdir()
    except OSError:
        pass
    return not tree.exists() and not wdir.exists()


def release_workspace(ctx: MergeTargetContext) -> bool:
    """Give the managed workspace back ONLY when its owner marker names this attempt.

    A tree checked out on the target branch (the branch's dedicated worktree) is kept:
    it is reset to the branch tip and cleaned, and only the marker is removed. A
    detached tree (a base-target branch merge), any other tree, or a failed reset is
    removed as before. ``True`` = this attempt no longer holds the workspace (marker
    gone; tree reset or removed)."""
    from flowgate.delivery.gate.merge import review as _gs
    if (
        ctx.is_project_base
        or ctx.workspace_dir is None
        or ctx.root is None
        or ctx.target_kind == "worktree"
        or not ctx.managed_workspace
    ):
        return False
    marker = read_owner_marker(ctx.workspace_dir)
    if (
        not marker or marker.get("_invalid")
        or marker.get("owner") != ctx.owner
        or str(marker.get("merge_id")) != str(ctx.merge_id)
    ):
        if marker is not None:
            _log.warning(
                "merge target workspace %s is owned by another attempt — left intact",
                ctx.workspace_dir,
            )
        return False
    base_root = _gs._base_root_of(ctx.project_id)
    if base_root is None:
        return False
    tree = ctx.root
    if _dedicated_tree(tree, ctx.target_branch, base_root) and _reset_tree(tree, base_root, ctx.workspace_dir, "release"):
        try:
            (ctx.workspace_dir / OWNER_MARKER).unlink()
        except FileNotFoundError:
            pass
        except OSError:
            _log.warning("merge target workspace marker could not be removed: %s", ctx.workspace_dir, exc_info=True)
        try:
            ctx.workspace_dir.rmdir()  # the marker folder holds nothing else for a kept tree
        except OSError:
            pass
        released = read_owner_marker(ctx.workspace_dir) is None
    else:
        released = _remove_workspace(ctx.workspace_dir, base_root, tree=tree, branch=ctx.target_branch)
    invalidate_check_targets(ctx.project_id)
    return released


def workspace_ownership(ctx: MergeTargetContext) -> str:
    """Whose merge state sits in this attempt's target root — asked BEFORE any git
    write there (abort, TTL, orphan / startup / interrupted recovery; §9.1/§9.3).

    owned    — a base/legacy target (the shared checkout is serialized by the
               project lock and the base gate, not by a marker), or the marker names
               exactly this attempt (merge_id AND owner)
    absent   — no marker: nothing of anybody's merge state is on disk (a tree
               without a marker is the branch's idle dedicated worktree)
    stale    — the marker of ANOTHER attempt that is already closed and whose record
               agrees with it (inspect_workspace's reclaimable leftover): this
               attempt never took the workspace
    mismatch — anything else (another/unknown owner, unreadable marker): fail
               closed — touch neither git nor the row
    """
    from flowgate.delivery.gate.merge import review as _gs
    if ctx.target_kind == "worktree" or not ctx.managed_workspace:
        if ctx.root is None:
            return OWN_MISMATCH
        if not ctx.root.exists():
            return OWN_ABSENT
        return OWN_OWNED
    if ctx.is_project_base or ctx.workspace_dir is None:
        return OWN_OWNED
    marker = read_owner_marker(ctx.workspace_dir)
    if marker is None:
        return OWN_ABSENT
    if marker.get("_invalid"):
        return OWN_MISMATCH
    same_id = str(marker.get("merge_id")) == str(ctx.merge_id)
    if same_id and marker.get("owner") == ctx.owner:
        return OWN_OWNED
    if not same_id:
        try:
            prior = _gs.db_git.get_session(int(marker.get("merge_id")))
        except Exception:
            prior = None
        prior_rec = target_record(prior)
        if (
            prior is not None and prior.get("status") != "open" and prior_rec
            and prior_rec.get("owner") == marker.get("owner")
            and prior_rec.get("branch") == ctx.target_branch
        ):
            return OWN_STALE
    return OWN_MISMATCH


def session_workspace_ownership(session: dict) -> str:
    """:func:`workspace_ownership` of one open session; a legacy row is base-owned."""
    if target_record(session) is None:
        return OWN_OWNED
    return workspace_ownership(resolve_session_target(session))


def raise_if_not_workspace_owner(ctx: MergeTargetContext) -> None:
    """409 before a user action changes git state in a workspace it does not own."""
    verdict = workspace_ownership(ctx)
    if verdict in (OWN_OWNED, OWN_ABSENT):
        return
    raise _target_error(
        409, "merge_target_owner_mismatch",
        "the target workspace is not owned by this attempt; its merge state was left intact",
        ctx.target_branch, merge_id=ctx.merge_id, reason=verdict,
    )
