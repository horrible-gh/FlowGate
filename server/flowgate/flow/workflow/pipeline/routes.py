"""Workflow FastAPI router.

Endpoints:
  POST  /api/v1/groups                              create a new group
  PUT   /api/v1/groups/{group_id}                   update a group
  GET /api/v1/groups/{group_id}/work-base an existing group's work base
  PATCH /api/v1/groups/{group_id}/work-base         change it before Git work starts
  POST  /api/v1/groups/{gid}/transitions/{action}  transition a group state
  GET   /api/v1/groups/{gid}/timeline               group event log
  POST  /api/v1/documents/{id}/transitions/{action} transition a document state
  GET   /api/v1/documents/{id}/prompt               generate the next-action prompt

RBAC: ``_get_user_permissions`` resolves the caller's grant on the target's stored
project through ``rbac.access``.
"""
from __future__ import annotations

import json
from typing import Any

import anyio.to_thread

from fastapi import Depends, HTTPException, Request
from fastapi.responses import JSONResponse

from flowgate.account.identity.auth.middleware import get_current_user
from flowgate.workspace.document.repository import documents as db_docs
from flowgate.flow.workflow.repository import workflow_events as db_events
from flowgate.delivery.gate.merge import review as git_service
from flowgate.delivery.gate.merge.review import GitServiceError

from flowgate.flow.workflow.pipeline.service import (
    PermissionError as WFPermissionError,
    TransitionError,
    create_group,
    precheck_document_review_transition,
    enrich_rejection_history_provenance,
)
from flowgate.flow.workflow.pipeline.rejection_identity import new_rejection_id
# The parts split out of this module; imported back so every name stays importable from here.
from flowgate.flow.workflow.pipeline.routes_common import (
    router, rpc_router, _parse_rejection_history, _ADMIN_WORKFLOW_PERMISSIONS, _MEMBER_WORKFLOW_CEILING,
    _RBAC_TO_WORKFLOW, _get_user_permissions, _project_permissions, _member_permissions, _group_project,
    _doc_project, _guard_group_not_disposed, _guard_group_not_ai_running, GroupCreateRequest, GroupUpdateRequest,
    GroupTransitionRequest, DocumentTransitionRequest, RejectionReasonRequest, DocumentBodyRequest,
    RejectionReasonBodyRequest, OrphanRecoveryRequest, RegisterResultBodyRequest,
)
from flowgate.flow.workflow.pipeline.group_routes import (
    list_groups_endpoint, _place_requirement_card, create_group_endpoint, update_group_endpoint,
    _work_base_http_error, _work_base_input_error, get_group_work_base_endpoint, _work_base_update_body,
    _update_group_work_base, update_group_work_base_endpoint, group_transition_endpoint, archive_group_endpoint,
    group_timeline_endpoint,
)


# ── Document transition endpoints ─────────────────────────────────────────────

