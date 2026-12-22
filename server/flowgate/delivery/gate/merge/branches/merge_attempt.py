"""Branch merge attempt records: the session context keys, UI states and event names, session
access, the attempt lifecycle writes (open, conflict, clean completion, failure) and the
attempt view the routes answer with.

Split out of ``merge.py``, which imports every name here back, so
``flowgate.delivery.gate.merge.branches.merge`` still exports them. This module must not
import ``merge`` (that would add an import cycle).
"""
from __future__ import annotations

import logging
from dataclasses import replace
from typing import Optional

from flowgate.infra.db.connection import now_iso

from flowgate.delivery.gate.merge.finalize import target as merge_target
from flowgate.infra.git.credentials import GitServiceError

# The logger of ``merge.py``, where this code lived: log records keep their logger name.
_log = logging.getLogger("flowgate.delivery.gate.merge.branches.merge")

# Context keys (git_merge_session.context JSON).
BRANCH_MERGE_KEY = "branch_merge"
AI_KEY = "ai"
EVENTS_KEY = "attempt_events"
_EVENTS_MAX = 50

# AI resolver bookkeeping (context["ai"]["status"]).
AI_NOT_STARTED = "not_started"
AI_STARTING = "starting"
AI_RUNNING = "running"
AI_START_FAILED = "start_failed"
AI_FINISHED = "finished"
AI_CANCELLED = "cancelled"

# The server-authoritative attempt state the Git UIs render. Derived — never
# stored — from the session row, its attempt_state/review_state and the AI run.
UI_STARTING = "starting"
UI_CONFLICT = "conflict"
UI_AI_RESOLVING = "ai_resolving"
UI_CONFLICT_REMAINING = "conflict_remaining"
UI_RESOLVED_PENDING_REVIEW = "resolved_pending_review"
UI_RE_REVIEW = "re_review"
UI_APPLYING = "applying"
UI_RECONCILING = "reconciling"
UI_COMPLETED = "completed"
UI_FAILED = "failed"
UI_ABORTED = "aborted"
UI_INTERRUPTED = "interrupted"

# Event names. SSE through the existing git `_emit`, and the same entries are
# appended to the attempt's own context so the record survives the broadcast.
EV_STARTED = "git_branch_merge_started"
EV_CONFLICT = "git_branch_merge_conflict"
EV_AI_STARTED = "git_branch_merge_ai_started"
EV_AI_START_FAILED = "git_branch_merge_ai_start_failed"
EV_RESOLVED = "git_branch_merge_resolved"
EV_REVIEW_PENDING = "git_branch_merge_review_pending"
EV_REVIEW_REJECTED = "git_branch_merge_review_rejected"
EV_COMPLETED = "git_branch_merge_completed"
EV_ABORTED = "git_branch_merge_aborted"
EV_FAILED = "git_branch_merge_failed"


def _gs():
    from flowgate.delivery.gate.merge import review as git_service
    return git_service


# ── Session access ───────────────────────────────────────────────────────────

def is_branch_merge(session: Optional[dict]) -> bool:
    return _gs().db_git.is_branch_merge_session(session)


def get_branch_merge_group_claim(group_id: str) -> Optional[dict]:
    """Return claim details if `group_id` is claimed by an open branch_merge attempt."""
    if not group_id:
        return None
    gs = _gs()
    try:
        sessions = gs.db_git.list_open_sessions()
        for session in sessions:
            if not is_branch_merge(session):
                continue
            if session.get("status") != "open":
                continue
            ctx = gs.db_git.session_context(session)
            target_rec = ctx.get(merge_target.TARGET_RECORD_KEY) or {}
            bm = ctx.get(BRANCH_MERGE_KEY) or {}
            claimed_group = target_rec.get("target_group_id") or bm.get("target_group_id")
            if claimed_group == group_id:
                attempt_state = ctx.get(merge_target.ATTEMPT_STATE_KEY)
                review_state = ctx.get("review_state")
                if attempt_state in (
                    merge_target.ATTEMPT_COMPLETED,
                    merge_target.ATTEMPT_ABORTED,
                    merge_target.ATTEMPT_FAILED,
                ) or review_state == gs.REVIEW_STATE_COMPLETED:
                    continue
                return {
                    "merge_id": session.get("merge_id"),
                    "project_id": gs.db_git.session_project_id(session),
                    "group_id": group_id,
                    "target_branch": target_rec.get("branch") or bm.get("target_branch"),
                    "source_branch": bm.get("source_branch"),
                    "attempt_state": attempt_state,
                }
    except GitServiceError:
        raise
    except Exception as exc:
        raise GitServiceError(
            500,
            "branch_merge_claim_query_failed",
            f"failed to query branch merge claim for group '{group_id}': {exc}",
            details={"group_id": group_id, "error": str(exc)},
        ) from exc
    return None


