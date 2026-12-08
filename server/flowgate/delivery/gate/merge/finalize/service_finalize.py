"""Group finalize entry point, the manual re-push and the unmerge of a merged group.

Split out of ``service.py``. ``service`` re-exports these names lazily (module ``__getattr__``),
so importing them from ``flowgate.delivery.gate.merge.finalize.service`` keeps working without
an import cycle.
"""
from __future__ import annotations

from typing import Optional

from flowgate.delivery.gate.publish import approval_intent
from flowgate.delivery.gate.merge.commit import COMMIT_SUBJECT_MAX
from flowgate.delivery.gate.merge.finalize import target as merge_target
from flowgate.infra.git.credentials import GitServiceError
from flowgate.infra.git.refs import _full_sha_matches
from flowgate.infra.git.worktree.service import worktree_branch_name
from flowgate.delivery.gate.merge.finalize.service import (
    ACTION_VALUES,
    APPROVAL_FINALIZE_ACTIONS,
    ApprovalFinalizeContext,
    UNMERGE_SHA_RE,
)
from flowgate.delivery.gate.merge.finalize.service_approval import (
    _terminal_retry_result,
    _validate_approval_context,
)
from flowgate.delivery.gate.merge.finalize.service_execute import _finalize_execute, _finalize_result


# ── Finalize execution ──────────────────────────


