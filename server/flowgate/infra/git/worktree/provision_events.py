"""Worktree provisioning records: the failure note, the fork floor, and the ready / failed events.

Moved out of ``service`` unchanged; ``service`` imports these names back, so
``from flowgate.infra.git.worktree.service import take_worktree_failure_reason`` keeps working.
"""
from __future__ import annotations

import logging
import threading
from pathlib import Path
from typing import Optional

from flowgate.infra.storage.paths import get_storage_root

from flowgate.infra.git.refs import _untracked_files

# Kept under the name of the module these functions came from.
_log = logging.getLogger("flowgate.infra.git.worktree.service")

# ``ensure_worktree`` keeps its 'skipped' | 'ok' | 'failed' contract, but a caller that must tell a
# refusal that passes (another provision job queued / running: ``git_busy``; a branch merge holding the group:
# ``branch_merge_claim_active``) from a broken slot reads this thread's last failure reason right after the call
# (``take_worktree_failure_reason``). Every failure that goes through ``_fail_worktree`` is noted, so the reason also
# reaches the caller's diagnostics.
TRANSIENT_WORKTREE_FAILURES = frozenset({"git_busy", "branch_merge_claim_active"})
_failure = threading.local()


def _note_worktree_failure(reason: Optional[str]) -> None:
    _failure.reason = reason


def take_worktree_failure_reason() -> Optional[str]:
    """This thread's last ``ensure_worktree`` failure reason (None when none), cleared as it is read."""
    reason = getattr(_failure, "reason", None)
    _failure.reason = None
    return reason


def _worktree_start_point(base_root: Path, base_branch: str) -> str:
    """Where a brand-new group branch forks from.

    Historically always `origin/<base>` when that ref existed, so a group always
    started from the newest published state. But `base_commit` deliberately does
    NOT push (its commit rides along on the next finalize's base push), so a
    locally committed file stayed absent from every worktree created afterwards —
    i.e. "commit it and the agent can see it" was still false even after the operator could commit
    untracked files through the UI.

    So: prefer the LOCAL base branch whenever it already contains everything
    origin has (fast-forward-ahead or equal) — it is then strictly the newer of
    the two and loses nothing. Only when origin is ahead or the two have
    diverged does `origin/<base>` win, preserving the original intent; a genuine
    divergence is the `base_diverged` condition and stays finalize's problem,
    not this function's.
    """
    from flowgate.delivery.gate.merge import review as _gs
    remote = f"origin/{base_branch}"
    if not _gs._ref_exists(base_root, f"refs/remotes/{remote}"):
        return base_branch
    if not _gs._ref_exists(base_root, f"refs/heads/{base_branch}"):
        return remote
    contains = _gs._run_git(["merge-base", "--is-ancestor", remote, base_branch], cwd=base_root)
    return base_branch if contains.returncode == 0 else remote


def _record_floor_safe(
    project_id: str, group_id: str, repo: Path, *, start_ref: str, work_base_ref: str,
    kind: str, source_ref: Optional[str] = None, terminal_commit: Optional[str] = None,
    head: Optional[str] = None,
) -> None:
    """Record the group's fork commit. A failure never breaks
    provisioning: the group simply has no usable floor, which every scope read
    reports as ``group_work_base_unverified`` instead of guessing one."""
    from flowgate.infra.git.base import scope as scope_base
    try:
        scope_base.record_fork(
            project_id, group_id, repo, start_ref=start_ref, work_base_ref=work_base_ref,
            kind=kind, terminal_commit=terminal_commit, head=head, source_ref=source_ref,
        )
    except Exception:
        _log.warning("work base fork record failed for %s", group_id, exc_info=True)


def _record_reopen_floor(
    project_id: str, group_id: str, base_root: Path, branch: str, work_base_ref: str,
    terminal_commit: str,
) -> None:
    """A terminal reopen starts a new scope: the floor is where the reopened branch
    meets the work base now (C1 included when it was merged there)."""
    from flowgate.delivery.gate.merge import review as _gs
    source = _worktree_start_point(base_root, work_base_ref)
    proc = _gs._run_git(["merge-base", f"refs/heads/{branch}", source], cwd=base_root)
    floor = (proc.stdout or "").strip() if proc.returncode == 0 else ""
    if not floor:
        _log.warning("terminal reopen floor unresolvable for %s", group_id)
        try:
            _gs.db_git.set_work_base_record(
                group_id, work_base_sha=None, work_base_sync_sha=None, state="unverified",
                evidence={"origin": "reopen_fork", "reason": "work_base_missing",
                          "terminal_commit": terminal_commit},
            )
        except Exception:
            _log.warning("work base reopen record failed for %s", group_id, exc_info=True)
        return
    _record_floor_safe(
        project_id, group_id, base_root, start_ref=floor, work_base_ref=work_base_ref,
        kind="reopen_fork", source_ref=source, terminal_commit=terminal_commit,
        head=f"refs/heads/{branch}",
    )


def _emit_worktree_ready(
    project_id: str, group_id: str, branch: str, base_branch: str, wt_path: Path, *,
    created: bool, base_root: Optional[Path] = None,
) -> None:
    from flowgate.delivery.gate.merge import review as _gs
    try:
        rel = wt_path.relative_to(get_storage_root()).as_posix()
    except Exception:
        rel = str(wt_path)
    payload = {
        "project": project_id,
        "group_id": group_id,
        "branch": branch,
        "base_branch": base_branch,
        "worktree_path": rel,
        "created": created,
    }
    # `worktree add` checks out a COMMIT, so whatever is
    # sitting uncommitted in the base checkout does not exist in the tree the
    # workers read. That isolation is correct and stays — but the
    # operator learns about it, today, only by watching an agent claim a file is
    # missing. Ship the count at the moment the worktree appears so the UI can
    # warn up front. Advisory only: never let it fail the provisioning.
    try:
        if base_root is not None:
            untracked = _untracked_files(base_root)
            if untracked:
                payload["base_untracked_count"] = len(untracked)
                payload["base_untracked"] = untracked[:20]
    except Exception:
        _log.warning("worktree-ready untracked probe failed for %s", group_id, exc_info=True)
    _gs._emit("git_worktree_ready", project_id, group_id, payload)


def _emit_worktree_failed(
    project_id: str, group_id: str, branch: Optional[str], error: str
) -> None:
    from flowgate.delivery.gate.merge import review as _gs
    _gs._emit("git_worktree_failed", project_id, group_id, {
        "project": project_id,
        "group_id": group_id,
        "branch": branch,
        "error": error,
    })


def _fail_worktree(
    project_id: str, group_id: str, branch: Optional[str], error: str
) -> None:
    """Persist the provisioning failure then emit the live SSE.

    The persistent record lets the status query resurface the failure long after
    the one-shot SSE is gone — a worker without a slot no longer
    fails silently. Persistence is best-effort so a bookkeeping error never
    swallows the operator-facing SSE."""
    from flowgate.delivery.gate.merge import review as _gs
    _note_worktree_failure(error)
    try:
        _gs.db_git.upsert_provision_failure(group_id, project_id, branch or "", error)
    except Exception:
        _log.warning("record provision failure failed for %s", group_id, exc_info=True)
    _emit_worktree_failed(project_id, group_id, branch, error)