def get_session_of_project(project_id: str, merge_id: int, *, open_only: bool = False) -> dict:
    """The branch_merge session ``merge_id`` owned by ``project_id``, or 404."""
    session = _gs().db_git.get_session(int(merge_id))
    if (
        session is None or not is_branch_merge(session)
        or _gs().db_git.session_project_id(session) != project_id
        or (open_only and session.get("status") != "open")
    ):
        raise GitServiceError(404, "not_found", f"branch merge {merge_id} not found")
    return session


def merge_route_prefix(session: dict) -> str:
    """The API path (below ``/api/v1``) that addresses this session's conflict/review
    routes: project-scoped for a branch merge, group-scoped otherwise."""
    merge_id = int(session["merge_id"])
    if is_branch_merge(session):
        return f"/projects/{_gs().db_git.session_project_id(session)}/git/merge/{merge_id}"
    return f"/groups/{session.get('group_id')}/git/merge/{merge_id}"


def info(session: Optional[dict]) -> dict:
    return dict(_gs().db_git.session_context(session).get(BRANCH_MERGE_KEY) or {})


def _update(merge_id: int, **values) -> dict:
    db_git = _gs().db_git
    context = db_git.session_context(db_git.get_session(merge_id))
    context.update(values)
    db_git.set_session_context(merge_id, context)
    return context


def record_event(session_or_id, event_type: str, **fields) -> None:
    """Append one audit entry to the attempt and broadcast it. Best-effort: an event
    must never break the operation it describes. Credentials are never passed here."""
    gs = _gs()
    try:
        merge_id = int(session_or_id["merge_id"] if isinstance(session_or_id, dict) else session_or_id)
        session = gs.db_git.get_session(merge_id)
        if session is None:
            return
        context = gs.db_git.session_context(session)
        bm = context.get(BRANCH_MERGE_KEY) or {}
        project_id = gs.db_git.session_project_id(session)
        payload = {
            "project": project_id, "merge_id": merge_id,
            "source_branch": bm.get("source_branch"), "target_branch": bm.get("target_branch"),
            "push": bm.get("push"),
            **{k: v for k, v in fields.items() if v is not None},
        }
        events = list(context.get(EVENTS_KEY) or [])
        events.append({"type": event_type, "at": now_iso(), **payload})
        context[EVENTS_KEY] = events[-_EVENTS_MAX:]
        gs.db_git.set_session_context(merge_id, context)
        gs._emit(event_type, project_id, None, payload)
    except Exception:
        _log.warning("branch merge event %s could not be recorded", event_type, exc_info=True)


# ── Attempt lifecycle (called by branches.run_merge inside the branch_merge_publish job) ─

