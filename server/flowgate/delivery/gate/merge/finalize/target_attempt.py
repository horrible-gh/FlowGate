"""Attempt lifecycle of a merge target: opening, closing and failing an attempt, the manual merge records
and the completed-attempt readers.

Split out of ``target.py``. ``target`` re-exports these names lazily (module ``__getattr__``), so importing them
from ``flowgate.delivery.gate.merge.finalize.target`` keeps working without an import cycle.
"""
from __future__ import annotations

import logging
from dataclasses import replace
from typing import Optional

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import now_iso
from flowgate.infra.git.credentials import GitServiceError

from flowgate.delivery.gate.merge.finalize.target import (
    ATTEMPT_COMPLETED, ATTEMPT_CONFLICT, ATTEMPT_FAILED, ATTEMPT_IN_PROGRESS, ATTEMPT_STATE_KEY,
    MERGE_INPUTS_KEY, MergeTargetContext, ORIGIN_MANUAL_MERGE, OWN_ABSENT, OWN_OWNED,
    RECOVERY_MERGE_COMMIT_KEY, ROLLED_BACK_KEY, TARGET_BRANCH_KEY, TARGET_RECORD_KEY, resolve_session_target,
    target_record,
)
from flowgate.delivery.gate.merge.finalize.target_view import invalidate_check_targets
from flowgate.delivery.gate.merge.finalize.target_workspace import release_workspace, workspace_ownership

# The logger of ``target.py``, where this code lived: log records keep their logger name.
_log = logging.getLogger("flowgate.delivery.gate.merge.finalize.target")

_dec = tables.gate_decisions.c
_eff = tables.gate_decision_effects.c


# ── Attempt lifecycle ────────────────────────────────────────────────────────

def open_attempt(
    group_id: str, target: MergeTargetContext, action: str, lock_holder: str, owner: str,
    *, origin: Optional[str] = None, recovery_merge_commit: Optional[str] = None,
) -> MergeTargetContext:
    """Write the attempt record (before any git merge work) and return the pinned context.

    ``origin`` / ``recovery_merge_commit`` are written only when given."""
    from flowgate.delivery.gate.merge import review as _gs
    base_root = _gs._base_root_of(target.project_id)
    remote_expectation = (
        _gs._rev_parse(base_root, f"refs/remotes/origin/{target.target_branch}")
        if base_root is not None and (base_root / ".git").exists() else None
    )
    started_at = now_iso()
    record = {
        "version": 1,
        "branch": target.target_branch,
        "base_branch": target.base_branch,
        "is_project_base": target.is_project_base,
        "workspace_key": target.workspace_key,
        "owner": owner,
        "lock_holder": lock_holder,
        "started_at": started_at,
        "remote_expectation": remote_expectation,
        "finalize_action": action,
        "push": action == "merge",
        # recorded for unattended runs that had no confirmation step.
        "unmerge_supported": target.unmerge_supported,
        "defaulted_to_work_base": target.defaulted_to_work_base,
    }
    if origin is not None:
        record["origin"] = origin
    if recovery_merge_commit is not None:
        record[RECOVERY_MERGE_COMMIT_KEY] = recovery_merge_commit
    merge_id = _gs.db_git.create_session(
        group_id, [], finalize_action=action,
        context={
            TARGET_BRANCH_KEY: target.target_branch,
            TARGET_RECORD_KEY: record,
            ATTEMPT_STATE_KEY: ATTEMPT_IN_PROGRESS,
        },
    )
    invalidate_check_targets(target.project_id)
    return replace(
        target, merge_id=merge_id, owner=owner, lock_holder=lock_holder,
        started_at=started_at, legacy=False,
    )


def _update_context(merge_id: int, **values) -> dict:
    from flowgate.delivery.gate.merge import review as _gs
    session = _gs.db_git.get_session(merge_id)
    context = _gs.db_git.session_context(session)
    context.update(values)
    _gs.db_git.set_session_context(merge_id, context)
    invalidate_check_targets()
    return context