@router.post("/documents/review_transitions/{action}")
async def document_review_transition_rpc(
    action: str,
    body: DocumentBodyRequest,
    current_user: dict = Depends(get_current_user),
    request: Request = None,
):
    guarded_doc = db_docs.get_by_id(body.doc_id)
    if guarded_doc is None:
        raise HTTPException(status_code=404, detail=f"Document not found: {body.doc_id}")
    _guard_group_not_disposed(guarded_doc, body.doc_id)
    _guard_group_not_ai_running(guarded_doc, body.doc_id)

    git_action = body.git_action
    # the merge target rides along with git_action only.
    git_target_branch = body.git_target_branch
    if git_target_branch is not None and git_action is None:
        return JSONResponse(
            status_code=422,
            content={"ok": False, "error": {
                "code": "invalid_request",
                "message": "git_target_branch is only accepted together with git_action",
            }},
        )
    if git_action is None and action == "approve" and guarded_doc.get("type_code") == "AC":
        # A11/B8: a terminal Git result may outlive its coupled approval
        # transaction. Clean attempts live on group_git_state; conflict attempts
        # keep using their closed merge-session context. Both paths only retry the
        # approval and revalidate the exact AC/group under the project Git lock.
        group_id = guarded_doc.get("group_id") or ""
        git_state, clean_retry = git_service.approval_intent.find_clean_retry(group_id)
        git_state = git_state or {}
        parked_session, parked_intent = git_service.approval_intent.find_intent_session(group_id)
        retry_source = None
        retry_intent = None
        terminal_status = None
        merge_commit = None
        mismatch_reason = None

        if clean_retry is not None:
            _retry_doc, mismatch_reason = git_service.approval_intent.validate_clean_retry(
                clean_retry, group_id=group_id, expected_ac_doc_id=body.doc_id,
            )
            if mismatch_reason is None:
                retry_source = "group_state"
                retry_intent = clean_retry.get("intent") or {}
                terminal_status = clean_retry.get("terminal_status")
                merge_commit = clean_retry.get("merge_commit")
        elif parked_intent is not None:
            terminal_status = git_state.get("status")
            if (
                parked_session is not None
                and parked_intent.get("ac_doc_id") == body.doc_id
                and terminal_status in {"merged", "pushed", "archived", "stashed"}
            ):
                retry_source = "merge_session"
                retry_intent = parked_intent
                merge_commit = git_state.get("merge_commit")
            else:
                mismatch_reason = "intent_document_or_terminal_mismatch"

        if mismatch_reason is not None:
            error = {
                "code": "final_approval_retry_mismatch",
                "message": mismatch_reason,
            }
            return JSONResponse(status_code=409, content={"ok": False, "error": error})

        if retry_source is not None:
            # unit 6b (D 3.7 approval-retry): while this Group's approval job is
            # still queued or running it owns the approval — answer with its state.
            # A job parked in recovery_required leaves the retry to the person here.
            from flowgate.delivery.gate.publish import approval as approval_publish
            live_job = approval_publish.active_job_of_group(group_id)
            if live_job is not None and live_job.get("status") != "recovery_required":
                status_code, payload = approval_publish.response_payload(
                    approval_publish.describe(live_job)
                )
                return JSONResponse(status_code=status_code, content=payload)

            def _retry_terminal_approval() -> tuple[int, dict]:
                user_permissions = _member_permissions(current_user, _doc_project(body.doc_id))
                locale = (request.headers.get("x-locale") if request is not None else None) or "ko"
                try:
                    precheck_document_review_transition(
                        doc_id=body.doc_id, action="approve",
                        actor_user_id=current_user["user_id"],
                        user_permissions=user_permissions, comment=body.comment, locale=locale,
                    )
                except (TransitionError, WFPermissionError, ValueError) as exc:
                    status = 403 if isinstance(exc, WFPermissionError) else 409
                    error = {"code": "approval_precheck_failed", "message": str(exc)}
                    return status, {"ok": False, "error": error}
                project_id = git_service._project_of_group(group_id)
                # unit 9b: the Group's G, no wait, instead of the project mutex. No
                # freeze guard: a recovery_required approval job may still hold the claim,
                # and this retry only records the approval (no source change).
                from flowgate.infra.git.locks import manager as git_locks
                from flowgate.infra.git.worktree.service import _slot_lock, _slot_unlock
                lock_ctx, held, refused = _slot_lock(
                    project_id, group_id, holder_kind="approval_retry",
                    mode=git_locks.NO_WAIT, guard=False,
                )
                if held is None:
                    error = {"code": "git_busy", "message": "Another git operation is in progress",
                             "details": refused}
                    return 409, {"ok": False, "error": error}
                try:
                    if retry_source == "group_state":
                        approval = git_service.approval_intent.commit_clean_retry(
                            group_id, clean_retry
                        )
                    else:
                        approval = git_service.approval_intent.commit_deferred_approval(
                            group_id, int(parked_session["merge_id"]), parked_intent
                        )
                finally:
                    _slot_unlock(lock_ctx, held)
                result = {
                    "status": terminal_status,
                    "merge_commit": merge_commit,
                    "approval_retry": True,
                    "retry_source": retry_source,
                }
                git = {"ok": True, "terminal": True, "result": result}
                git_service.complete_approve_git_action(
                    group_id, retry_intent.get("git_action") or "merge", git,
                    approved=bool(approval.get("approved")),
                )
                if approval.get("approved"):
                    git_service.realize_wf_done_transition(group_id)
                    return 200, {
                        "ok": True, "document": db_docs.get_by_id(body.doc_id),
                        "git": git, "approval": approval,
                    }
                error = approval.get("error") or {
                    "code": "approval_commit_failed", "message": "approval retry failed"
                }
                status = 409 if approval.get("stage") == "intent_mismatch" else 500
                return status, {"ok": False, "error": error, "git": git, "approval": approval}

            status_code, payload = await anyio.to_thread.run_sync(_retry_terminal_approval)
            return JSONResponse(status_code=status_code, content=payload)
    if git_action is None:
        return await document_review_transition_endpoint(
            body.doc_id,
            action,
            DocumentTransitionRequest(
                comment=body.comment, expected_revision=body.expected_revision,
                request_key=body.request_key,
                expected_command_admission_fingerprint=body.expected_command_admission_fingerprint,
            ),
            current_user,
            request,
        )
    if action != "approve":
        return JSONResponse(status_code=422, content={"ok": False, "error": {
            "code": "invalid_request",
            "message": "git_action is only accepted on an approve transition",
        }})

    def _orchestrate_final_approval() -> tuple[int, dict]:
        user_permissions = _member_permissions(current_user, _doc_project(body.doc_id))
        locale = (request.headers.get("x-locale") if request is not None else None) or "ko"
        pending = {
            "approved": False,
            "document_status": "pending_review",
            "root_status": "wf_in_progress",
            "stage": "precheck",
            "deferred": False,
        }
        try:
            precheck_document_review_transition(
                doc_id=body.doc_id,
                action="approve",
                actor_user_id=current_user["user_id"],
                user_permissions=user_permissions,
                comment=body.comment,
                locale=locale,
            )
            fresh_doc = db_docs.get_by_id(body.doc_id)
            group_id = git_service.precheck_approve_git_action(fresh_doc, git_action)
            if git_target_branch is not None and group_id:
                # an invalid/stale target refuses the approval
                # before it is applied, exactly like an invalid git_action.
                git_service.precheck_approve_git_target(
                    group_id, git_action, git_target_branch
                )
        except (GitServiceError, TransitionError, WFPermissionError, ValueError) as exc:
            status = exc.status if isinstance(exc, GitServiceError) else (
                403 if isinstance(exc, WFPermissionError) else 409
            )
            code = exc.code if isinstance(exc, GitServiceError) else "approval_precheck_failed"
            error = {"code": code, "message": str(getattr(exc, "message", exc))}
            if isinstance(exc, GitServiceError) and getattr(exc, "details", None):
                # a refused target names itself (target_branch/action).
                error["details"] = exc.details
            pending["stage"] = "precheck"
            return status, {"ok": False, "error": error, "git": {"ok": False, "error": error}, "approval": pending}

        # unit 6b: the approval is a final_approval_publish job. The
        # request freezes the Group and makes one publish attempt with the job's lease;
        # a busy lock leaves the job queued (approval.stage="queued") instead of the old
        # project-lock `git_busy` 409 that dropped the approval intent.
        from flowgate.delivery.gate.publish import approval as approval_publish
        try:
            outcome = approval_publish.start(
                doc=fresh_doc, group_id=group_id, git_action=git_action,
                target_branch=git_target_branch, actor_user_id=current_user["user_id"],
                locale=locale,
            )
        except GitServiceError as exc:
            error = {"code": exc.code, "message": str(getattr(exc, "message", exc))}
            if getattr(exc, "details", None):
                # a merge_target_busy refusal names its blocker here too.
                error["details"] = exc.details
            pending["stage"] = "precheck"
            return exc.status, {"ok": False, "error": error, "git": {"ok": False, "error": error}, "approval": pending}
        return approval_publish.response_payload(outcome)

    status_code, payload = await anyio.to_thread.run_sync(_orchestrate_final_approval)
    return JSONResponse(status_code=status_code, content=payload)


