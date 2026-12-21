"""Stale-session cleanup and startup recovery.

Extracted from git_service.py (Appendix A).

The TTL and orphan judgement lives in ``cleanup_orphan.py``; the periodic sweep and the startup recovery
live in ``cleanup_sweep.py``. Their names are re-exported here lazily (see the end of this module).
"""
from __future__ import annotations

import importlib
import logging

from flowgate.workspace.terminal.repository import terminal_cleanup_snapshots as db_terminal_cleanup

# approval_intent, merge_target, orphan_guard, preserve and session_claim are used by the split-out modules
# only. They stay imported here so that loading this module loads the same modules as before the split.
from flowgate.delivery.gate.publish import approval_intent  # noqa: F401
from flowgate.infra.git.locks import manager as locks
from flowgate.delivery.gate.merge.finalize import target as merge_target  # noqa: F401
from flowgate.infra.git.locks import orphan_guard  # noqa: F401
from flowgate.infra.git import preserve  # noqa: F401
from flowgate.delivery.gate.merge import session_claim  # noqa: F401
from flowgate.delivery.gate.publish.branch_merge import session_lock, session_unlock
from flowgate.infra.git.credentials import GitServiceError
from flowgate.infra.git.worktree.service import _abort_disposed_merge_session, _slot_lock, _slot_unlock

_log = logging.getLogger(__name__)


# ── Post-finalize slot cleanup ─────────────
# Before 0182 nothing ever removed a finalized group's leftovers: the worktree
# directory (a full source copy per group), the local work branch ref, and the
# ledger row accumulated forever (delete_config intentionally leaves worktrees
# alone, the plan — that guard is about CONFIG deletion and stays). Cleanup
# now runs best-effort right after a finalize reaches merged/pushed, plus a
# manual backlog sweep for everything that piled up before this landed.


def cleanup_disposed_group(project_id: str, group_id: str) -> dict:
    """Tear down a DISPOSED group's git leftovers (worktree dir + local work branch
    + ledger registration). Called right after dispose_group succeeds.

    dispose_group itself never touches git, so without this the discarded group's
    entire source-tree worktree copy, its unmerged local branch, and its ledger row
    all survived — the ledger row also kept the group in the §2 status dropdown as
    an unselectable ghost. Disposal has ALREADY succeeded when we run, so a git
    failure must never surface as an error: everything here is best-effort and
    swallowed. No-op when git integration is off or the group holds no slot."""
    from flowgate.delivery.gate.merge import review as _gs
    try:
        cfg = _gs.db_git.get_config(project_id)
        if cfg is None or not cfg.get("enabled"):
            return {"ok": True, "cleaned": False, "reason": "git_disabled"}
        state = _gs.db_git.get_state(group_id)
        if state is None or not state.get("worktree_registered"):
            return {"ok": True, "cleaned": False, "reason": "no_slot"}
        try:
            if _gs.get_branch_merge_group_claim(group_id) is not None:
                return {"ok": False, "cleaned": False, "reason": "branch_merge_claim_active"}
        except Exception:
            return {"ok": False, "cleaned": False, "reason": "branch_merge_claim_query_failed"}
        if not _gs.git_available():
            return {"ok": True, "cleaned": False, "reason": "git_unavailable"}
        # A conflict/merging slot still has an open session: abort it first, under the
        # session's workspace domain (0669 unit 9b; before, it ran with no lock at all).
        project_name = _gs._project_name(project_id)
        if project_name and (state.get("status") or "none") in ("conflict", "merging"):
            base_branch = (cfg.get("base_branch") or "main").strip() or "main"
            session = _gs.db_git.get_open_session_by_group(group_id)
            if session is not None:
                try:
                    s_ctx, s_held = session_lock(session, project_id, holder_kind="dispose")
                except GitServiceError as exc:
                    return {"ok": False, "cleaned": False, "reason": "git_busy",
                            "lock": exc.details}
                try:
                    _abort_disposed_merge_session(
                        project_id, group_id, _gs.src_root(project_name, base_branch))
                finally:
                    session_unlock(s_ctx, s_held)
        # unit 7b: a worktree_cleanup job (reason disposed), tried once here. A
        # queued job is finished by the Runner; only "no job" falls back to the mutex.
        from flowgate.infra.git.worktree.cleanup import clean_disposed
        job = clean_disposed(project_id, group_id)
        if job is not None:
            status = job.get("status")
            if status == "succeeded":
                return {"ok": True, "cleaned": True}
            if status in ("failed", "cancelled", "recovery_required"):
                return {"ok": False, "cleaned": False,
                        "reason": job.get("last_error_code") or status, "job_id": job["job_id"]}
            return {"ok": True, "cleaned": False, "reason": "queued", "job_id": job["job_id"]}
        # unit 9b: no job — the Group's G (+R: a merged slot's origin leftover is
        # retro-deleted) instead of the project mutex.
        lock_ctx, held, refused = _slot_lock(project_id, group_id, publish=True)
        if held is None:
            return {"ok": False, "cleaned": False, "reason": "git_busy", "lock": refused}
        try:
            cleaned = _gs._cleanup_group_slot(project_id, group_id)
        finally:
            _slot_unlock(lock_ctx, held)
        # The slot just left the ledger; nudge clients to re-fetch the group
        # dropdown (the explorer subscribes to git_pending_changed → reload slots).
        if cleaned:
            _gs._emit_pending_changed(project_id, group_id, "none")
        return {"ok": True, "cleaned": cleaned}
    except Exception:
        _log.warning("disposed group cleanup failed for %s", group_id, exc_info=True)
        return {"ok": False, "cleaned": False, "reason": "error"}


