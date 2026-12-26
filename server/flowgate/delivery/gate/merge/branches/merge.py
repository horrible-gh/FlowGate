"""Ordinary Branch Manager merge as a persistent attempt.

Until 0630 an ordinary branch merge (Branch Manager: local source → local target) that hit a
conflict collected the paths, ran ``git merge --abort``, deleted its managed workspace and
answered ``409 branch_merge_conflict``. By the time anybody — a person or the AI resolver —
could have looked at the conflict, the MERGE_HEAD, the index and the workspace were gone.

This module is the attempt lifecycle that keeps it alive instead. It deliberately builds
nothing new on the resolve or review side:

* the attempt is a ``git_merge_session`` row of kind/owner ``branch_merge`` (migration 123) —
  owned by the project, never by an invented group;
* the conflict lives in the existing managed target workspace (``merge_target``), pinned by
  the same target record and owner marker a group finalize attempt uses;
* conflict listing, EOL-only separation, partial/complete resolve, side-drop/supersede
  checks, candidate freeze, review, approve/reject/re-review, stale/CAS and reconciliation
  are the existing ``conflict``/``git_service`` functions, reached with ``project_id``
  instead of ``group_id``;
* the AI resolver is the existing ``resolve_conflict`` run. The user opens the
  ``GitConflictResolverDialog``, selects a Provider, and clicks ``[Invoke AI]`` to start it;
  the server never auto-starts the resolver. ``auto_authority`` is always False:
  the resolved candidate always stops at ``resolved_pending_review`` for a person.

Only what genuinely differs for a group-less merge lives here: opening/closing the attempt,
the conflict response, the explicit AI-invoke path (``/ai-resolve``), abort, recovery, and the final
publish (local target ref and the ``push`` choice frozen when the attempt started).
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Callable, Optional
from datetime import datetime, timezone
import threading

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store, now_iso

from flowgate.delivery.gate.merge.finalize import target as merge_target
from flowgate.infra.git.credentials import GitServiceError

# Code that moved to the module below is imported back, so every name keeps being
# importable from this module. It imports nothing that imports this module.
from flowgate.delivery.gate.merge.branches.merge_attempt import (  # noqa: F401 (re-exported)
    BRANCH_MERGE_KEY, AI_KEY, EVENTS_KEY, _EVENTS_MAX, AI_NOT_STARTED, AI_STARTING, AI_RUNNING,
    AI_START_FAILED, AI_FINISHED, AI_CANCELLED, UI_STARTING, UI_CONFLICT, UI_AI_RESOLVING,
    UI_CONFLICT_REMAINING, UI_RESOLVED_PENDING_REVIEW, UI_RE_REVIEW, UI_APPLYING, UI_RECONCILING,
    UI_COMPLETED, UI_FAILED, UI_ABORTED, UI_INTERRUPTED, EV_STARTED, EV_CONFLICT, EV_AI_STARTED,
    EV_AI_START_FAILED, EV_RESOLVED, EV_REVIEW_PENDING, EV_REVIEW_REJECTED, EV_COMPLETED, EV_ABORTED,
    EV_FAILED, _gs, is_branch_merge, get_branch_merge_group_claim, get_session_of_project, merge_route_prefix,
    info, _update, record_event, open_attempt, mark_conflict, complete_clean, fail_in_progress,
    _ai_run_status, resolver_type, ui_state, attempt_view, get_attempt, list_attempts, conflict_response,
)

_log = logging.getLogger(__name__)
_tok = tables.tokens.c


# ── AI resolver — explicit invoke only (auto-start removed) ────────

def resolve_provider(project_id: str, requested: Optional[str], session: Optional[dict] = None) -> Optional[str]:
    """Provider priority: 1) the Branch Merge request's explicit provider, 2) a
    conflict-resolution-specific setting, 3) ``None`` — the existing project/runtime
    selection policy inside ``ai_invoke.start_run`` decides.

    FlowGate has no conflict-resolution-specific provider setting today (grep: no such
    key in system/project settings), so tier 2 reads the one the attempt itself recorded
    when it started and otherwise falls through to tier 3."""
    if requested:
        return requested
    stored = info(session).get("provider_id") if session else None
    return stored or None


_resolver_start_locks: dict[tuple[str, int], threading.Lock] = {}
_resolver_start_locks_meta = threading.Lock()


def _attempt_start_lock(project_id: str, merge_id: int) -> threading.Lock:
    key = (str(project_id), int(merge_id))
    with _resolver_start_locks_meta:
        lock = _resolver_start_locks.get(key)
        if lock is None:
            lock = threading.Lock()
            _resolver_start_locks[key] = lock
        return lock


def start_resolver(
    project_id: str, merge_id: int, *,
    start_run: Callable[[Optional[str], list[str]], Optional[str]],
    provider_id: Optional[str] = None, messages: Optional[list[str]] = None,
    trigger: str = "manual",
) -> dict:
    """Start (or re-start) the existing ``resolve_conflict`` AI run for this attempt.

    The process-local lock is a same-process debounce only.  The authoritative
    ``not_started/retryable -> starting`` ownership transition is a DB CAS on the raw
    session context, so two server processes cannot both call the resolver starter.
    """
    with _attempt_start_lock(project_id, merge_id):
        gs = _gs()
        provider: Optional[str] = None
        ai: dict = {}
        session: Optional[dict] = None

        # An unrelated context writer (for example an audit append) may beat this request
        # without owning the resolver. Re-read a few times; a real competing resolver
        # becomes STARTING/RUNNING and returns already_running on the next iteration.
        for _cas_round in range(4):
            session = get_session_of_project(project_id, merge_id, open_only=True)
            context = gs.db_git.session_context(session)
            if context.get("review_state"):
                raise GitServiceError(
                    409, "review_in_progress",
                    "this merge already reached review; use the review screen",
                )

            ai = dict(context.get(AI_KEY) or {})
            run_id = ai.get("run_id")
            is_live = False
            if ai.get("status") == AI_STARTING:
                if run_id:
                    is_live = (_ai_run_status(run_id) == AI_RUNNING)
                else:
                    req_at = ai.get("requested_at")
                    if req_at:
                        try:
                            dt = datetime.fromisoformat(str(req_at).replace("Z", "+00:00"))
                            now = datetime.now(timezone.utc)
                            is_live = (now - dt).total_seconds() < 60
                        except Exception:
                            is_live = True
                    else:
                        is_live = True
            elif ai.get("status") == AI_RUNNING:
                is_live = (_ai_run_status(run_id) == AI_RUNNING)

            if is_live:
                return {"ok": True, "result": {
                    "status": "already_running", "run_id": run_id,
                    "attempt": attempt_view(session),
                }}

            provider = resolve_provider(project_id, provider_id, session)
            candidate_ai = dict(ai)
            candidate_ai.update({
                "status": AI_STARTING,
                "provider_id": provider,
                "error": None,
                "trigger": trigger,
                "requested_at": now_iso(),
            })
            candidate_context = dict(context)
            candidate_context[AI_KEY] = candidate_ai
            expected_raw = session.get("context")
            if gs.db_git.cas_session_context(
                merge_id, expected_raw, candidate_context
            ):
                ai = candidate_ai
                break
        else:
            raise GitServiceError(
                409,
                "branch_merge_resolver_state_changed",
                "resolver state changed concurrently; retry the explicit AI invocation",
                {"merge_id": merge_id},
            )

        try:
            run_id = start_run(provider, list(messages or []))
        except Exception as exc:  # noqa: BLE001
            # Production ai_invoke.start_run opens its handoff gate only on success;
            # post-thread startup failures abort that gate before raising, so no worker
            # can become a live resolver after this failure transition.
            code, message = _start_failure(exc)
            ai.update({
                "status": AI_START_FAILED,
                "error": {"code": code, "message": message},
                "run_id": None,
            })
            _update(merge_id, **{AI_KEY: ai})
            record_event(merge_id, EV_AI_START_FAILED, provider=provider, error=code)
            return {"ok": True, "result": {
                "status": AI_START_FAILED,
                "error": {"code": code, "message": message},
                "attempt": attempt_view(gs.db_git.get_session(merge_id)),
            }}

        if not run_id:
            ai.update({
                "status": AI_START_FAILED,
                "error": {"code": "run_not_started", "message": "no AI run was started"},
            })
            _update(merge_id, **{AI_KEY: ai})
            record_event(
                merge_id, EV_AI_START_FAILED,
                provider=provider, error="run_not_started",
            )
        else:
            ai.update({"status": AI_RUNNING, "run_id": run_id, "started_at": now_iso()})
            _update(merge_id, **{AI_KEY: ai})
            record_event(
                merge_id, EV_AI_STARTED,
                provider=provider, resolver_run_id=run_id,
            )

        return {"ok": True, "result": {
            "status": ai["status"],
            "run_id": ai.get("run_id"),
            "error": ai.get("error"),
            "attempt": attempt_view(gs.db_git.get_session(merge_id)),
        }}


def _start_failure(exc: Exception) -> tuple[str, str]:
    try:
        detail = exc.detail
    except AttributeError:
        detail = None
    if isinstance(detail, dict):
        return str(detail.get("code") or "ai_start_failed"), str(detail.get("message") or detail)
    if isinstance(exc, GitServiceError):
        return exc.code, exc.message
    try:
        code = exc.code
    except AttributeError:
        code = None
    return str(code or "ai_start_failed"), str(detail or exc) or exc.__class__.__name__


def settle_new_conflict(
    project_id: str, merge_id: int, *,
    start_run: Optional[Callable[[Optional[str], list[str]], Optional[str]]] = None,
    provider_id: Optional[str] = None,
) -> dict:
    """What happens right after the Branch Merge endpoint reports a conflict.

    * Every conflict was line-ending noise (EOL separation already staged them): nothing
      is left for a resolver, so the candidate is frozen straight into review (§13 — never
      committed on the spot). This is the only automatic step.
    * Otherwise the attempt stays open in ``conflict`` state. The AI resolver is NOT
      started automatically. The user opens ``GitConflictResolverDialog``, selects a
      Provider, and clicks ``[Invoke AI]`` (``/ai-resolve``) to start it.

    ``start_run`` and ``provider_id`` are accepted for call-site compatibility but are
    intentionally ignored for the non-EOL-only path.
    """
    gs = _gs()
    get_session_of_project(project_id, merge_id, open_only=True)
    if not gs.db_git.remaining_conflicts(merge_id):
        try:
            gs.resolve_conflicts(None, merge_id, [], True, project_id=project_id)
        except GitServiceError as exc:
            _log.warning("branch merge %s: eol-only freeze failed (%s)", merge_id, exc.code)
    return attempt_view(gs.db_git.get_session(merge_id))


def note_resolution_submitted(session: dict, resolver_run_id: Optional[str]) -> None:
    """Remember who resolved (``ai`` when a worker token's run submitted, ``human``
    otherwise) so the screen never says "the AI resolved it" for a manual resolution."""
    gs = _gs()
    merge_id = int(session["merge_id"])
    context = gs.db_git.session_context(gs.db_git.get_session(merge_id))
    kinds = set(context.get("resolver_kinds") or [])
    kinds.add("ai" if resolver_run_id else "human")
    context["resolver_kinds"] = sorted(kinds)
    gs.db_git.set_session_context(merge_id, context)


def note_review_pending(session: dict) -> None:
    """Every conflict is resolved and the candidate is frozen: the resolver's part is over.

    a ``running``/``starting`` AI status is settled to ``finished`` in the
    stored context right here, instead of staying ``running`` and being corrected at read
    time by ``attempt_view`` — the persisted record now says what really happened."""
    gs = _gs()
    merge_id = int(session["merge_id"])
    context = gs.db_git.session_context(gs.db_git.get_session(merge_id))
    ai = dict(context.get(AI_KEY) or {})
    if ai.get("status") in (AI_RUNNING, AI_STARTING):
        ai.update({"status": AI_FINISHED, "finished_at": now_iso()})
        context = _update(merge_id, **{AI_KEY: ai})
    fields = {"resolver_run_id": context.get("resolver_run_id"),
              "provider": context.get("resolver_provider"),
              "resolver_type": resolver_type(context)}
    record_event(session, EV_RESOLVED, **fields)
    record_event(session, EV_REVIEW_PENDING, **fields)


def note_review_rejected(session: dict, run_id: Optional[str]) -> None:
    gs = _gs()
    merge_id = int(session["merge_id"])
    context = gs.db_git.session_context(gs.db_git.get_session(merge_id))
    context["resolver_kinds"] = []
    ai = dict(context.get(AI_KEY) or {})
    if run_id:
        ai.update({"status": AI_RUNNING, "run_id": run_id, "started_at": now_iso(),
                   "trigger": "review_rejected", "error": None})
    context[AI_KEY] = ai
    gs.db_git.set_session_context(merge_id, context)
    record_event(merge_id, EV_REVIEW_REJECTED, resolver_run_id=run_id)


# ── Approval (called from git_service.approve_merge_review) ──────────────────

def approval_precheck(session: dict, context: dict, target: merge_target.MergeTargetContext) -> None:
    """Stale target/source guard before the frozen candidate is committed.

    Runs under the project lock the approval holds. The workspace HEAD itself is checked
    by ``_live_candidate_matches_snapshot``; this adds the two refs that live OUTSIDE the
    workspace: the local target branch (a detached base target can be moved by another
    finalize while the review waits) and the source branch the merge was started from."""
    gs = _gs()
    base_root = gs._base_root_of(target.project_id)
    bm = context.get(BRANCH_MERGE_KEY) or {}
    baseline = context.get("resolver_baseline") or {}
    if base_root is None:
        raise GitServiceError(409, "invalid_state", "base checkout is not available")
    target_now = gs._rev_parse(base_root, f"refs/heads/{target.target_branch}")
    # An attached (non-base) workspace IS the target branch, so its ref must still be the
    # candidate's base head. A detached base target is compared with the local ref as it
    # stood when the merge started (the workspace may have fast-forwarded to origin first).
    expected_target = (
        baseline.get("local_target_head") if bm.get("target_is_base")
        else (context.get("base_head") or baseline.get("base_head"))
    )
    if expected_target and target_now != expected_target:
        raise GitServiceError(
            409, "stale_target",
            f"target branch '{target.target_branch}' moved since this merge started; "
            "abort and merge again",
            {"target_branch": target.target_branch, "expected": expected_target,
             "observed": target_now},
        )
    source = bm.get("source_branch")
    source_expected = baseline.get("source_head")
    if source and source_expected:
        source_now = gs._rev_parse(base_root, f"refs/heads/{source}")
        if source_now != source_expected:
            raise GitServiceError(
                409, "stale_source",
                f"source branch '{source}' moved since this merge started; "
                "abort and merge again",
                {"source_branch": source, "expected": source_expected, "observed": source_now},
            )
    if bm.get("target_is_base"):
        # The approved commit is applied to the shared base checkout by fast-forward, so
        # that checkout must be exactly where the merge started and hold no local edits.
        if gs._rev_parse(base_root, "HEAD") != target_now or gs._dirty(base_root, include_untracked=False):
            raise GitServiceError(
                409, "branch_merge_target_dirty",
                "the base checkout has local changes or is not on the target head",
            )


def commit_subject(context: dict, target_branch: str) -> str:
    source = (context.get(BRANCH_MERGE_KEY) or {}).get("source_branch") or "source"
    return f"Merge branch '{source}' into {target_branch}"


def publish_reviewed(
    merge_id: int, session: dict, project_id: str, root: Path, cfg: dict,
    target_branch: str, context: dict,
) -> dict:
    """Apply an approved, committed candidate per the push choice frozen at start (§17).

    push=False → the local target ref only; the remote is never contacted.
    push=True  → a conditional push (``--force-with-lease`` on the expected remote head)
                 of exactly this commit; a moved remote goes through the existing
                 rejection → re-review path, an unknown outcome through reconciliation.
    A base target also fast-forwards the shared base checkout to the commit (the
    approval precheck proved it clean and at the merge's starting head)."""
    gs = _gs()
    bm = context.get(BRANCH_MERGE_KEY) or {}
    push = bool(bm.get("push"))
    commit = context.get("merge_commit")
    if push:
        # pin the approved resolution commit before any remote contact
        # (origin sync, secret load, push). push=False never contacts the remote and
        # creates no preservation ref.
        preserve_failed = gs._preserve_gate(merge_id, context, root, project_id=project_id)
        if preserve_failed is not None:
            return preserve_failed
        expected = context.get("expected_remote_head") or ""
        lease = f"refs/heads/{target_branch}:{expected}" if expected else f"refs/heads/{target_branch}:"
        gs.ensure_origin_matches_config(root, (cfg.get("repo_url") or "").strip())
        secret = gs._load_secret_for(cfg) or ""
        proc = gs._run_session_git(
            merge_id, context, "push", "reviewed_publish",
            ["push", f"--force-with-lease={lease}", "origin", f"HEAD:refs/heads/{target_branch}"],
            cwd=root, timeout=gs.GIT_NET_TIMEOUT_SEC,
            username=cfg.get("username"), secret=secret,
        )
        if proc.returncode != 0:
            stderr_l = (proc.stderr or "").lower()
            if proc.returncode == -1 or "timeout" in stderr_l or "could not resolve host" in stderr_l:
                return gs._enter_reconciling(
                    merge_id, context, "push_remote_unknown", proc, schedule_retry=True,
                    expected_remote_head=expected, secret=secret,
                )
            if ("stale info" in stderr_l or "rejected" in stderr_l or "fetch first" in stderr_l
                    or "non-fast-forward" in stderr_l):
                # reset only while the preservation ref is verified.
                preserve_failed = gs._preserve_reset_gate(merge_id, context, root)
                if preserve_failed is not None:
                    return preserve_failed
                gs._run_session_git(merge_id, context, "reset", "push_rejected",
                                    ["reset", "--hard", "ORIG_HEAD"], cwd=root, timeout=gs.GIT_LOCAL_TIMEOUT_SEC)
                return gs._refreeze_for_re_review(
                    None, merge_id, root, target_branch, context, "push_rejected",
                )
            return gs._enter_reconciling(
                merge_id, context, "push_remote_unknown", proc, schedule_retry=True,
                expected_remote_head=expected, secret=secret,
            )
    local_applied = _apply_local_target(project_id, bm, root, commit, required=not push,
                                        merge_id=merge_id, context=context)
    if local_applied is False:
        context["review_state"] = gs.REVIEW_STATE_RECONCILING
        context["reconciliation_kind"] = "target_apply_failed"
        context["last_error"] = {"code": "target_apply_failed"}
        gs.db_git.set_session_context(merge_id, context)
        return {"ok": True, "result": {
            "status": "reconciling", "review_state": gs.REVIEW_STATE_RECONCILING,
            "reconciliation_kind": "target_apply_failed",
        }}
    return complete_reviewed(merge_id, context, pushed=push)


def _apply_local_target(project_id: str, bm: dict, root: Path, commit: Optional[str],
                        *, required: bool, merge_id: Optional[int] = None,
                        context: Optional[dict] = None) -> Optional[bool]:
    """Make the local target ref point at the approved commit.

    An attached (non-base) workspace already advanced it with the commit itself. A base
    target's commit sits on a detached HEAD: fast-forward the shared base checkout to it,
    which moves ``refs/heads/<base>`` and its working tree together. ``required`` is True
    for push=False (the local ref IS the result); with push=True the remote already has it
    and a skipped sync is logged, not failed."""
    gs = _gs()
    if not bm.get("target_is_base"):
        return True
    base_root = gs._base_root_of(project_id)
    if base_root is None or not commit:
        return False if required else None
    args = ["merge", "--ff-only", commit]
    proc = (gs._run_session_git(merge_id, context, "merge", "apply_local_target", args,
                               cwd=base_root, timeout=gs.GIT_LOCAL_TIMEOUT_SEC)
            if merge_id is not None else
            gs._run_git(args, cwd=base_root, timeout=gs.GIT_LOCAL_TIMEOUT_SEC))
    if proc.returncode == 0:
        return True
    _log.warning("branch merge: base checkout could not fast-forward to %s: %s",
                 commit, gs._last_line(proc.stderr))
    return False if required else None


def complete_reviewed(merge_id: int, context: dict, *, pushed: bool) -> dict:
    """The approved merge is really done: record it, close the attempt, drop the workspace."""
    gs = _gs()
    context["review_state"] = gs.REVIEW_STATE_COMPLETED
    context["apply_phase"] = "completed"
    gs.db_git.set_session_context(merge_id, context)
    merge_commit = context.get("merge_commit") or ""
    short = merge_commit[:7] or None
    target = merge_target.resolve_merge_id_target(merge_id)
    merge_target.close_attempt(merge_id, merge_target.ATTEMPT_COMPLETED, result={
        "merge_commit": merge_commit or None, "pushed": pushed, "local_applied": True,
    })
    if target is not None and target.managed_workspace:
        merge_target.release_workspace(target)
    record_event(merge_id, EV_COMPLETED, merge_commit=merge_commit or None, pushed=pushed,
                 resolver_run_id=context.get("resolver_run_id"),
                 provider=context.get("resolver_provider"))
    return {"ok": True, "result": {
        "status": "merged", "review_state": gs.REVIEW_STATE_COMPLETED,
        "merge_commit": short, "pushed": pushed,
    }}


def finish_completed_review(session: dict) -> None:
    """Recovery: review reached ``completed`` but the row is still open (died mid-finish)."""
    gs = _gs()
    context = gs.db_git.session_context(session)
    pushed = bool((context.get(BRANCH_MERGE_KEY) or {}).get("push"))
    complete_reviewed(int(session["merge_id"]), context, pushed=pushed)


def finish_landed_merge(session: dict, ctx: merge_target.MergeTargetContext,
                        merge_commit: Optional[str], *, pushed: bool) -> None:
    """Recovery of an in-progress attempt whose clean merge landed before the crash.

    A base target merges on a DETACHED workspace HEAD, so "the commit landed" there is not
    yet the local base ref. push=False is applied now (the same fast-forward the clean path
    ends with); if that cannot happen the attempt is recorded interrupted — never completed
    over a result that exists nowhere but in a workspace about to be released."""
    gs = _gs()
    assert ctx.merge_id is not None
    bm = info(session)
    local_applied: Optional[bool] = True
    if bm.get("target_is_base"):
        full = gs._rev_parse(ctx.root, "HEAD") if ctx.root is not None else None
        local_applied = _apply_local_target(ctx.project_id, bm, ctx.root, full, required=not pushed,
                                            merge_id=ctx.merge_id)
        if local_applied is False:
            merge_target.close_attempt(ctx.merge_id, merge_target.ATTEMPT_INTERRUPTED, error={
                "code": "landed_merge_not_applied", "merge_commit": merge_commit,
            })
            merge_target.release_workspace(ctx)
            record_event(ctx.merge_id, EV_FAILED, error="landed_merge_not_applied")
            return
    merge_target.close_attempt(ctx.merge_id, merge_target.ATTEMPT_COMPLETED, result={
        "merge_commit": merge_commit, "pushed": pushed, "recovered": True,
        "local_applied": bool(local_applied),
    })
    if ctx.managed_workspace:
        merge_target.release_workspace(ctx)
    record_event(ctx.merge_id, EV_COMPLETED, merge_commit=merge_commit, pushed=pushed, recovered=True)


# ── Abort ────────────────────────────────────────────────────────

def abort(project_id: str, merge_id: int) -> dict:
    """User abort: undo the merge in its own workspace, close the attempt as aborted,
    revoke the resolver's tokens, stop its run and release the workspace.

    The target ref never moved (nothing is committed before approval), so there is
    nothing to restore there. An attempt already committing/reconciling is refused —
    its commit may exist and only reconciliation may settle it."""
    gs = _gs()
    session = get_session_of_project(project_id, merge_id, open_only=True)
    context = gs.db_git.session_context(session)
    if context.get("review_state") in (gs.REVIEW_STATE_APPLYING, gs.REVIEW_STATE_RECONCILING):
        raise GitServiceError(
            409, "branch_merge_applying",
            "this merge is being applied or reconciled and cannot be aborted now",
        )
    target = merge_target.resolve_session_target(session)
    merge_target.raise_if_not_workspace_owner(target)
    # unit 8a: the attempt's target domain (G / W / B), not the project mutex.
    from flowgate.delivery.gate.publish import branch_merge as branch_merge_publish
    from flowgate.infra.git.locks import manager as locks
    lock_ctx, lock_key = branch_merge_publish.attempt_lock(target)
    try:
        if target.root is not None and target.root.exists() and gs._merge_in_progress(target.root):
            proc = gs._abort_merge(target.root, merge_id=merge_id, reason="branch_merge_abort")
            if proc.returncode != 0:
                gs._record_abort_failure(merge_id, "user_abort", proc)
                raise GitServiceError(
                    500, "branch_merge_abort_failed", "Git could not abort the merge",
                    details={"reason": proc.reason, "returncode": proc.returncode,
                             "merge_id": merge_id},
                    params={"reason": proc.reason},
                    diagnostic=proc.reason,
                )
        merge_target.close_attempt(merge_id, merge_target.ATTEMPT_ABORTED, error={"code": "user_abort"})
        cleaned = merge_target.release_workspace(target) if target.managed_workspace else False
    finally:
        if lock_ctx.find_held(lock_key) is not None:
            locks.release(lock_ctx, lock_key)
    _stop_resolver(merge_id, context)
    record_event(merge_id, EV_ABORTED)
    return {"ok": True, "result": {
        "status": "aborted", "merge_id": merge_id, "workspace_cleaned": bool(cleaned),
        "attempt": attempt_view(gs.db_git.get_session(merge_id)),
    }}


def _stop_resolver(merge_id: int, context: dict) -> None:
    """Revoke every still-usable resolve token of this merge and cancel its live run."""
    ai = context.get(AI_KEY) or {}
    run_ids = {ai.get("run_id"), context.get("pending_conversation_run_id")} - {None}
    try:
        from flowgate.ai.invoke import service as ai_invoke_service
        for run_id in run_ids:
            try:
                ai_invoke_service.cancel_run(run_id)
            except Exception:
                pass
    except Exception:
        _log.warning("branch merge %s: resolver run cancel failed", merge_id, exc_info=True)
    try:
        from flowgate.account.identity.tokens import service as token_service
        rows = get_store()._fetch_all(
            sa.select(_tok.token_id)
            .where(_tok.merge_id == int(merge_id), _tok.action_scope == "resolve_conflict",
                   _tok.revoked_at.is_(None), _tok.consumed_at.is_(None))
        )
        for row in rows:
            try:
                token_service.revoke(row["token_id"], reason="branch_merge_aborted")
            except Exception:
                pass
    except Exception:
        _log.warning("branch merge %s: resolve token revoke failed", merge_id, exc_info=True)
    try:
        ai = dict(ai)
        if ai.get("status") in (AI_RUNNING, AI_STARTING):
            ai["status"] = AI_CANCELLED
            _update(merge_id, **{AI_KEY: ai})
    except Exception:
        pass


# ── Recovery / sweep ─────────────────────────────────────────────

RECOVERABLE_UI_STATES = (UI_CONFLICT, UI_CONFLICT_REMAINING, UI_AI_RESOLVING,
                         UI_RESOLVED_PENDING_REVIEW, UI_RE_REVIEW)


def _mark_interrupted(session: dict, reason: str, *, observed: Optional[dict] = None) -> None:
    """Park an open attempt whose on-disk state no longer matches its record. The row stays
    OPEN — never read as success, never silently deleted — so the screen offers abort."""
    merge_id = int(session["merge_id"])
    _update(merge_id, attempt_recovery={
        "status": "interrupted", "reason": reason, "observed": observed or {}, "at": now_iso(),
    })
    record_event(merge_id, EV_FAILED, error=reason)


def verify_open_attempt(session: dict, *, at_boot: bool = False) -> str:
    """Compare an open branch_merge attempt with its workspace (restart/sweep).

    Returns ``ok`` (conflict/review state matches the workspace), ``settled`` (closed or
    reconciled here), ``interrupted`` (left open, flagged for abort/retry), or ``skip``."""
    gs = _gs()
    merge_id = int(session["merge_id"])
    context = gs.db_git.session_context(session)
    review_state = context.get("review_state")
    if review_state == gs.REVIEW_STATE_COMPLETED:
        finish_completed_review(session)
        return "settled"
    if review_state in (gs.REVIEW_STATE_APPLYING, gs.REVIEW_STATE_RECONCILING):
        # At boot the startup scan's own reconcile pass settles these right after this.
        if review_state == gs.REVIEW_STATE_RECONCILING and not at_boot:
            try:
                gs.reconcile_push_session(merge_id, trigger="periodic")
            except Exception:
                _log.warning("branch merge %s reconciliation failed", merge_id, exc_info=True)
        return "skip"
    phase = merge_target.attempt_phase(session, at_boot=at_boot)
    if phase == merge_target.PHASE_IN_PROGRESS:
        return "skip"
    if phase == merge_target.PHASE_INTERRUPTED:
        outcome = merge_target.recover_interrupted_attempt(
            session, "interrupted_by_restart" if at_boot else "interrupted",
        )
        return "settled" if outcome else "interrupted"
    target = merge_target.resolve_session_target(session)
    ownership = merge_target.workspace_ownership(target)
    if ownership != merge_target.OWN_OWNED:
        _mark_interrupted(session, "workspace_owner_mismatch", observed={"ownership": ownership})
        return "interrupted"
    root = target.root
    if root is None or not root.exists():
        _mark_interrupted(session, "workspace_missing")
        return "interrupted"
    if not gs._merge_in_progress(root):
        _mark_interrupted(session, "merge_head_missing")
        return "interrupted"
    baseline = context.get("resolver_baseline") or {}
    observed_merge_head = gs._rev_parse(root, "MERGE_HEAD")
    if baseline.get("merge_head") and observed_merge_head != baseline.get("merge_head"):
        _mark_interrupted(session, "merge_head_mismatch",
                          observed={"merge_head": observed_merge_head})
        return "interrupted"
    if review_state is None:
        # a reconcile hand-off (``merge_ref``) stored its rows as the
        # real paths, so they are compared with the same NUL-separated query; a CLEAN
        # hand-off rejected back to the resolver has nothing unmerged by construction.
        handed_off = bool(baseline.get("merge_ref"))
        unmerged = set(gs._unmerged_paths_exact(root) if handed_off else gs._unmerged_paths(root))
        remaining = set(gs.db_git.remaining_conflicts(merge_id))
        if handed_off and baseline.get("clean") is True:
            consistent = not unmerged
        else:
            consistent = remaining.issubset(unmerged)
        if not consistent:
            _mark_interrupted(session, "conflict_files_mismatch",
                              observed={"unmerged": sorted(unmerged)})
            return "interrupted"
    if context.get("attempt_recovery"):
        _update(merge_id, attempt_recovery=None)
    return "ok"


def sweep_open_attempts(*, at_boot: bool = False) -> None:
    """Startup/periodic pass over every open branch_merge attempt. Never a TTL delete: a
    conflict waiting for an AI or a person is not abandoned just because it is quiet."""
    gs = _gs()
    try:
        sessions = gs.db_git.list_open_sessions()
    except Exception:
        return
    for session in sessions:
        if not is_branch_merge(session):
            continue
        try:
            verify_open_attempt(session, at_boot=at_boot)
        except Exception:
            _log.warning("branch merge %s recovery failed", session.get("merge_id"), exc_info=True)