def finalize(
    group_id: str,
    action: Optional[str],
    commit_message: Optional[str] = None,
    *,
    approval_context: Optional[ApprovalFinalizeContext] = None,
    target_branch: Optional[str] = None,
    job_holder: Optional[str] = None,
) -> dict:
    """Group finalize. ``target_branch`` names the local branch a merge
    lands on; omitted → the project base (unchanged legacy behavior) or, while an
    attempt is open, that attempt's pinned target. ``approval_context`` (0555) is the
    final approval's capability: since 0669 unit 6b a final_approval_publish job that
    already holds W/B and R (no project lock is taken here) and whose frozen SHA is
    what gets merged or pushed. Without it, since 0669 unit 9a the request hands the
    Git part to a base_publish job (``finalize_publish``), which calls back with
    ``job_holder`` (internal: ``job:{job_id}``, the job already holding G, W/B and R)."""
    from flowgate.delivery.gate.merge import review as _gs
    _gs.guard_group_branch_merge_free(group_id)
    cfg, state, project_id, base_root, wt_path = _gs._finalize_context(group_id)
    if approval_context is not None:
        _validate_approval_context(approval_context, group_id, project_id)
    open_session = _gs.db_git.get_open_session_by_group(group_id)
    if (open_session is not None
            and _gs.db_git.session_kind(open_session) == _gs.db_git.SESSION_KIND_GROUP_UPDATE):
        raise GitServiceError(409, "invalid_state", "resolve or abort the group update first")
    action = action or cfg.get("default_finalize_action") or "wait"
    if action not in ACTION_VALUES:
        raise GitServiceError(422, "invalid_request", f"invalid action: {action!r}")
    # Git work already coupled to a waiting final
    # approval is not something a second surface may restart. The screen hides the
    # control; this is the same fact enforced on the request, so hiding it is not
    # the only thing standing between a stale tab and a duplicate finalize. The
    # approval's own continuation carries the capability and is exempt.
    if approval_context is None and approval_intent.group_is_final_approval_bound(group_id):
        raise GitServiceError(
            409, "final_approval_bound",
            "this group's git finalize belongs to a final approval that is waiting "
            "for the conflict review to finish",
        )
    requested_target = merge_target.normalize_requested_target(target_branch)
    # Retarget contract: checked before every state guard so an open
    # conflict/review attempt reports its pinned target instead of a bare 409.
    pinned_target = merge_target.raise_if_retarget(group_id, requested_target)
    if (
        requested_target is not None
        and action not in merge_target.MERGE_ACTIONS
        and requested_target != merge_target.project_base_branch(cfg)
    ):
        raise GitServiceError(
            422, "merge_target_requires_merge",
            "a finalize target other than the base branch applies to merge actions only",
            details={"target_branch": requested_target, "action": action},
        )

    # Confirmed commit subject: normalize+validate
    # BEFORE any state transition or lock acquisition (422 has no side effects). A
    # blank/omitted value means the unmanned path — resolve it just before use.
    provided_subject = _gs.normalize_subject(commit_message)
    if len(provided_subject) > COMMIT_SUBJECT_MAX:
        raise GitServiceError(
            422, "invalid_request",
            "commit_message must be a single line of at most 200 characters.",
        )

    # Public finalize remains admitted only after wf_done.  The internal approval
    # capability is the sole exception: it permits the pending AC to run Git under
    # the locks its publish job already holds (0669 unit 6b).
    status = (state.get("status") or "none")
    if approval_context is not None and action not in APPROVAL_FINALIZE_ACTIONS:
        raise GitServiceError(
            422, "invalid_request",
            "final approval requires a terminal Git action",
        )
    root_wf_done = (
        _gs._group_root_wf_done(group_id)
        if approval_context is None and status in ("none", "awaiting_choice", "waiting")
        else False
    )
    if approval_context is None and status == "none" and root_wf_done:
        _gs._set_status(group_id, "awaiting_choice")
        status = "awaiting_choice"
    if approval_context is not None and approval_intent.clean_retry_of_state(state) is not None:
        raise GitServiceError(
            409, "approval_retry_pending",
            "terminal Git already belongs to an approval-only retry; resend without git_action",
        )
    if status in ("merged", "pushed"):
        if approval_context is not None:
            return _terminal_retry_result(state, action)
        raise GitServiceError(409, "invalid_state", "already finalized")
    if status == "conflict":
        raise GitServiceError(
            409, "invalid_state", "resolve or abort the merge first",
            details=pinned_target.public() if pinned_target is not None else None,
        )
    if status == "merging":
        raise GitServiceError(
            409, "git_busy",
            f"Another git operation is in progress for project '{project_id}' (try again shortly)",
        )
    allowed_statuses = (
        ("none", "awaiting_choice", "waiting")
        if approval_context is not None
        else ("awaiting_choice", "waiting")
    )
    if status not in allowed_statuses:
        raise GitServiceError(409, "invalid_state", f"finalize not available in state '{status}'")
    if approval_context is None and not root_wf_done:
        raise GitServiceError(
            409,
            "invalid_state",
            "final workflow approval is required before Git finalize",
        )

    if action == "wait":
        _gs._set_status(group_id, "waiting")
        return _finalize_result(group_id, project_id, "wait", "waiting")

    return _finalize_execute(
        group_id, action, commit_message, target_branch,
        cfg=cfg, state=state, project_id=project_id, base_root=base_root, wt_path=wt_path,
        requested_target=requested_target, provided_subject=provided_subject,
        approval_context=approval_context, job_holder=job_holder,
    )


def manual_push(project_id: str, branch: Optional[str]) -> dict:
    """POST …/projects/{id}/git/push — recovery re-push of an accumulated branch.

    ``branch`` must EXACTLY match the base branch or one of this project's
    registered slot branches (no prefix/pattern matching, L §2.4). Terminal
    (merged/pushed) slots are allowed — a re-push is a recovery operation."""
    from flowgate.delivery.gate.merge import review as _gs
    cfg = _gs._require_enabled_config(project_id)
    base_branch = (cfg.get("base_branch") or "main").strip() or "main"
    branch = (branch or base_branch).strip() or base_branch
    project_name = _gs._project_name(project_id)
    if not project_name:
        raise GitServiceError(404, "not_found", f"project '{project_id}' not found")

    allowed = {base_branch}
    for r in _gs.db_git.list_states_of_project(project_id):
        if r.get("branch"):
            allowed.add(r["branch"])
    if branch not in allowed:
        raise GitServiceError(
            422, "invalid_request",
            f"branch '{branch}' is not the base branch or a group slot of project '{project_id}'",
        )
    cwd = _gs.src_root(project_name, branch)
    if not cwd.is_dir():
        raise GitServiceError(
            409, "invalid_state", f"checkout for branch '{branch}' is missing"
        )
    # : pushing the BASE branch publishes the shared base checkout —
    # gate it while a conflict session holds base. A work-branch re-push does not
    # touch base and is never gated.
    pushes_base = branch == base_branch
    if pushes_base:
        _gs.guard_base_free(project_id)   # 1st gate (before lock)
    if not _gs.git_available():
        raise GitServiceError(
            500, "git_unavailable",
            "git binary not found on server (install git in the runtime image)",
        )
    # unit 7c: a base_publish job (B for the base branch, then R), run once here.
    # The 2nd base gate, the origin sync and the push are its steps;
    # a busy domain leaves it queued and answers git_busy with the job id.
    from flowgate.delivery.gate.publish import base as base_publish
    return base_publish.request_push(
        project_id, branch, base_branch, cwd, _gs.src_root(project_name, base_branch),
    )