def open_attempt(
    ctx: merge_target.MergeTargetContext, *, source_branch: str, push: bool,
    base_branch: str, target_is_base: bool, requested_by: Optional[str] = None,
    provider_id: Optional[str] = None, source_kind: str = "branch",
    source_group_id: Optional[str] = None,
) -> merge_target.MergeTargetContext:
    """Write the attempt row BEFORE ``git merge`` runs and return the pinned ctx.

    The target record is the one ``merge_target`` already understands (branch, workspace,
    owner, lock holder, remote expectation, push) plus the source branch. ``push`` is frozen
    here and is the value every later step obeys — review, AI or UI cannot change it.
    """
    gs = _gs()
    base_root = gs._base_root_of(ctx.project_id)
    remote_expectation = (
        gs._rev_parse(base_root, f"refs/remotes/origin/{ctx.target_branch}")
        if base_root is not None and (base_root / ".git").exists() else None
    )
    started_at = now_iso()
    action = "merge" if push else "merge_only"
    record = {
        "version": 1,
        "branch": ctx.target_branch,
        "base_branch": base_branch,
        # The conflict never lives in the shared base checkout, even for the project base:
        # a base target merges in a DETACHED managed workspace (Git refuses a second
        # checkout of the base branch) and is applied to the local ref only on approval.
        "is_project_base": False,
        "target_is_base": bool(target_is_base),
        "detached": bool(target_is_base),
        "workspace_key": ctx.workspace_key,
        "owner": ctx.owner,
        "lock_holder": ctx.lock_holder,
        "started_at": started_at,
        "remote_expectation": remote_expectation,
        "finalize_action": action,
        "push": bool(push),
        "source_branch": source_branch,
        "source_kind": source_kind,
        "source_group_id": source_group_id,
        "target_kind": ctx.target_kind,
        "target_group_id": ctx.target_group_id,
        "managed_workspace": ctx.managed_workspace,
    }
    context = {
        merge_target.TARGET_BRANCH_KEY: ctx.target_branch,
        merge_target.TARGET_RECORD_KEY: record,
        merge_target.ATTEMPT_STATE_KEY: merge_target.ATTEMPT_IN_PROGRESS,
        BRANCH_MERGE_KEY: {
            "source_branch": source_branch,
            "source_kind": source_kind,
            "source_group_id": source_group_id,
            "target_branch": ctx.target_branch,
            "target_kind": ctx.target_kind,
            "target_group_id": ctx.target_group_id,
            "managed_workspace": ctx.managed_workspace,
            "push": bool(push),
            "target_is_base": bool(target_is_base),
            "requested_by": requested_by,
            "provider_id": provider_id,
        },
        # two separate switches. Starting the resolver automatically never
        # carries the authority to approve its result.
        "auto_authority": False,
        AI_KEY: {"auto_start": False, "auto_authority": False, "status": AI_NOT_STARTED},
    }
    merge_id = gs.db_git.create_branch_merge_session(
        ctx.project_id, finalize_action=action, context=context,
    )
    pinned = replace(ctx, merge_id=merge_id, started_at=started_at, legacy=False)
    record_event(merge_id, EV_STARTED)
    return pinned


def mark_conflict(
    ctx: merge_target.MergeTargetContext, files: list[str], *,
    source_head: Optional[str], target_head: Optional[str], merge_head: Optional[str],
    expected_remote_head: Optional[str], local_target_head: Optional[str] = None,
) -> dict:
    """Turn the in-progress attempt into a durable conflict (baseline)."""
    gs = _gs()
    assert ctx.merge_id is not None
    merge_target.mark_conflict(ctx, files, {
        "review_state": None,
        "auto_authority": False,
        "resolver_baseline": {
            "base_head": target_head,
            "merge_head": merge_head,
            "expected_remote_head": expected_remote_head,
            "source_head": source_head,
            "local_target_head": local_target_head,
        },
    })
    outcome = gs.apply_eol_separation(ctx.merge_id, ctx.root)
    record_event(ctx.merge_id, EV_CONFLICT, conflict_files=list(files),
                 eol_only=list(outcome.get("eol_only") or []))
    return outcome


def complete_clean(ctx: merge_target.MergeTargetContext, *, merge_commit: Optional[str],
                   pushed: bool) -> None:
    """A clean merge: the attempt closes as completed and only its own workspace goes."""
    assert ctx.merge_id is not None
    merge_target.close_attempt(ctx.merge_id, merge_target.ATTEMPT_COMPLETED, result={
        "merge_commit": merge_commit, "pushed": pushed, "local_applied": True,
    })
    if ctx.managed_workspace:
        merge_target.release_workspace(ctx)
    record_event(ctx.merge_id, EV_COMPLETED, merge_commit=merge_commit, pushed=pushed)


