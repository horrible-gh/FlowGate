"""The Group lock of the TR history paths and the TR commit cancel / terminal reopen session:
the pre-lock gate the rewind preview shares, opening a session under the locks, and closing it.

Split out of ``commit.py``, which imports every name here back, so
``flowgate.delivery.gate.merge.commit`` still exports them. This module must not import
``commit`` (that would add an import cycle).
"""
from __future__ import annotations

import logging
import re
import uuid
from typing import Optional, Sequence

from flowgate.infra.git.credentials import _author_env_from_cfg
from flowgate.infra.git.refs import _commits_present

# The logger of ``commit.py``, where this code lived: log records keep their logger name.
_log = logging.getLogger("flowgate.delivery.gate.merge.commit")


def _acquire_group_lock(project_id: str, group_id: str, holder_kind: str, *,
                        no_wait: bool = False) -> Optional[tuple]:
    """The Group's G for the TR history paths (0666 D 3.10), or None when refused.

    Never raises: these callers answer a refusal with ``git_busy`` and must not fail
    the approval or rewind around them. A caller bug (LockProgramError, e.g.
    an acquire inside a DB transaction) is logged and refused the same way.
    """
    from flowgate.infra.git.locks import manager as lock_manager
    try:
        outcome, ctx = lock_manager.acquire_group(
            project_id, group_id, holder_kind=holder_kind,
            mode=lock_manager.NO_WAIT if no_wait else "interactive",
        )
    except lock_manager.LockProgramError:
        _log.error("group lock refused for %s/%s (%s)", project_id, group_id, holder_kind,
                   exc_info=True)
        return None
    except Exception:
        _log.warning("group lock failed for %s/%s (%s)", project_id, group_id, holder_kind,
                     exc_info=True)
        return None
    if not outcome.ok:
        _log.info("group lock busy for %s/%s (%s): %s", project_id, group_id, holder_kind,
                  lock_manager.outcome_details(outcome))
        return None
    return ctx, outcome.lock_key


def _release_group_lock(lock: Optional[tuple]) -> None:
    from flowgate.infra.git.locks import manager as lock_manager
    if lock is None:
        return
    ctx, key = lock
    try:
        lock_manager.release(ctx, key)
    except Exception:
        _log.warning("group lock release failed for %s", key, exc_info=True)


def _cancel_prelock_gate(group_id: str) -> dict:
    """G2~G7 — everything that can be judged from the DB alone.

    Split out of :func:`open_cancel_session` because the rewind dialog's preview must
    answer with the SAME reading in the SAME order (observed group state); two copies
    of this ladder is exactly how a dialog ends up saying "2 commits will be reverted"
    about a group whose cancel then refuses.
    """
    from flowgate.delivery.gate.merge import review as _gs
    out = {
        "blocked_reason": None, "block_sub": None,
        "project_id": None, "cfg": None, "state": None,
    }

    def blocked(reason: str, sub: str) -> dict:
        return {**out, "blocked_reason": reason, "block_sub": sub}

    project_id = _gs._project_of_group(group_id)
    if not project_id:
        return blocked("git_inactive", "integration_disabled")
    out["project_id"] = project_id
    cfg = _gs.db_git.get_config(project_id)                                # G2
    if cfg is None or not cfg.get("enabled"):
        return blocked("git_inactive", "integration_disabled")
    out["cfg"] = cfg
    state = _gs.db_git.get_state(group_id)                                 # G3
    if state is None:
        return blocked("git_inactive", "no_group_git_state")
    out["state"] = state
    if not _gs.git_available():                                           # G4
        return blocked("git_inactive", "git_unavailable")
    status = state.get("status") or "none"
    if status in ("merged", "pushed"):                                     # G5
        return blocked("already_merged", "already_merged")
    if status in ("merging", "conflict"):                                  # G6
        return blocked("git_busy", "merge_in_flight")
    if not state.get("worktree_registered") or not state.get("branch"):    # G7
        return blocked("no_worktree", "worktree_unregistered")
    try:
        claim = _gs.get_branch_merge_group_claim(group_id)
        if claim is not None:
            return blocked("git_busy", "branch_merge_claim_active")
    except Exception:
        return blocked("git_busy", "branch_merge_claim_query_failed")
    return out