def unmerge(group_id: str, merge_commit: str) -> dict:
    """Undo the latest unpushed merge for a group and re-open its worktree."""
    from flowgate.delivery.gate.merge import review as _gs
    req_sha = (merge_commit or "").strip().lower()
    if not UNMERGE_SHA_RE.match(req_sha):
        raise GitServiceError(
            422, "invalid_request",
            "merge_commit must be a 7 to 40 character hexadecimal sha prefix.",
        )
    project_id = _gs._project_of_group(group_id)
    cfg = _gs._require_enabled_config(project_id)
    state = _gs.db_git.get_state(group_id)
    recorded = merge_target.check_unmerge_target(group_id, state, req_sha)
    ledger_sha = str((state or {}).get("merge_commit") or "").lower()
    if (
        state is None
        or (state.get("status") or "none") != "merged"
        or not ledger_sha
        or _gs._is_group_disposed(group_id)
    ):
        raise GitServiceError(409, "invalid_state", "group is not an unmergeable merged group")
    if not _full_sha_matches(req_sha, ledger_sha):
        raise GitServiceError(409, "stale_target", "requested merge commit does not match this group")
    # unmerge rewinds the SHARED BASE checkout. A group whose
    # completed attempt landed on another branch is refused before anything
    # touches base (no attempt record / no target → legacy base merge, unchanged).
    if not merge_target.merged_on_project_base(state):
        done = merge_target.completed_target_of_state(state)
        details = done.public() if done is not None else {}
        # no rewind exists for a non-base target; name the ones that do.
        details["recovery_options"] = [
            "revert_merge_on_target", "timemachine_reopen", "manual_git",
        ]
        raise GitServiceError(
            409, "unmerge_unsupported_target",
            "unmerge is only available for merges into the project base branch; "
            "revert the merge commit on the target branch, reopen with Time Machine, "
            "or recover it manually",
            details=details,
        )

    base_branch = (recorded or {}).get("target_branch") or (cfg.get("base_branch") or "main").strip() or "main"
    project_name = _gs._project_name(project_id)
    if not project_name:
        raise GitServiceError(404, "not_found", f"project '{project_id}' not found")
    base_root = _gs.src_root(project_name, base_branch)
    if _gs._judge_base_slot(base_root, base_branch) != "checkout":
        raise GitServiceError(409, "invalid_state", "base checkout is not available")
    if not _gs.git_available():
        raise GitServiceError(
            500, "git_unavailable",
            "git binary not found on server (install git in the runtime image)",
        )

    _gs.guard_base_free(project_id)
    # unit 7c: a base_publish job (B, + M for the work branch), run once here. The
    # top-merge checks, the branch, the rewind and the ledger change are its steps; the
    # slot re-provision follows it. A busy domain leaves it queued (git_busy + job id).
    from flowgate.delivery.gate.publish import base as base_publish
    branch = (state.get("branch") or worktree_branch_name(project_id, _gs._module_of(group_id), group_id)).strip()
    return base_publish.request_unmerge(project_id, group_id, branch, base_branch, base_root, ledger_sha)