def mark_conflict(ctx: MergeTargetContext, files: list[str], extra_context: dict) -> None:
    from flowgate.delivery.gate.merge import review as _gs
    assert ctx.merge_id is not None
    _gs.db_git.add_session_files(ctx.merge_id, files)
    _update_context(ctx.merge_id, **extra_context, **{ATTEMPT_STATE_KEY: ATTEMPT_CONFLICT})


def close_attempt(merge_id: int, state: str, *, result: Optional[dict] = None,
                  error: Optional[dict] = None) -> None:
    """Close an attempt row with its outcome. The row itself is never deleted."""
    from flowgate.delivery.gate.merge import review as _gs
    values = {ATTEMPT_STATE_KEY: state, "attempt_closed_at": now_iso()}
    if result is not None:
        values["attempt_result"] = result
    if error is not None:
        values["attempt_error"] = error
    _update_context(merge_id, **values)
    _gs.db_git.close_session(merge_id, "done" if state == ATTEMPT_COMPLETED else "aborted")
    invalidate_check_targets()


def close_session_attempt(session: dict, state: str, *, error: Optional[dict] = None) -> bool:
    """Close an open merge session found by abort/sweep/orphan recovery.

    A the earlier implementation attempt records its outcome and releases ONLY its own workspace; a
    legacy row (no target record) is closed exactly as before this change.

    Returns False — and changes nothing — when the target workspace is not this
    attempt's (§9.1: a mismatch is fail-closed for the row as well as the tree)."""
    from flowgate.delivery.gate.merge import review as _gs
    merge_id = int(session["merge_id"])
    if target_record(session) is None:
        _gs.db_git.close_session(merge_id, "done" if state == ATTEMPT_COMPLETED else "aborted")
        invalidate_check_targets()
        return True
    target = resolve_session_target(session)
    verdict = workspace_ownership(target)
    if verdict not in (OWN_OWNED, OWN_ABSENT):
        _log.warning(
            "merge session %s: target workspace is %s — session and workspace left intact",
            merge_id, verdict,
        )
        return False
    if target.managed_workspace and not target.is_project_base and verdict == OWN_OWNED:
        if not release_workspace(target):
            return False
    close_attempt(merge_id, state, error=error)
    return True


def _return_merging_to_waiting(group_id: Optional[str]) -> None:
    from flowgate.delivery.gate.merge import review as _gs
    if not group_id:
        return   # a branch_merge attempt has no group ledger row to move
    state = _gs.db_git.get_state(group_id) or {}
    if (state.get("status") or "none") == "merging":
        _gs._set_status(group_id, "waiting")


def record_merge_inputs(
    ctx: MergeTargetContext, *, pre_head: Optional[str], source_head: Optional[str],
    expected_remote_head: Optional[str],
) -> None:
    """Pin what the merge is about to run from, BEFORE ``git merge``.

    After a crash these let recovery tell "never merged" from "the merge commit
    landed (and maybe was pushed)" instead of reading a vanished MERGE_HEAD as
    "nothing happened"."""
    assert ctx.merge_id is not None
    _update_context(ctx.merge_id, **{MERGE_INPUTS_KEY: {
        "pre_head": pre_head,
        "source_head": source_head,
        "expected_remote_head": expected_remote_head,
    }})


def _remember_default_target(ctx: MergeTargetContext) -> None:
    """a non-base integration branch (e.g. "flowgate-v0.2") that a
    finalize actually merged into becomes the project's suggested default target
    for the NEXT group's finalize dialog, instead of resetting to base_branch
    every time this dialog opens. The base branch itself is never remembered
    here — it is already the fallback default when nothing is suggested.

    this project-level memory ranks BELOW the group's own work base
    (server default and UI order: pinned target → work base → remembered → base),
    so it can no longer send a main-based group into ``v0.2``."""
    if ctx.is_project_base:
        return
    from flowgate.delivery.gate.merge import review as _gs
    try:
        _gs.db_git.set_default_merge_target(ctx.project_id, ctx.target_branch)
    except Exception:
        _log.warning(
            "could not persist default merge target for project %s", ctx.project_id,
            exc_info=True,
        )