# the preview's group-level status. `git_busy`/`dirty_worktree` are NOT in
# it: both are true only at the instant a revert is being laid down, and a dialog that
# opened ten seconds ago would be stating them as facts (introduction). A merge in
# flight therefore previews as "active" and the confirm press answers `git_busy` — with
# a [Retry] button, which is the honest sequence.
_PREVIEW_STATUS_OF_BLOCK = {
    "git_inactive": "git_inactive",
    "already_merged": "already_merged",
    "no_worktree": "no_worktree",
    "git_busy": "active",
}


def cancel_group_status(group_id: str) -> str:
    """``active`` | ``already_merged`` | ``no_worktree`` | ``git_inactive``."""
    gate = _cancel_prelock_gate(group_id)
    reason = gate["blocked_reason"]
    if not reason:
        return "active"
    return _PREVIEW_STATUS_OF_BLOCK.get(reason, "active")


def open_cancel_session(group_id: str, target_shas: Sequence[str], *, owned_dirt=None) -> dict:
    """Evaluate the earlier implementation G2~G11 and, if all pass, hold the Group's G lock.

    Returns ``{"ok": True, "session": {...}}`` or
    ``{"ok": False, "blocked_reason": <the plan code>, "block_sub": <the earlier implementation detail>}``.

    The gate ORDER is the part that carries meaning, and it is the same order the
    preview reads (observed group state) so the dialog never promises something the
    press of the button then refuses:

    * ``already_merged`` is checked BEFORE ``worktree_registered`` — cleanup unregisters
      a merged slot's worktree, so the other order would report every merged group as
      ``no_worktree`` and the screen would lose its one useful sentence ("use [Rewind
      merge]").
    * the lock is taken BEFORE the disk is read — "clean" decided outside the lock is
      already stale by the time the first revert lands.

    The caller MUST call :func:`close_cancel_session` in a ``finally``; the re-arm that
    follows a rewind takes the same lock and it is not re-entrant (③).

    K11: the forward restore opens this SAME session, deliberately un-renamed. Every
    gate above applies to a reapply word for word — a merged group, a missing worktree, a
    busy lock and a dirty tree block putting source back for exactly the reasons they block
    taking it away — and G11 keeps its meaning because the restore passes the CANCEL
    commits as ``target_shas``: "are the commits I am about to peel off still in this tree".

    ``owned_dirt`` (a callable taking the worktree path, judged under G) lets
    G10 through only for a dirty tree its caller proves to be the uncommitted state of its
    own interrupted step — the Graph Time Machine's resume. None (every other caller) keeps
    G10 as it is.
    """
    from flowgate.delivery.gate.merge import review as _gs
    def block(reason: str, sub: str) -> dict:
        return {"ok": False, "blocked_reason": reason, "block_sub": sub, "session": None}

    gate = _cancel_prelock_gate(group_id)                                 # G2~G7
    if gate["blocked_reason"]:
        return block(gate["blocked_reason"], gate["block_sub"])
    project_id, cfg, state = gate["project_id"], gate["cfg"], gate["state"]

    holder = f"cancel:{uuid.uuid4()}"
    lock = _acquire_group_lock(project_id, group_id, "time_machine")         # G8 (0666 D 3.10)
    if lock is None:
        return block("git_busy", "lock_timeout")
    try:
        try:
            if _gs.get_branch_merge_group_claim(group_id) is not None:
                raise _CancelGateFailed("git_busy", "branch_merge_claim_active")
        except _CancelGateFailed:
            raise
        except Exception as exc:
            raise _CancelGateFailed("git_busy", "branch_merge_claim_query_failed") from exc
        project_name = _gs._project_name(project_id)
        wt_path = _gs.src_root(project_name, state["branch"]) if project_name else None
        if wt_path is None or not wt_path.is_dir():                       # G9
            raise _CancelGateFailed("no_worktree", "worktree_missing")
        if _gs.cancel_blocking_dirty(wt_path) and not (                       # G10
                owned_dirt is not None and owned_dirt(wt_path)):
            raise _CancelGateFailed("dirty_worktree", "dirty_worktree")
        if not _commits_present(wt_path, target_shas):                    # G11
            raise _CancelGateFailed("no_worktree", "commits_absent")
    except _CancelGateFailed as gate:
        _release_group_lock(lock)
        return block(gate.reason, gate.sub)
    except Exception:
        # A gate that blew up must not leave the lock behind — the re-arm right after
        # this would then wait five seconds and fail silently.
        _release_group_lock(lock)
        raise
    return {
        "ok": True, "blocked_reason": None, "block_sub": None,
        "session": {
            "project_id": project_id, "group_id": group_id, "holder": holder,
            "group_lock": lock,
            "wt_path": wt_path, "author_env": _author_env_from_cfg(cfg),
        },
    }