def fail_in_progress(ctx: merge_target.MergeTargetContext, error: dict) -> None:
    """A precondition/mechanical failure after the row was written: failed, workspace gone.
    An attempt that already became a conflict is left untouched (merge_target.fail_attempt)."""
    if ctx.merge_id is None:
        return
    session = _gs().db_git.get_session(ctx.merge_id)
    was_in_progress = bool(session) and session.get("status") == "open" and (
        _gs().db_git.session_context(session).get(merge_target.ATTEMPT_STATE_KEY)
        == merge_target.ATTEMPT_IN_PROGRESS
    )
    merge_target.fail_attempt(ctx, error)
    if was_in_progress:
        record_event(ctx.merge_id, EV_FAILED, error=error.get("code"))


# ── Read model ───────────────────────────────────────────────────────────────

def _ai_run_status(run_id: Optional[str]) -> Optional[str]:
    """``running``/``finished``/``None`` for the resolver run, from the run registry/row."""
    if not run_id:
        return None
    try:
        from flowgate.ai.invoke.engine import diagnostics as ai_diagnostics
        detail = ai_diagnostics.get_run_detail(run_id)
    except Exception:
        return None
    status = str(detail.get("status") or "")
    if status in ("running", "starting", "cancelling", "pause_requested", "queued"):
        return AI_RUNNING
    if status:
        return AI_FINISHED
    return None


def resolver_type(context: dict) -> Optional[str]:
    """``ai`` | ``human`` | ``mixed`` from who submitted resolutions."""
    kinds = set(context.get("resolver_kinds") or [])
    if not kinds:
        return None
    if kinds == {"ai"}:
        return "ai"
    if kinds == {"human"}:
        return "human"
    return "mixed"


def ui_state(session: dict, *, live_ai: Optional[str] = None) -> str:
    gs = _gs()
    context = gs.db_git.session_context(session)
    attempt_state = context.get(merge_target.ATTEMPT_STATE_KEY)
    review_state = context.get("review_state")
    if session.get("status") != "open":
        if attempt_state == merge_target.ATTEMPT_COMPLETED or review_state == gs.REVIEW_STATE_COMPLETED:
            return UI_COMPLETED
        if attempt_state == merge_target.ATTEMPT_ABORTED:
            return UI_ABORTED
        if attempt_state == merge_target.ATTEMPT_INTERRUPTED:
            return UI_INTERRUPTED
        return UI_FAILED
    if review_state == gs.REVIEW_STATE_COMPLETED:
        return UI_COMPLETED
    if (context.get("attempt_recovery") or {}).get("status") == UI_INTERRUPTED:
        return UI_INTERRUPTED
    if review_state == gs.REVIEW_STATE_PENDING:
        return UI_RESOLVED_PENDING_REVIEW
    if review_state == gs.REVIEW_STATE_RE_REVIEW:
        return UI_RE_REVIEW
    if review_state == gs.REVIEW_STATE_APPLYING:
        return UI_APPLYING
    if review_state == gs.REVIEW_STATE_RECONCILING:
        return UI_RECONCILING
    if attempt_state == merge_target.ATTEMPT_IN_PROGRESS:
        return UI_STARTING
    ai = context.get(AI_KEY) or {}
    if ai.get("status") == AI_STARTING or (ai.get("status") == AI_RUNNING and live_ai != AI_FINISHED):
        return UI_AI_RESOLVING
    merge_id = int(session["merge_id"])
    files = gs.db_git.session_files(merge_id)
    remaining = gs.db_git.remaining_conflicts(merge_id)
    if files and len(remaining) < len(files) and remaining:
        return UI_CONFLICT_REMAINING
    if ai.get("status") in (AI_FINISHED, AI_START_FAILED, AI_CANCELLED) and remaining:
        return UI_CONFLICT_REMAINING
    return UI_CONFLICT