def complete_attempt(ctx: MergeTargetContext, *, merge_commit: Optional[str], pushed: bool) -> None:
    assert ctx.merge_id is not None
    close_attempt(ctx.merge_id, ATTEMPT_COMPLETED,
                  result={"merge_commit": merge_commit, "pushed": pushed})
    release_workspace(ctx)
    _remember_default_target(ctx)


def is_manual_record(rec: Optional[dict]) -> bool:
    return bool(rec) and rec.get("origin") == ORIGIN_MANUAL_MERGE


def is_manual_session(session: Optional[dict]) -> bool:
    return is_manual_record(target_record(session))


def finish_manual_attempt(
    ctx: MergeTargetContext, *, merge_commit: Optional[str], merge_commit_sha: Optional[str],
    pushed: bool, recovered: bool = False,
) -> None:
    """: the end of a manual merge that really is in its target.

    The ledger goes back to ``none`` (merge id/commit cleared) FIRST, then the attempt
    row is closed as completed — it is the per-target merge history E10/E11 read — and
    only the target workspace is released. The Group slot, work branch and scope floor
    are kept. A crash between the two leaves an open attempt that recovery settles."""
    from flowgate.delivery.gate.merge import review as _gs
    assert ctx.merge_id is not None
    session = _gs.db_git.get_session(ctx.merge_id) or {}
    group_id = session.get("group_id")
    _gs._set_status(group_id, "none")
    result = {"merge_commit": merge_commit, "merge_commit_sha": merge_commit_sha, "pushed": pushed}
    if recovered:
        result["recovered"] = True
    close_attempt(ctx.merge_id, ATTEMPT_COMPLETED, result=result)
    release_workspace(ctx)
    _remember_default_target(ctx)
    payload = {
        "project": ctx.project_id, "group_id": group_id, "status": "merged",
        "merge_commit": merge_commit, "pushed": pushed, "target_branch": ctx.target_branch,
        "merge_id": ctx.merge_id, "manual": True, "group_status": "none",
    }
    if recovered:
        payload["recovered"] = True
    _gs._emit("git_finalize_done", ctx.project_id, group_id, payload)


def _manual_result_row(session: Optional[dict]) -> Optional[dict]:
    from flowgate.delivery.gate.merge import review as _gs
    if not session or _gs.db_git.session_kind(session) != _gs.db_git.SESSION_KIND_MERGE:
        return None
    rec = target_record(session)
    if not is_manual_record(rec):
        return None
    context = _gs.db_git.session_context(session)
    if context.get(ATTEMPT_STATE_KEY) != ATTEMPT_COMPLETED:
        return None
    result = context.get("attempt_result") or {}
    return {
        "merge_id": int(session["merge_id"]),
        "group_id": session.get("group_id"),
        "target_branch": rec["branch"],
        "recorded_is_project_base": bool(rec.get("is_project_base")),
        "merge_commit": result.get("merge_commit_sha") or result.get("merge_commit"),
        "pushed": bool(result.get("pushed")),
        "recovered": bool(result.get("recovered") or rec.get(RECOVERY_MERGE_COMMIT_KEY)),
        "completed_at": context.get("attempt_closed_at"),
        "started_at": rec.get("started_at"),
        "rolled_back": bool(context.get(ROLLED_BACK_KEY)),
    }


def _latest_manual_rows(group_id: str) -> dict[str, dict]:
    """The latest completed manual merge attempt of each target branch, rolled back or not."""
    from flowgate.delivery.gate.merge import review as _gs
    latest: dict[str, dict] = {}
    for session in _gs.db_git.sessions_by_group(group_id):      # newest merge_id first
        row = _manual_result_row(session)
        if row is not None and row["target_branch"] not in latest:
            latest[row["target_branch"]] = row
    return latest


def manual_merge_results(group_id: str) -> list[dict]:
    """: the latest completed manual merge attempt of each target branch
    of the group, newest completion first. Read from the existing attempt rows.
    A target whose latest attempt was rolled back has no merge result (an older one is not used)."""
    rows = [r for r in _latest_manual_rows(group_id).values() if not r["rolled_back"]]
    return sorted(rows, key=lambda r: (r["completed_at"] or "", r["merge_id"]), reverse=True)