def open_terminal_reopen_session(group_id: str) -> dict:
    """Lock and check a terminal reopen before it can re-provision a worktree.

    The ordinary cancel gate returns ``already_merged`` before G8--G10 because a
    merged slot may legitimately be unregistered. Terminal reopen does not reset or
    revert, but its following re-arm can recreate the slot; therefore any existing
    worktree must still be checked under the Group's G so unrelated edits cannot
    be overwritten. A missing terminal worktree is valid and needs no cleanliness
    check.

    unit 7d: G (time_machine), like the cancel session. The re-arm no longer
    provisions inside the workflow transaction: it only checks C1 there, and the
    worktree_provision job is registered under this G after the commit and runs once
    the session is closed (``finish_terminal_reopen``). A worktree_cleanup job still
    working on the slot refuses the reopen: it would go on emptying the tree the
    reopen hands back.
    """
    from flowgate.delivery.gate.merge import review as _gs
    def block(reason: str, sub: str) -> dict:
        return {"ok": False, "blocked_reason": reason, "block_sub": sub, "session": None}

    gate = _cancel_prelock_gate(group_id)
    if gate["blocked_reason"] != "already_merged":
        return block(gate["blocked_reason"] or "git_inactive", gate["block_sub"] or "terminal_status_changed")
    project_id, cfg, state = gate["project_id"], gate["cfg"], gate["state"]
    holder = f"terminal-reopen:{uuid.uuid4()}"
    lock = _acquire_group_lock(project_id, group_id, "time_machine")
    if lock is None:
        return block("git_busy", "lock_timeout")
    try:
        if _slot_cleanup_in_flight(group_id):
            raise _CancelGateFailed("git_busy", "slot_cleanup_in_flight")
        project_name = _gs._project_name(project_id)
        wt_path = _gs.src_root(project_name, state["branch"]) if project_name else None
        if wt_path is not None and wt_path.is_dir() and _gs.cancel_blocking_dirty(wt_path):
            raise _CancelGateFailed("dirty_worktree", "dirty_worktree")
    except _CancelGateFailed as gate_error:
        _release_group_lock(lock)
        return block(gate_error.reason, gate_error.sub)
    except Exception:
        _release_group_lock(lock)
        raise
    return {
        "ok": True, "blocked_reason": None, "block_sub": None,
        "session": {
            "project_id": project_id, "group_id": group_id, "holder": holder,
            "group_lock": lock,
            "wt_path": wt_path, "author_env": _author_env_from_cfg(cfg),
        },
    }


def _slot_cleanup_in_flight(group_id: str) -> bool:
    """A non-terminal worktree_cleanup job of the Group (unit 7a); unreadable = yes."""
    from flowgate.infra.db import operation_job
    from flowgate.infra.db import request_cache
    try:
        request_cache.invalidate()
        return bool(operation_job.active_jobs_of_group(group_id, "worktree_cleanup"))
    except Exception:
        _log.warning("cleanup job probe failed for %s", group_id, exc_info=True)
        return True


class _CancelGateFailed(Exception):
    """Internal: a post-lock gate refused. Carries the pair the caller reports."""

    def __init__(self, reason: str, sub: str) -> None:
        super().__init__(f"{reason}:{sub}")
        self.reason = reason
        self.sub = sub


def close_cancel_session(session: Optional[dict]) -> None:
    """Release a cancel or terminal reopen session (Group G). Idempotent: a terminal
    reopen closes its session early to let the provision job take G (unit 7d)."""
    if not session or session.get("closed"):
        return
    session["closed"] = True
    if session.get("group_lock") is not None:
        _release_group_lock(session["group_lock"])