# Imported here, after the RPC above is registered, so every route keeps its original registration order.
from flowgate.flow.workflow.pipeline.document_routes import (  # noqa: E402
    document_transition_rpc, ApprovalJobActionRequest, approval_job_action_rpc, finalize_workflow_endpoint,
    register_document_result_rpc, document_prompt_rpc, document_transition_endpoint,
    recover_orphaned_workflow_document_endpoint, document_review_transition_endpoint,
    register_document_result_endpoint, document_prompt_endpoint,
)


@rpc_router.patch("/documents/rejection_reason")
async def update_rejection_reason_rpc(
    body: RejectionReasonBodyRequest,
    current_user: dict = Depends(get_current_user),
) -> dict[str, Any]:
    return await update_rejection_reason_endpoint(
        body.doc_id,
        RejectionReasonRequest(reason=body.reason),
        current_user,
    )


@router.patch("/documents/{doc_id}/rejection_reason")
async def update_rejection_reason_endpoint(
    doc_id: str,
    body: RejectionReasonRequest,
    current_user: dict = Depends(get_current_user),
) -> dict[str, Any]:
    """Correct the reason text of the document's most recent rejection.

    This is a CORRECTION of the latest
    rejection_history entry's wording, not a new rejection — it overwrites that
    entry's `reason` in place and appends to its `corrections` audit trail
    (previous_reason/corrected_at/corrected_by) instead of appending a new
    top-level history item, so the "rejected N times" count does not grow just because the
    wording was fixed. Only reachable while the document is currently
    'rejected'; a stale/disposed/AI-running document is rejected with 409.
    Permission: document.reject
    """
    user_permissions = _project_permissions(current_user, _doc_project(doc_id))
    if "document.reject" not in user_permissions:
        raise HTTPException(status_code=403, detail="document.reject permission required.")

    reason = body.reason.strip()
    if not reason:
        raise HTTPException(status_code=400, detail="reason must not be empty")

    # the whole read-guard-write sequence is sync DB work, so it
    # runs in the threadpool (event-loop-blocking guard) just like the sibling
    # review-transition endpoint above; only the SSE broadcast needs the loop.
    def _correct_sync() -> dict[str, Any]:
        doc = db_docs.get_by_id(doc_id)
        if not doc:
            raise HTTPException(status_code=404, detail=f"Document not found: {doc_id}")

        _guard_group_not_disposed(doc, doc_id)
        _guard_group_not_ai_running(doc, doc_id)

        if doc.get("doc_review_status") != "rejected":
            raise HTTPException(
                status_code=409,
                detail=f"Cannot correct rejection reason: {doc_id} is not currently rejected.",
            )

        from flowgate.infra.db.connection import now_iso as _now_iso
        history = _parse_rejection_history(doc.get("rejection_history"))
        if not history:
            raise HTTPException(
                status_code=409,
                detail=f"Cannot correct rejection reason: {doc_id} has no rejection history.",
            )

        latest = dict(history[-1])
        corrections = latest.get("corrections")
        corrections = list(corrections) if isinstance(corrections, list) else []
        corrections.append({
            "previous_reason": latest.get("reason"),
            "corrected_at": _now_iso(),
            "corrected_by": current_user["user_id"],
        })
        latest["reason"] = reason
        latest["corrections"] = corrections
        history = history[:-1] + [latest]

        updated = db_docs.update(doc_id, {
            "rejection_reason": reason,
            "rejection_history": json.dumps(history, ensure_ascii=False),
            "updated_at": _now_iso(),
        })
        if not updated:
            raise HTTPException(status_code=500, detail="Failed to save rejection reason")
        return updated

    updated = await anyio.to_thread.run_sync(_correct_sync)

    # SSE broadcast so other open tabs pick up the corrected reason/history without a
    # manual refresh (risk 4). next_status is unchanged ('rejected'); the
    # existing DocHeader listener applies rejection_reason/rejection_history from any
    # DOC_REVIEW_STATUS_CHANGED event regardless of whether the status itself moved.
    try:
        from flowgate.infra.events.publisher import broadcast_event, FlowEvent
        from flowgate.infra.events.event_types import EventType
        await broadcast_event(FlowEvent(
            event_type=EventType.DOC_REVIEW_STATUS_CHANGED,
            payload={
                "doc_id": doc_id,
                "prev_status": "rejected",
                "next_status": updated.get("doc_review_status"),
                "rejection_reason": reason,
                # same DocHeader whole-array replacement as above.
                "rejection_history": enrich_rejection_history_provenance(
                    _parse_rejection_history(updated.get("rejection_history"))
                ),
            },
            audience="*",
            doc_id=doc_id,
            project=updated.get("project_id"),
        ))
    except Exception:
        pass  # SSE emission failure does not affect the correction result

    return {"document": updated}
