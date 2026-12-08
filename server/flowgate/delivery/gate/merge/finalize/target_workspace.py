"""Managed target workspace: preparing, releasing and the ownership questions asked before any git write in it.

Split out of ``target.py``. ``target`` re-exports these names lazily (module ``__getattr__``), so importing them
from ``flowgate.delivery.gate.merge.finalize.target`` keeps working without an import cycle.
"""
from __future__ import annotations

import logging
import time
from pathlib import Path

from flowgate.infra.git.credentials import GitServiceError

from flowgate.delivery.gate.merge.finalize.target import (
    MergeTargetContext, OWNER_MARKER, OWN_ABSENT, OWN_MISMATCH, OWN_OWNED, OWN_STALE, WORKSPACE_TREE,
    _target_error, _write_owner_marker, read_owner_marker, resolve_session_target, target_record,
)
from flowgate.delivery.gate.merge.finalize.target_view import invalidate_check_targets

# The logger of ``target.py``, where this code lived: log records keep their logger name.
_log = logging.getLogger("flowgate.delivery.gate.merge.finalize.target")

# Timing of the managed workspace's own steps (worktree prune / add / remove and the rmtree fallback): one INFO line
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


def _timed_git(step: str, args: list, base_root, wdir):
    """``review._run_git(args, cwd=base_root)`` with its wall time logged (also when it raises)."""
    from flowgate.delivery.gate.merge import review as _gs
    started = time.perf_counter()
    returncode = None
    try:
        proc = _gs._run_git(args, cwd=base_root)
        returncode = getattr(proc, "returncode", None)
        return proc
    finally:
        _log_timing(step, started, wdir, returncode)


def prepare_workspace(ctx: MergeTargetContext, *, detached: bool = False) -> None:
    """Materialize the managed worktree for a non-base attempt (under the lock).

    The marker is written BEFORE the worktree so a crash never leaves an unowned
    tree; a stale leftover of a closed attempt (verified by plan_finalize_target)
    is reclaimed first."""
    from flowgate.delivery.gate.merge import review as _gs
    if ctx.is_project_base or ctx.target_kind == "worktree" or not ctx.managed_workspace:
        return
    assert ctx.workspace_dir is not None and ctx.root is not None
    base_root = _gs._base_root_of(ctx.project_id)
    if base_root is None:
        raise GitServiceError(409, "invalid_state", "base checkout is not available")
    if read_owner_marker(ctx.workspace_dir) is not None or ctx.root.exists():
        _remove_workspace(ctx.workspace_dir, base_root)
    _write_owner_marker(ctx)
    invalidate_check_targets(ctx.project_id)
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


def _remove_workspace(wdir: Path, base_root: Path) -> bool:
    from flowgate.infra.git.worktree.service import _force_rmtree
    tree = wdir / WORKSPACE_TREE
    if tree.exists():
        _timed_git("remove.worktree_remove", ["worktree", "remove", "--force", "--force", str(tree)], base_root, wdir)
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
    return not wdir.exists()


def release_workspace(ctx: MergeTargetContext) -> bool:
    """Remove the managed workspace ONLY when its owner marker names this attempt."""
    from flowgate.delivery.gate.merge import review as _gs
    if (
        ctx.is_project_base
        or ctx.workspace_dir is None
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
    removed = _remove_workspace(ctx.workspace_dir, base_root)
    invalidate_check_targets(ctx.project_id)
    return removed


def workspace_ownership(ctx: MergeTargetContext) -> str:
    """Whose merge state sits in this attempt's target root — asked BEFORE any git
    write there (abort, TTL, orphan / startup / interrupted recovery; §9.1/§9.3).

    owned    — a base/legacy target (the shared checkout is serialized by the
               project lock and the base gate, not by a marker), or the marker names
               exactly this attempt (merge_id AND owner)
    absent   — no marker and no tree: nothing of anybody's is on disk
    stale    — the marker of ANOTHER attempt that is already closed and whose record
               agrees with it (inspect_workspace's reclaimable leftover): this
               attempt never took the workspace
    mismatch — anything else (another/unknown owner, unreadable marker, a tree
               without a marker): fail closed — touch neither git nor the row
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
        return OWN_MISMATCH if (ctx.workspace_dir / WORKSPACE_TREE).exists() else OWN_ABSENT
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