def latest_manual_rolled_back(group_id: str, branch: str) -> bool:
    """Whether the group's newest completed manual merge into ``branch`` was rolled back."""
    row = _latest_manual_rows(group_id).get(branch)
    return bool(row and row["rolled_back"])


def manual_records_of_target(project_id: str, branch: str) -> list[dict]:
    """Every completed manual merge attempt into ``branch`` of any group of the project."""
    from flowgate.delivery.gate.merge import review as _gs
    out = []
    for state in _gs.db_git.list_states_of_project_any(project_id):
        for session in _gs.db_git.sessions_by_group(state["group_id"]):
            row = _manual_result_row(session)
            if row is not None and row["target_branch"] == branch:
                out.append(row)
    return out


def mark_manual_rolled_back(merge_id: int, record: Optional[dict]) -> None:
    _update_context(merge_id, **{ROLLED_BACK_KEY: record})


def manual_merge_standing(group_id: str, merge_id) -> tuple[Optional[dict], Optional[dict]]:
    """``(row, latest)``: the completed manual attempt ``merge_id`` of this group (None when
    it is not one) and the latest completed manual attempt of the same target."""
    from flowgate.delivery.gate.merge import review as _gs
    try:
        session = _gs.db_git.get_session(int(merge_id))
    except (TypeError, ValueError):
        return None, None
    if session is None or session.get("group_id") != group_id:
        return None, None
    row = _manual_result_row(session)
    if row is None:
        return None, None
    return row, _latest_manual_rows(group_id).get(row["target_branch"])


def recorded_manual_merge(group_id: str, branch: str, merge_commit: str) -> Optional[int]:
    """The latest completed manual attempt id of ``branch`` when any completed manual
    attempt of that target recorded ``merge_commit`` (§3-6(7-1) "already recorded")."""
    from flowgate.delivery.gate.merge import review as _gs
    from flowgate.infra.git.refs import _full_sha_matches
    rows = [r for r in (_manual_result_row(s) for s in _gs.db_git.sessions_by_group(group_id))
            if r is not None and r["target_branch"] == branch]
    if any(_full_sha_matches(r["merge_commit"] or "", merge_commit) for r in rows):
        return rows[0]["merge_id"]
    return None


def fail_attempt(ctx: MergeTargetContext, error: dict) -> None:
    """Close a still-in-progress attempt as failed and release its own workspace.

    An attempt that already turned into a conflict session (or completed) is left
    exactly as it is — its workspace still carries that session's merge state."""
    from flowgate.delivery.gate.merge import review as _gs
    if ctx.merge_id is None:
        return
    session = _gs.db_git.get_session(ctx.merge_id)
    if session is None or session.get("status") != "open":
        return
    if _gs.db_git.session_context(session).get(ATTEMPT_STATE_KEY) != ATTEMPT_IN_PROGRESS:
        return
    try:
        close_attempt(ctx.merge_id, ATTEMPT_FAILED, error=error)
        _return_merging_to_waiting(session.get("group_id"))
    finally:
        if ctx.managed_workspace:
            release_workspace(ctx)


# ── Completed-attempt readers (unmerge / ledger) ─────────────────────────────