def cleanup_terminal_slots(project_id: str) -> dict:
    """POST …/projects/{id}/git/cleanup — backlog sweep of every registered
    slot already finalized (merged/pushed) OR belonging to a disposed group.
    Covers groups finalized/discarded before the per-finalize / per-dispose
    cleanup existed, and any slot whose immediate cleanup failed. (the earlier implementation
    adds the disposed backlog: one sweep clears every ghost slot left by a group
    that was discarded before dispose learned to touch git.)"""
    from flowgate.delivery.gate.merge import review as _gs
    _gs._require_enabled_config(project_id)
    if not _gs.git_available():
        raise GitServiceError(
            500, "git_unavailable",
            "git binary not found on server (install git in the runtime image)",
        )
    # unit 9b: each slot under its own Group's G (+R), no wait, instead of one
    # project mutex for the whole sweep. A busy Group stays pending (``git_busy``).
    cleaned: list[str] = []
    failed: list[str] = []
    pending: list[dict] = []
    for row in _gs.db_git.list_states_of_project(project_id):
        gid = row["group_id"]
        terminal = (row.get("status") or "none") in _gs.CLEANUP_STATUSES
        if not terminal and not _gs._is_group_disposed(gid):
            continue
        lock_ctx, held, refused = _slot_lock(project_id, gid, publish=True, mode=locks.NO_WAIT)
        if held is None:
            pending.append({"group_id": gid, "reason": "git_busy",
                            "reason_code": refused.get("reason_code")})
            continue
        try:
            # An open TR revert/reapply conflict owns files in this worktree. Cleanup
            # must not destroy the session; it remains a separately actionable row.
            if _gs.tr_conflict_session(gid) is not None:
                pending.append({"group_id": gid, "reason": "revert_conflict"})
                continue
            try:
                if _gs.get_branch_merge_group_claim(gid) is not None:
                    pending.append({"group_id": gid, "reason": "branch_merge_claim_active"})
                    continue
            except Exception:
                pending.append({"group_id": gid, "reason": "branch_merge_claim_query_failed"})
                continue
            if _gs._cleanup_group_slot(project_id, gid):
                cleaned.append(gid)
            else:
                failed.append(gid)
                pending.append({"group_id": gid, "reason": "teardown_failed"})
        finally:
            _slot_unlock(lock_ctx, held)
    status = "ok" if not failed else ("partial" if cleaned else "failed")
    snapshot = db_terminal_cleanup.put(project_id, status, len(cleaned), pending)
    return {"ok": True, "result": {"cleaned": cleaned, "failed": failed},
            "terminal_cleanup": snapshot}


# ── names that moved to modules importing what this one imports ─────────────────────
#
# ``cleanup_orphan`` and ``cleanup_sweep`` import modules that are on an import-time cycle with this one,
# so importing them here would add them to that cycle. ``cleanup.<name>`` and
# ``from ...cleanup import <name>`` load them on first use instead (module ``__getattr__``, PEP 562).
# A name is looked up again on every access and never copied into this module.
_LAZY_EXPORTS = {
    "cleanup_orphan": (
        "MERGE_SESSION_TTL_HOURS", "REVIEW_PENDING_MAX_HOURS", "SWEEP_INTERVAL_MIN", "_ttl_expired",
        "_review_pending_ttl_expired", "_session_ttl_expired", "_discard_abandoned_attempt", "_emit_auto_aborted",
        "_close_orphan", "_auto_abort_session", "_observe_merge_head", "_orphan_facts", "_record_hold",
        "_judge_orphan",
    ),
    "cleanup_sweep": (
        "_sweep_tr_session", "_sweep_group_update_session", "merge_session_sweep", "_sweep_group_merge_session",
        "_recover_interrupted", "recover_interrupted_claim", "_finish_completed_review", "_start_sweep_daemon",
        "_open_sessions_after", "_startup_group_session", "startup_recovery",
    ),
}
_LAZY_OWNER = {name: module for module, names in _LAZY_EXPORTS.items() for name in names}


def __getattr__(name: str):
    module = _LAZY_OWNER.get(name)
    if module is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    return getattr(importlib.import_module(f"{__package__}.{module}"), name)