def attempt_view(session: dict) -> dict:
    """What the 0.1 Branch Manager and the v0.2 Git Workspace render.

    Server state only — never the AI message stream (§26). The AI run id is exposed so a
    screen can open the run's own log as a detail pane."""
    gs = _gs()
    merge_id = int(session["merge_id"])
    context = gs.db_git.session_context(session)
    bm = context.get(BRANCH_MERGE_KEY) or {}
    ai = dict(context.get(AI_KEY) or {})
    live_ai = None
    if ai.get("status") in (AI_RUNNING, AI_STARTING):
        live_ai = _ai_run_status(ai.get("run_id"))
        if live_ai == AI_FINISHED:
            ai["status"] = AI_FINISHED
    files = gs.db_git.session_files(merge_id)
    remaining = [row["path"] for row in files if not row.get("resolved")]
    result = context.get("attempt_result") or {}
    review_state = context.get("review_state")
    return {
        "merge_id": merge_id,
        "project_id": gs.db_git.session_project_id(session),
        "kind": gs.db_git.SESSION_KIND_BRANCH_MERGE,
        "owner_type": gs.db_git.OWNER_BRANCH_MERGE,
        "session_status": session.get("status"),
        "state": ui_state(session, live_ai=live_ai),
        "attempt_state": context.get(merge_target.ATTEMPT_STATE_KEY),
        "review_state": review_state,
        "source_branch": bm.get("source_branch"),
        "source_kind": bm.get("source_kind") or "branch",
        "source_group_id": bm.get("source_group_id"),
        "target_branch": bm.get("target_branch"),
        "target_kind": bm.get("target_kind") or "branch",
        "target_group_id": bm.get("target_group_id"),
        "managed_workspace": bool(bm.get("managed_workspace", True)),
        "target_is_base": bool(bm.get("target_is_base")),
        "push": bool(bm.get("push")),
        "files": [row["path"] for row in files],
        "file_count": len(files),
        "resolved_count": len(files) - len(remaining),
        "unresolved": remaining,
        "eol_only_paths": list(context.get("eol_only_paths") or []),
        "ai": {
            "auto_start": bool(ai.get("auto_start", False)),
            "auto_authority": False,
            "status": ai.get("status") or AI_NOT_STARTED,
            "run_id": ai.get("run_id"),
            "provider_id": ai.get("provider_id"),
            "error": ai.get("error"),
            "started_at": ai.get("started_at"),
        },
        "resolver_type": resolver_type(context),
        "resolver_provider": context.get("resolver_provider"),
        "resolver_run_id": context.get("resolver_run_id"),
        "review_fingerprint": context.get("review_fingerprint"),
        "merge_commit": result.get("merge_commit") or (context.get("merge_commit") or None),
        "pushed": bool(result.get("pushed")) if result else False,
        "local_applied": bool(result.get("local_applied")) if result else False,
        "remote_applied": bool(result.get("pushed")) if result else False,
        "reconciliation_kind": context.get("reconciliation_kind"),
        "last_error": context.get("last_error") or context.get("attempt_error"),
        "started_at": (context.get(merge_target.TARGET_RECORD_KEY) or {}).get("started_at"),
        "closed_at": context.get("attempt_closed_at"),
        "events": list(context.get(EVENTS_KEY) or [])[-20:],
        "routes": {"base": f"/api/v1{merge_route_prefix(session)}"},
    }


def get_attempt(project_id: str, merge_id: int) -> dict:
    session = get_session_of_project(project_id, merge_id)
    return {"ok": True, "result": attempt_view(session)}


def list_attempts(project_id: str, *, open_only: bool = True) -> dict:
    rows = _gs().db_git.list_branch_merge_sessions(project_id, open_only=open_only)
    return {"ok": True, "result": {"attempts": [attempt_view(row) for row in rows[:50]]}}


def conflict_response(ctx: merge_target.MergeTargetContext, files: list[str]) -> dict:
    """The Branch Merge endpoint's answer when the merge stopped on a conflict: a live,
    addressable attempt — not the old terminal ``branch_merge_conflict`` error."""
    session = _gs().db_git.get_session(int(ctx.merge_id))
    view = attempt_view(session)
    return {
        "ok": True,
        "status": "conflict",
        "merge_id": view["merge_id"],
        "source_branch": view["source_branch"],
        "target_branch": view["target_branch"],
        "push": view["push"],
        "pushed": False,
        "conflict_files": list(files),
        "remaining_conflicts": view["unresolved"],
        "eol_only_paths": view["eol_only_paths"],
        "workspace_cleaned": False,
        "attempt": view,
    }
