"""TTL and orphan judgement of open merge sessions: the session TTLs, the auto-abort of an abandoned
conflict session and the recovery-evidence guard every orphan close goes through.

Split out of ``cleanup.py``. ``cleanup`` re-exports these names lazily (module ``__getattr__``), so
importing them from ``flowgate.delivery.gate.merge.cleanup`` keeps working without an import cycle.
This module never imports ``cleanup``.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Optional

from flowgate.delivery.gate.publish import approval_intent
from flowgate.infra.git.locks import manager as locks
from flowgate.delivery.gate.merge.finalize import target as merge_target
from flowgate.infra.git.locks import orphan_guard
from flowgate.infra.git import preserve
from flowgate.delivery.gate.merge import session_claim
from flowgate.delivery.gate.publish.branch_merge import session_lock, session_unlock
from flowgate.infra.git.credentials import GitServiceError

_log = logging.getLogger("flowgate.delivery.gate.merge.cleanup")

# ── Git tangle prevention ──
# A conflict wait no longer holds the project lock; abandoned sessions are
# reclaimed by a sweep so one stalled merge can never silently disable every
# later group's git management (0203 root cause).
MERGE_SESSION_TTL_HOURS = 24   # quiet-for-this-long conflict → auto-abort
# a session waiting for its human review that holds the base checkout is
# kept while it is being looked at (opening the review touches it) but never longer than
# this from its creation: every other group's base work is blocked by it meanwhile.
REVIEW_PENDING_MAX_HOURS = 72

SWEEP_INTERVAL_MIN = 30        # auto-recovery sweep period


def _ttl_expired(last: Optional[str], hours: float = MERGE_SESSION_TTL_HOURS) -> bool:
    """Whether an activity timestamp is older than ``hours`` (MERGE_SESSION_TTL_HOURS)."""
    if not last:
        return False   # unknown activity → never auto-abort on this basis
    try:
        from datetime import datetime, timedelta, timezone

        dt = datetime.fromisoformat(last)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return datetime.now(timezone.utc) - dt >= timedelta(hours=hours)
    except Exception:
        return False


def _review_pending_ttl_expired(session: dict) -> bool:
    """the TTL of a session that is resolved and waiting for its review.

    Resolve → leave → come back and review is the normal flow now, so a review wait is
    not abandonment by itself. One that holds the base checkout keeps the ordinary
    activity TTL — real operations only (a resolution submit, a review conversation
    turn); opening the review screen is not activity (the earlier change the earlier implementation
    task 4(c)) — under a hard cap from creation, so ``guard_base_free`` never blocks other groups without bound. [보류]
    (hold) stays the explicit way to park longer.

    a session on a managed non-base target workspace is not harmless to
    others — it owns that target's workspace, and every other finalize or branch merge
    into the same target is refused ``merge_target_busy`` until it is approved or
    aborted. It still gets no time-based expiry here: a person's pending review is
    never deleted because it is old. Instead the refusal names it (merge id, owner,
    source, state, route — ``merge_target._blocker_details``) so the person who is
    blocked can find it and finish or abort it, and an attempt that is really dead
    (``PHASE_INTERRUPTED``) is reclaimed at plan time (``recover_interrupted_claim``).
    """
    if not merge_target.holds_base_checkout(session):
        # Not base-gate held; it may well block its own target — see above.
        return False
    if _ttl_expired(session.get("touched_at") or session.get("created_at")):
        return True
    return _ttl_expired(session.get("created_at"), REVIEW_PENDING_MAX_HOURS)


def _session_ttl_expired(session: dict, review_state: Optional[str]) -> bool:
    """The sweep's TTL of a group merge/review session with MERGE_HEAD on disk: a resolved
    session waiting for its review has its own TTL (activity, capped from creation for a
    base-holding one); every other conflict session has the activity TTL. The TTL is judged once on the sweep's fresh row and once more on the row
    re-read under the TTL lock (``_auto_abort_session``)."""
    from flowgate.delivery.gate.merge import review as _gs
    if review_state in _gs.REVIEW_PENDING_STATES:
        return _review_pending_ttl_expired(session)
    return _ttl_expired(session.get("touched_at") or session.get("created_at"))


def _discard_abandoned_attempt(merge_id: int, reason: str) -> None:
    """what an [abort] already does, done for a sweep close too: the parked
    final-approval intent and any rerere checkpoint die with the attempt, so a later
    re-approval starts over cleanly instead of failing ``final_approval_retry_mismatch``.
    Best-effort: the session is already closed and a cleanup failure must not reopen it."""
    from flowgate.delivery.gate.merge import review as _gs
    try:
        _gs.db_git.invalidate_resolution_checkpoint_for_merge(merge_id)
    except Exception:
        _log.warning("sweep: checkpoint invalidation failed for merge %s", merge_id, exc_info=True)
    try:
        approval_intent.discard_intent(merge_id, reason=reason)
    except Exception:
        _log.warning("sweep: intent discard failed for merge %s", merge_id, exc_info=True)


def _emit_auto_aborted(project_id: str, group_id: str, merge_id: int, reason: str) -> None:
    from flowgate.delivery.gate.merge import review as _gs
    state = _gs.db_git.get_state(group_id) or {}
    _gs._emit("git_merge_auto_aborted", project_id, group_id, {
        "project": project_id, "group_id": group_id, "merge_id": merge_id,
        "reason": reason, "branch": state.get("branch"), "branch_preserved": True,
    })


def _close_orphan(session: dict, project_id: str) -> None:
    """A session whose base checkout has no MERGE_HEAD — the merge is gone from
    disk (manual cleanup / crash). Close it and return the group to 'waiting'
    (0205 L §2.5). branch_preserved: the work branch is untouched."""
    from flowgate.delivery.gate.merge import review as _gs
    merge_id = int(session["merge_id"])
    group_id = session["group_id"]
    # an attempt records the outcome and releases only its own
    # workspace (owner match, §9.3); a legacy row is closed exactly as before.
    # A workspace owned by someone else leaves the row open as well (§9.1).
    if not merge_target.close_session_attempt(
        session, merge_target.ATTEMPT_INTERRUPTED, error={"code": "orphan_recovered"},
    ):
        return
    _discard_abandoned_attempt(merge_id, "orphan_recovered")
    _gs._set_status(group_id, "waiting")
    _emit_auto_aborted(project_id, group_id, merge_id, "orphan_recovered")


def _auto_abort_session(
    session: dict, project_id: str, base_root: Path, reason: str
) -> None:
    """Reclaim an abandoned conflict session: git merge --abort (work branch
    preserved), close it, return the group to 'waiting' (0205 L §2.5).

    Takes the session's workspace domain, no wait (0669 unit 9b); if it is busy the
    sweep simply retries next cycle.
    If merge --abort fails (e.g. it collides with unrelated local base changes)
    the session is LEFT intact — a forced reset is never issued, protecting a base
    checkout that has other groups' work mixed in (the exact 0203 accident).

    the row is re-read under the lock and judged on that fresh copy — a
    closed row or a ``reconciling``/``applying``/``completed`` one is left alone, an
    existing recovery hold is kept. A session that carries recovery evidence (a
    human-approved resolution: the earlier implementation hand-back resolver stage, a clean ``re_review``
    hand-back or its rejection) is parked in ``recovery_hold`` (trigger ``sweep_ttl``)
    without ``merge --abort``, intent discard or a ``waiting`` transition. Only a session
    without evidence keeps the old abort, after the claim fence.

    The TTL itself is judged again on the fresh row — a person
    who opened the conflict list or the review after the sweep read the row (activity bump)
    makes this a no-op; the review wait keeps its cap from creation. A failed read of the
    evidence (the preservation refs, MERGE_HEAD) aborts nothing either."""
    from flowgate.delivery.gate.merge import review as _gs
    merge_id = int(session["merge_id"])
    group_id = session["group_id"]
    try:
        lock_ctx, held = session_lock(session, project_id, holder_kind="sweep", mode=locks.NO_WAIT)
    except GitServiceError:
        return   # another git op in progress — try again next cycle
    try:
        fresh = _gs.db_git.get_session(merge_id)
        if fresh is None or fresh.get("status") != "open":
            return
        context = _gs.db_git.session_context(fresh)
        if context.get("review_state") in orphan_guard.DELEGATE_STATES:
            return
        if isinstance(context.get(orphan_guard.HOLD_KEY), dict):
            session_claim.note(merge_id, "hold_kept")
            return
        if reason == "ttl_expired" and not _session_ttl_expired(fresh, context.get("review_state")):
            # Activity after the sweep's read (the person is back): nothing to reclaim.
            session_claim.note(merge_id, "ttl_not_expired")
            _log.info("sweep: merge %s is active again under the TTL lock — left as it is", merge_id)
            return
        # base_root is the attempt's pinned target root (the managed
        # workspace for a non-base target) — see merge_session_sweep. Ownership is
        # re-read under the sweep lock BEFORE merge --abort (§9.1/§9.3).
        if merge_target.session_workspace_ownership(fresh) != merge_target.OWN_OWNED:
            _log.warning(
                "sweep: merge %s target workspace is not its own — left intact", merge_id,
            )
            return
        facts = _orphan_facts(fresh, context, root=base_root)
        if facts.unobserved:
            # "No evidence" was not observed (a read failed): neither hold nor abort.
            session_claim.note(merge_id, "unobserved")
            _log.warning("sweep: merge %s TTL judgement deferred — unreadable %s", merge_id,
                         list(facts.unobserved))
            return
        if facts.evidence:
            if not session_claim.check(merge_id, "ttl_hold"):
                return
            _record_hold(fresh, project_id, context, facts, orphan_guard.TRIGGER_SWEEP_TTL)
            return
        if not session_claim.check(merge_id, "ttl_abort"):
            return
        session = fresh
        if _gs._merge_in_progress(base_root):
            # the common abort (index stat refresh first).
            proc = _gs._abort_merge(base_root, merge_id=merge_id, reason="sweep_abort")
            if proc.returncode != 0:
                _log.warning(
                    "sweep merge --abort failed for %s (%s) — left intact",
                    group_id, proc.reason,
                )
                # Still never force-reset (L §5): the session is marked "Cleanup failed" with
                # git's reason so an administrator can see it and force-clean it.
                _gs._record_abort_failure(merge_id, "sweep_abort", proc)
                return
        # owner-matched workspace release for an attempt; legacy close unchanged
        merge_target.close_session_attempt(
            session, merge_target.ATTEMPT_ABORTED, error={"code": reason},
        )
        _discard_abandoned_attempt(merge_id, reason)
        _gs._set_status(group_id, "waiting")
        _emit_auto_aborted(project_id, group_id, merge_id, reason)
        session_claim.note(merge_id, "aborted")
    finally:
        session_unlock(lock_ctx, held)


# ── orphan judgement with the recovery-evidence guard ──────────────

def _observe_merge_head(root: Path) -> Optional[bool]:
    """MERGE_HEAD present (True), absent (False) or not observable (None), read-only.

    The shared base checkout (a ``.git`` directory) keeps ``_merge_in_progress``'s file
    check; a linked managed worktree asks git, where exit 1 is "absent" and anything else
    (a timeout, 128) is "not observed" — never read as absent."""
    from flowgate.delivery.gate.merge import review as _gs
    try:
        git_path = Path(root) / ".git"
        if git_path.is_dir():
            return bool(_gs._merge_in_progress(Path(root)))
        if git_path.is_file():
            proc = _gs._run_git(["rev-parse", "-q", "--verify", "MERGE_HEAD"], cwd=Path(root))
            if proc.returncode == 0:
                return True
            if proc.returncode == 1:
                return False
    except Exception:
        _log.warning("orphan guard: MERGE_HEAD read failed in %s", root, exc_info=True)
    return None


def _orphan_facts(fresh: dict, context: dict, *, root: Optional[Path] = None) -> orphan_guard.Facts:
    """The disk facts of §3.5 step 4, read-only, re-read under the caller's session lock:
    the session's merge root, MERGE_HEAD, ``HEAD``, a tracked-file status, this merge's
    preservation refs and ``preserve.verify_preserved``. A missing root contributes no
    disk evidence (the context evidence alone decides).

    A successful empty ref listing and a failed one are not the
    same fact. A failed (non-zero exit, timeout, exception) ``for-each-ref`` or MERGE_HEAD
    read (``_observe_merge_head`` over ``_merge_in_progress`` / ``rev-parse``) is named in
    ``Facts.unobserved``; the verdict is then ``unobserved`` and nothing is closed,
    discarded, aborted or written. HEAD (``_rev_parse``) / status / verify failures only
    fail resume conditions (they never lead to a close)."""
    from flowgate.delivery.gate.merge import review as _gs
    merge_id = int(fresh["merge_id"])
    if root is None:
        root, _is_base = merge_target.session_merge_root(fresh)
    exists = bool(root is not None and Path(root).exists())
    merge_head = False
    head = None
    clean = False
    disk_refs: list[str] = []
    verified = False
    unobserved: list[str] = []
    if exists:
        root = Path(root)
        observed = _observe_merge_head(root)
        if observed is None:
            unobserved.append(orphan_guard.OBS_MERGE_HEAD)
        merge_head = bool(observed)
        try:
            head = _gs._rev_parse(root, "HEAD")
        except Exception:
            head = None
        try:
            status = _gs._run_git(["status", "--porcelain", "--untracked-files=no"], cwd=root)
            clean = status.returncode == 0 and not (status.stdout or "").strip()
        except Exception:
            clean = False
        try:
            refs = _gs._run_git(["for-each-ref", "--format=%(refname)",
                                 preserve.preserve_ref_namespace()], cwd=root)
        except Exception:
            refs = None
        if refs is not None and refs.returncode == 0:
            disk_refs = orphan_guard.preserve_refs_of(merge_id, (refs.stdout or "").splitlines())
        else:
            unobserved.append(orphan_guard.OBS_PRESERVE_REFS)
        try:
            verified = bool(preserve.verify_preserved(root, context).get("ok"))
        except Exception:
            verified = False
    evidence = orphan_guard.recovery_evidence(context, preserve_refs_on_disk=disk_refs)
    return orphan_guard.Facts(
        context=context, evidence=tuple(evidence), merge_head_present=merge_head,
        base_root_exists=exists, head_sha=head, worktree_clean=clean,
        preserve_verified=verified,
        hold_present=isinstance(context.get(orphan_guard.HOLD_KEY), dict),
        unobserved=tuple(unobserved),
    )


def _record_hold(fresh: dict, project_id: str, context: dict, facts: orphan_guard.Facts,
                 trigger: str, missing: tuple = ()) -> None:
    """§3.3: write ``recovery_hold`` once. Nothing else in the row changes (review state,
    merge commit, intent, preservation fields, session ``open``, group status) and no Git
    command runs. One event, one warning."""
    from flowgate.delivery.gate.merge import review as _gs
    merge_id = int(fresh["merge_id"])
    record = orphan_guard.hold_record(facts, trigger=trigger, at=_gs.now_iso(),
                                      instance_id=_gs.current_instance_id())
    if missing:
        record["resume_missing"] = list(missing)
    context[orphan_guard.HOLD_KEY] = record
    _gs.db_git.set_session_context(merge_id, context)
    session_claim.note(merge_id, "hold")
    _log.warning(
        "merge session %s parked in recovery hold (%s): evidence=%s observed=%s",
        merge_id, trigger, record["evidence"], record["observed"],
    )
    try:
        _gs._emit("git_merge_recovery_hold", project_id, fresh.get("group_id"), {
            "project": project_id, "group_id": fresh.get("group_id"), "merge_id": merge_id,
            "trigger": trigger, "evidence": record["evidence"],
        })
    except Exception:
        _log.warning("recovery hold event failed for merge %s", merge_id, exc_info=True)


def _judge_orphan(session: dict, project_id: str, *, at_boot: bool, trigger: str) -> Optional[str]:
    """§3.5: the only road to ``_close_orphan``. The caller already holds the session
    claim; without it nothing happens. Under ``session_lock`` (sweep, no wait — busy is
    retried next cycle) the row is re-read and the disk facts are read again; the verdict
    of ``orphan_guard.orphan_verdict`` is then performed after the claim fence. A resume
    is written under the lock and the earlier implementation reconcile is run right after the unlock, still
    under the same (re-entered) claim. Returns the verdict, or None when nothing was
    judged (no claim, busy lock, closed row, failed fence)."""
    from flowgate.delivery.gate.merge import review as _gs
    merge_id = int(session["merge_id"])
    if session_claim.current(merge_id) is None:
        _log.warning("orphan judgement without a session claim for merge %s — skipped", merge_id)
        return None
    try:
        lock_ctx, held = session_lock(session, project_id, holder_kind="sweep", mode=locks.NO_WAIT)
    except GitServiceError:
        return None   # another git op in progress — try again next cycle
    resume = False
    try:
        fresh = _gs.db_git.get_session(merge_id)
        if fresh is None or fresh.get("status") != "open":
            return None
        context = _gs.db_git.session_context(fresh)
        # Verdict lines 2 and 3 on the fresh row before any disk read: both are no-ops.
        if context.get("review_state") in orphan_guard.DELEGATE_STATES:
            session_claim.note(merge_id, "delegated")
            return orphan_guard.DELEGATE
        if isinstance(context.get(orphan_guard.HOLD_KEY), dict):
            session_claim.note(merge_id, "hold_kept")
            return orphan_guard.HOLD_KEEP
        facts = _orphan_facts(fresh, context)
        verdict = orphan_guard.orphan_verdict(facts)
        action = verdict.action
        if action == orphan_guard.CLOSE_ORPHAN:
            if not session_claim.check(merge_id, "close_orphan"):
                return None
            _gs._close_orphan(fresh, project_id)
            session_claim.note(merge_id, "closed_orphan")
        elif action == orphan_guard.HOLD:
            if not session_claim.check(merge_id, "hold"):
                return None
            _record_hold(fresh, project_id, context, facts, trigger, verdict.missing)
        elif action == orphan_guard.RESUME_RECONCILE:
            if not session_claim.check(merge_id, "resume"):
                return None
            orphan_guard.apply_resume(context, evidence=list(facts.evidence), at=_gs.now_iso(),
                                      instance_id=_gs.current_instance_id())
            _gs.db_git.set_session_context(merge_id, context)
            session_claim.note(merge_id, "resumed")
            _log.warning(
                "merge session %s resumed into reconcile (%s, at_boot=%s): evidence=%s",
                merge_id, trigger, at_boot, list(facts.evidence),
            )
            resume = True
        elif action == orphan_guard.UNOBSERVED:
            # A failed read is not "no evidence": nothing is closed or written (next cycle).
            session_claim.note(merge_id, "unobserved")
            _log.warning("merge session %s: orphan judgement deferred (%s) — unreadable %s",
                         merge_id, trigger, list(verdict.missing))
        else:   # not_orphan / delegate / hold_keep: nothing to write
            session_claim.note(merge_id, action)
    finally:
        session_unlock(lock_ctx, held)
    if resume:
        # owns every later decision and Git step; nothing is pushed or reset here.
        _gs.reconcile_push_session(merge_id, trigger="orphan_resume")
    return action
