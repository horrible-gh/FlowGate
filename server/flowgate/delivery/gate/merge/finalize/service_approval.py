"""Approval-coupled finalize: the capability checks and the Git steps of a final approval.

Split out of ``service.py``. ``service`` re-exports these names lazily (module ``__getattr__``),
so importing them from ``flowgate.delivery.gate.merge.finalize.service`` keeps working without
an import cycle.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Optional

from flowgate.delivery.gate.merge.finalize import target as merge_target
from flowgate.infra.git.credentials import GitServiceError
from flowgate.infra.git.refs import _rev_parse
from flowgate.delivery.gate.merge.finalize.service import (
    APPROVAL_FINALIZE_ACTIONS,
    ApprovalFinalizeContext,
    DISCARDED_STATUS,
    db_documents,
)

# The logger of ``service.py``, where this code lived: log records keep their logger name.
_log = logging.getLogger("flowgate.delivery.gate.merge.finalize.service")


# ── Approval-ride-along git action ──────


def _validate_approval_context(
    context: ApprovalFinalizeContext,
    group_id: str,
    project_id: str,
) -> dict:
    """Revalidate the document capability and the job lease (0669 unit 6b: the
    capability is the final_approval_publish job's running lease, which replaced the
    borrowed project mutex)."""
    doc = db_documents.get_by_id(context.doc_id)
    root = db_documents.get_by_id((doc or {}).get("target_id") or "")
    if (
        context.group_id != group_id
        or doc is None
        or doc.get("group_id") != group_id
        or str(doc.get("type_code") or "").upper() != "AC"
        or doc.get("doc_review_status") != "pending_review"
        or root is None
        or root.get("group_id") != group_id
        or str(root.get("type_code") or "").upper() not in {"R", "B"}
        or root.get("doc_review_status") != "wf_in_progress"
        or not _approval_job_lease_live(context)
    ):
        raise GitServiceError(
            409, "invalid_state", "approval finalize context is no longer valid"
        )
    return doc


def _approval_job_lease_live(context: ApprovalFinalizeContext) -> bool:
    """The job is still running under this very lease (fresh read, never the cache)."""
    from flowgate.infra.db import operation_job as db_jobs
    from flowgate.infra.db import request_cache as _request_cache
    job_ctx = context.job_ctx
    if job_ctx is None or getattr(job_ctx, "lease_lost", True):
        return False
    _request_cache.invalidate()
    job = db_jobs.get_job(job_ctx.job_id)
    return bool(
        job
        and job.get("lease_token") == job_ctx.lease_token
        and job.get("status") == "running"
        and job.get("group_id") == context.group_id
    )


def _frozen_mismatch(branch: str, observed: Optional[str], frozen: str) -> GitServiceError:
    return GitServiceError(
        409, "frozen_source_mismatch",
        "the group branch moved after the approval froze it; approve again",
        details={"branch": branch, "observed": observed, "frozen_sha": frozen},
    )


def _check_frozen_source(context: ApprovalFinalizeContext, wt_path: Path, branch: str) -> None:
    """L 2.28: right before an approval publishes, the Group branch must still be the
    frozen SHA (the freeze claim keeps it there; anything else is permanent)."""
    if not context.frozen_sha:
        return
    observed = _rev_parse(wt_path, f"refs/heads/{branch}")
    if observed != context.frozen_sha:
        raise _frozen_mismatch(branch, observed, context.frozen_sha)


def _terminal_retry_result(state: dict, action: str) -> dict:
    status = state.get("status") or "none"
    return {
        "ok": True,
        "result": {
            "action": action,
            "status": status,
            "merge_commit": state.get("merge_commit"),
            "pushed": status == "pushed" or (status == "merged" and action == "merge"),
            "merge_id": None,
            "conflict_files": [],
            "terminal_retry": True,
        },
    }


def precheck_approve_git_action(doc: Optional[dict], git_action: str) -> str:
    """Validate the terminal Git choice before the approval mutex is acquired."""
    from flowgate.delivery.gate.merge import review as _gs
    invalid = GitServiceError(
        422, "invalid_request",
        "git_action is only accepted on AC documents of a git-active group",
    )
    if git_action not in APPROVAL_FINALIZE_ACTIONS:
        raise invalid
    doc = doc or {}
    if doc.get("type_code") != "AC":
        raise invalid
    group_id = doc.get("group_id") or ""
    project_id = _gs._project_of_group(group_id)
    cfg = _gs.db_git.get_config(project_id)
    state = _gs.db_git.get_state(group_id)
    if (
        cfg is None or not cfg.get("enabled")
        or state is None or not state.get("worktree_registered")
    ):
        raise invalid
    return group_id


def precheck_approve_git_target(
    group_id: str, git_action: str, git_target_branch: Optional[str],
) -> Optional[str]:
    """Validate the finalize target carried on an AC approval BEFORE it runs.

    the same server-side resolver the finalize itself uses (allowed
    local branch, not remote-only, not a registered slot, workspace not owned by
    another attempt, no retarget of an open attempt). Raises GitServiceError so the
    approval is refused without being applied; returns the normalized target."""
    from flowgate.delivery.gate.merge import review as _gs
    requested = merge_target.normalize_requested_target(git_target_branch)
    if requested is None:
        return None
    project_id = _gs._project_of_group(group_id)
    cfg = _gs.db_git.get_config(project_id) or {}
    if git_action not in merge_target.MERGE_ACTIONS:
        if requested == merge_target.project_base_branch(cfg):
            return requested
        raise GitServiceError(
            422, "merge_target_requires_merge",
            "a finalize target other than the base branch applies to merge actions only",
            details={"target_branch": requested, "action": git_action},
        )
    merge_target.plan_finalize_target(group_id, project_id, cfg, requested)
    return requested


def run_approve_git_action(
    group_id: str,
    git_action: str,
    git_target_branch: Optional[str] = None,
    *,
    approval_context: Optional[ApprovalFinalizeContext] = None,
) -> dict:
    """Run Git without assuming approval and return a branchable verdict.

    ``git_target_branch`` is the merge target the approval carries;
    omitted → the project base (or an open attempt's pinned target)."""
    from flowgate.delivery.gate.merge import review as _gs
    try:
        finalize_kwargs: dict = {"approval_context": approval_context}
        if git_target_branch is not None:
            # the finalize target carrier must survive this seam.
            finalize_kwargs["target_branch"] = git_target_branch
        outcome = _gs.finalize(group_id, git_action, **finalize_kwargs)
        result = outcome["result"]
        if result.get("status") == "conflict":
            return {
                "ok": True,
                "terminal": False,
                "deferred": True,
                "result": result,
            }
        terminal = result.get("status") in {
            "merged", "pushed", DISCARDED_STATUS, "stashed"
        }
        return {"ok": True, "terminal": terminal, "result": result}
    except GitServiceError as exc:
        error = {"code": exc.code, "message": exc.message}
        if getattr(exc, "details", None):
            error["details"] = exc.details
        if getattr(exc, "diagnostic", None):
            error["diagnostic"] = exc.diagnostic[:500]
        return {
            "ok": False,
            "terminal": False,
            "http_status": exc.status,
            "error": error,
        }


def complete_approve_git_action(
    group_id: str,
    git_action: str,
    outcome: dict,
    *,
    approved: bool,
) -> None:
    """Best-effort cleanup and terminal notification after approval is decided."""
    from flowgate.delivery.gate.merge import review as _gs

    result = outcome.get("result") or {}
    status = result.get("status")
    try:
        project_id = _gs._project_of_group(group_id)
        if approved:
            if status == DISCARDED_STATUS:
                _gs._cleanup_group_slot(project_id, group_id, force_discard=True)
                _gs._set_status(group_id, "none")
            elif status in ("merged", "pushed"):
                # unit 7a: an approval that ran as a final_approval_publish job hands
                # its slot (and its approval pin) to a worktree_cleanup job; anything else
                # is cleaned inline as before.
                from flowgate.infra.git.worktree.cleanup import register_after_approval
                if register_after_approval(project_id, group_id) is None:
                    _gs._cleanup_group_slot(project_id, group_id)
        _gs._emit_pending_changed(project_id, group_id, status)
        _gs._emit("git_finalize_done", project_id, group_id, {
            "project": project_id,
            "group_id": group_id,
            "action": git_action,
            **result,
            "approval": {
                "approved": approved,
                "document_status": "approved" if approved else "pending_review",
                "root_status": "wf_done" if approved else "wf_in_progress",
                "stage": "complete" if approved else "approval_commit",
                "deferred": False,
            },
        })
    except Exception:
        _log.warning(
            "approval finalize post-processing failed for %s", group_id, exc_info=True
        )