def check_unmerge_target(group_id: str, state: Optional[dict], requested_sha: str) -> Optional[dict]:
    """Read the completed session/decision evidence before unmerge can enqueue or change anything.

    Only old decisions without the new shown key may use the legacy no-record interpretation.
    """
    from flowgate.delivery.gate.merge import review as gs
    from flowgate.delivery.gate.decisions import repository as decisions
    session = gs.db_git.get_session(int(state["merge_id"])) if state and state.get("merge_id") is not None else None
    if session is None:
        for candidate in gs.db_git.sessions_by_group(group_id):
            context = gs.db_git.session_context(candidate)
            result = context.get("attempt_result") or {}
            sha = result.get("merge_commit_sha") or result.get("merge_commit") or ""
            if sha and (sha.startswith(requested_sha) or requested_sha.startswith(sha)):
                session = candidate
                break
    context = gs.db_git.session_context(session) if session else {}
    linked = context.get("gate_decision_id")
    decision = decisions.get(linked) if linked else None
    if not linked:
        # Without a session link, only a completed merge result identifies a decision.
        # An unfinished decision's target_sha is its acceptance HEAD, not its result.
        store = decisions.get_store()
        if store.table_exists("gate_decisions"):
            merged = sa.exists(
                sa.select(_eff.decision_id)
                .where(_eff.decision_id == _dec.decision_id, _eff.phase == "merge",
                       _eff.status == decisions.DONE, _eff.sha_after.like(requested_sha + "%")))
            rows = store._fetch_all(
                sa.select(_dec.decision_id)
                .where(_dec.group_id == group_id,
                       sa.or_(merged, sa.and_(_dec.status == decisions.SUCCEEDED, _dec.completed_at.is_not(None),
                                              _dec.target_sha.like(requested_sha + "%"))))
                .order_by(_dec.accepted_at.desc(), _dec.decision_id.desc())) or []
            for row in rows:
                candidate = decisions.get(dict(row)["decision_id"])
                if (((candidate or {}).get("settings") or {}).get("effective") or {}).get("merge_mode") == "merge":
                    decision = candidate
                    break
    settings = (decision or {}).get("settings") or {}
    new = "merge_target_branch" in (settings.get("shown") or {})
    rec = target_record(session)
    if linked and decision is None and rec and "accepted_target_sha" in rec:
        raise GitServiceError(409, "unmerge_target_unknown", "the linked decision cannot be verified",
                              details={"reason": "decision_missing", "target_branch": rec["branch"]})
    raw_basis = settings.get("target_basis")
    basis = raw_basis if isinstance(raw_basis, dict) else {}
    effect = decisions.effect(decision["decision_id"], "merge") if decision else None
    requires_session = bool(((effect or {}).get("evidence") or {}).get("merge_id"))
    if new:
        valid = (basis.get("target_branch") == decision.get("target_branch") and
                 isinstance(basis.get("is_project_base"), bool) and
                 isinstance(basis.get("unmerge_supported"), bool) and
                 basis.get("unmerge_supported") == basis.get("is_project_base") and
                 bool(basis.get("project_base_branch")) and bool(basis.get("accepted_target_sha")) and
                 basis["is_project_base"] == (basis.get("target_branch") == basis["project_base_branch"]))
        if session is not None or requires_session:
            valid = valid and bool(rec) and all(rec.get(k) == basis.get(k) for k in (
                "is_project_base", "unmerge_supported", "project_base_branch", "accepted_target_sha")) and rec.get("branch") == basis.get("target_branch")
        if not valid:
            raise GitServiceError(409, "unmerge_target_unknown", "the recorded merge target cannot be verified",
                                  details={"target_branch": decision.get("target_branch"), "reason": "target_record_missing_or_invalid",
                                           "recovery_options": ["revert_merge_on_target", "timemachine_reopen", "manual_git"]})
    non_base = (new and basis.get("is_project_base") is False) or (rec is not None and rec.get("is_project_base") is False)
    if non_base:
        raise GitServiceError(409, "unmerge_unsupported_target", "unmerge is unavailable for this target",
                              details={"target_branch": (basis.get("target_branch") if new else rec["branch"]),
                                       "reason": "non_project_base_target", "unmerge_supported": False,
                                       "recovery_options": ["revert_merge_on_target", "timemachine_reopen", "manual_git"]})

    if new:
        return basis
    if rec is not None:
        return {**rec, "target_branch": rec["branch"]}
    return None


def completed_target_of_state(state: Optional[dict]) -> Optional[MergeTargetContext]:
    """The completed attempt the group ledger points at, or None (legacy/none)."""
    from flowgate.delivery.gate.merge import review as _gs
    if not state or state.get("merge_id") is None:
        return None
    try:
        session = _gs.db_git.get_session(int(state["merge_id"]))
    except Exception:
        return None
    if session is None or session.get("group_id") != state.get("group_id"):
        return None
    if target_record(session) is None:
        return None
    return resolve_session_target(session)


def merged_on_project_base(state: Optional[dict]) -> bool:
    """False only when the ledger proves the merge landed on a non-base target."""
    ctx = completed_target_of_state(state)
    return ctx is None or ctx.is_project_base
