"""Workflow document endpoints: state and review transitions, approval jobs, final approval, orphan recovery,
result registration and the next-action prompt.

``routes`` imports this module after its own review-transition RPC is registered, so the routes keep their
registration order on the shared routers.
"""
from __future__ import annotations

from typing import Any

import anyio.to_thread

from fastapi import Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from flowgate.account.identity.auth.middleware import get_current_user
from flowgate.workspace.document.repository import documents as db_docs
from flowgate.flow.workflow.repository import workflow_sequences as db_wfseq
from flowgate.infra.db.connection import now_iso
from flowgate.workspace.document.core.constants import NON_SLOT_WORKFLOW_TYPES
from flowgate.delivery.report.tr2 import service as tr2_service
from flowgate.delivery.report.tr2.errors import TR2_ERRORS, error_payload
from flowgate.infra.storage import paths as storage_paths
from flowgate.delivery.gate.merge import review as git_service
from flowgate.delivery.report.commit import commit as tr_commit_service
from flowgate.delivery.report.commit import scope as tr_scope_service
from flowgate.workspace.document.core.mutation_policy import MutationPolicyError, human_principal

from flowgate.flow.workflow.pipeline.service import (
    PermissionError as WFPermissionError,
    TransitionError,
    WorkflowSlotConflictError,
    enrich_rejection_history_provenance,
    register_workflow_result,
    transition_document,
    transition_document_review,
)
from flowgate.flow.workflow.pipeline.prompt_copy import build_prompt
from flowgate.flow.workflow.pipeline.routes_common import (
    DocumentBodyRequest, DocumentTransitionRequest, OrphanRecoveryRequest, RegisterResultBodyRequest,
    _doc_project, _guard_group_not_ai_running, _guard_group_not_disposed, _member_permissions,
    _parse_rejection_history, _project_permissions, router, rpc_router,
)


@router.post("/documents/transitions/{action}")
def document_transition_rpc(
    action: str,
    body: DocumentBodyRequest,
    current_user: dict = Depends(get_current_user),
) -> dict[str, Any]:
    return document_transition_endpoint(
        body.doc_id,
        action,
        DocumentTransitionRequest(comment=body.comment, expected_revision=body.expected_revision,
                                  request_key=body.request_key,
                                  expected_command_admission_fingerprint=body.expected_command_admission_fingerprint),
        current_user,
    )


class ApprovalJobActionRequest(BaseModel):
    doc_id: str


@router.post("/documents/approval-jobs/{job_id}/{action}")
def approval_job_action_rpc(
    job_id: str, action: str, body: ApprovalJobActionRequest,
    current_user: dict = Depends(get_current_user),
):
    """Discard means safe freeze release; rejudge keeps this job's evidence."""
    from flowgate.delivery.gate.publish import approval as ap
    from flowgate.delivery.gate.jobs import store as jobs

    if "document.approve" not in _project_permissions(current_user, _doc_project(body.doc_id)):
        raise HTTPException(status_code=403, detail="document.approve permission required.")
    if action not in ("cancel", "discard", "rejudge"):
        raise HTTPException(status_code=422, detail="Unknown approval job action.")
    doc = db_docs.get_by_id(body.doc_id)
    job = jobs.get_job(job_id)
    if doc is None or job is None or job.get("kind") != ap.KIND:
        raise HTTPException(status_code=404, detail="Approval document or job not found.")
    if (job.get("group_id") != doc.get("group_id")
            or job.get("project_id") != doc.get("project_id")
            or ap._payload(job).get("doc_id") != body.doc_id):
        raise HTTPException(status_code=409, detail="approval_job_document_mismatch")
    _guard_group_not_disposed(doc, body.doc_id)
    if action == "rejudge" or (action == "discard" and job.get("status") == "recovery_required"
                               and job.get("release_intent")):
        # An existing release keeps its recorded outcome and bounded retry counter.
        accepted = jobs.request_approval_rejudge(job_id)
    else:
        result = jobs.request_cancel(job_id, by=current_user["user_id"])
        accepted = result in (jobs.CANCELLED, jobs.CANCEL_PENDING)
    fresh = jobs.get_job(job_id) or job
    ap.notify_progress(fresh)
    return JSONResponse(status_code=202 if accepted else 409, content={
        "ok": accepted, "job": ap.job_view(fresh),
        **({} if accepted else {"error": {"code": "approval_job_not_actionable"}}),
    })


# sync DB/git work only — plain `def` runs in the
# threadpool instead of blocking the event loop.
@router.post("/documents/workflow/finalize")
def finalize_workflow_endpoint(
    body: DocumentBodyRequest,
    current_user: dict = Depends(get_current_user),
) -> dict[str, Any]:
    """Final approval (the AC step): move the group's R/B workflow root from
    wf_in_progress → wf_done.

    This is NOT a document review transition — AC is not a persisted document.
    The root document's workflow is finalized only after every workflow-step
    document in the group is approved (i.e. the computed head is AC).
    """
    user_permissions = _project_permissions(current_user, _doc_project(body.doc_id))
    if "document.approve" not in user_permissions:
        raise HTTPException(status_code=403, detail="document.approve permission required")

    doc = db_docs.get_by_id(body.doc_id)
    if not doc:
        raise HTTPException(status_code=404, detail=f"Document not found: {body.doc_id}")
    project_id = doc.get("project_id")
    group_id = doc.get("group_id")
    if not project_id or not group_id:
        raise HTTPException(status_code=400, detail="Document has no project/group")

    _guard_group_not_disposed(doc, body.doc_id)
    _guard_group_not_ai_running(doc, body.doc_id)

    # Resolve the group's workflow-root document.
    if doc.get("type_code") in {"R", "B"}:
        root_doc = doc
    else:
        group_docs = db_docs.list_documents(
            project_id=project_id, group_id=group_id, limit=200
        )
        roots = [item for item in group_docs if item.get("type_code") in {"R", "B"}]
        roots.sort(key=lambda item: (item.get("seq") or 0, item.get("doc_id") or ""))
        root_doc = roots[0] if roots else None
    if not root_doc:
        raise HTTPException(status_code=404, detail="Workflow root document not found for group")

    # Guard: every workflow-step doc must be approved (head must be AC).
    group_docs = db_docs.list_documents(project_id=project_id, group_id=group_id, limit=100)
    NON_HEAD = {"R", "B", "Q"}
    APPROVED = {"approved", "wf_done"}
    pending = [
        c for c in group_docs
        if c.get("type_code") not in NON_HEAD
        and c.get("doc_review_status") not in APPROVED
    ]
    if pending:
        raise HTTPException(status_code=409, detail="Not all workflow steps are approved")

    if root_doc.get("doc_review_status") == "wf_done":
        return {"document": root_doc}  # idempotent

    scope = tr_scope_service.evaluate_group_unreported(project_id, group_id)
    if scope.get("blocking"):
        work_base_error = scope.get("work_base_error") or {}
        raise HTTPException(
            status_code=409,
            detail={
                "code": work_base_error.get("code") or scope.get("reason"),
                "message": (
                    "Final approval is blocked because this group's work-base commit "
                    "is not verified, so its real change set cannot be measured. An "
                    "administrator must confirm the work-base commit first."
                ),
                "details": work_base_error.get("details") or {},
            },
        )
    unresolved = scope.get("unreported") or []
    if unresolved:
        limit = tr_scope_service.FINALIZE_UNREPORTED_LIST_MAX
        raise HTTPException(
            status_code=409,
            detail={
                "code": "unresolved_unreported_changes",
                "message": (
                    "Final approval is blocked because actual worktree changes remain "
                    "unreported. Investigate EACH path. If it is intended output, submit "
                    "a new TR/TS that reports it; if it is unnecessary or accidental, "
                    "remove or revert it in a new TR/TS. After that document passes review "
                    "and the path is no longer unresolved, retry final approval."
                ),
                "unresolved_count": len(unresolved),
                "unresolved": unresolved[:limit],
                "truncated": len(unresolved) > limit,
            },
        )

    updated = db_docs.update(root_doc["doc_id"], {"doc_review_status": "wf_done"})
    # same eager realization as the AC-approve cascade — emit the
    # git_pending_changed SSE at final-approval time. Never raises.
    git_service.realize_wf_done_transition(group_id)
    return {"document": updated or root_doc}


@router.post("/documents/register_result", status_code=201)
async def register_document_result_rpc(
    body: RegisterResultBodyRequest,
    current_user: dict = Depends(get_current_user),
) -> dict[str, Any]:
    return await register_document_result_endpoint(
        body.doc_id,
        DocumentTransitionRequest(),
        current_user,
    )


@rpc_router.get("/documents/prompt")
def document_prompt_rpc(
    doc_id: str = Query(...),
    current_user: dict = Depends(get_current_user),
) -> dict[str, Any]:
    return document_prompt_endpoint(doc_id, current_user)


@router.post("/documents/{doc_id}/transitions/{action}")
def document_transition_endpoint(
    doc_id: str,
    action: str,
    body: DocumentTransitionRequest = DocumentTransitionRequest(),
    current_user: dict = Depends(get_current_user),
) -> dict[str, Any]:
    """Transition the document state (CAS pattern).

    action: submit | approve | reject | cancel | resubmit | redraft | close
    Permission: varies by action.
    """
    user_permissions = _member_permissions(current_user, _doc_project(doc_id))
    _guard_group_not_disposed(db_docs.get_by_id(doc_id), doc_id)
    try:
        result = transition_document(
            doc_id=doc_id,
            action=action,
            actor_user_id=current_user["user_id"],
            user_permissions=user_permissions,
            comment=body.comment,
        )
    except ValueError as exc:
        # Missing document or missing comment
        detail = str(exc)
        status_code = 404 if "not found" in detail else 400
        raise HTTPException(status_code=status_code, detail=detail)
    except WFPermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except TransitionError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"document": result}


@router.post("/documents/{doc_id}/workflow/recover")
def recover_orphaned_workflow_document_endpoint(
    doc_id: str,
    body: OrphanRecoveryRequest = OrphanRecoveryRequest(),
    current_user: dict = Depends(get_current_user),
) -> dict[str, Any]:
    """Attach an orphaned document to a compatible empty workflow slot.

    item_seq defaults to the group's effective head. Reattachment changes
    workflow progression, so it deliberately reuses document.approve.
    """
    doc = db_docs.get_by_id(doc_id)
    if doc is None:
        raise HTTPException(status_code=404, detail=f"Document not found: {doc_id}")

    _guard_group_not_disposed(doc, doc_id)
    _guard_group_not_ai_running(doc, doc_id)
    if "document.approve" not in _project_permissions(current_user, _doc_project(doc_id)):
        raise HTTPException(
            status_code=403,
            detail="document.approve permission required to recover an orphaned document.",
        )

    type_code = str(doc.get("type_code") or "").upper()
    if type_code in NON_SLOT_WORKFLOW_TYPES:
        raise MutationPolicyError(
            409,
            "slot_type_not_recoverable",
            f"Document type {type_code} is not a recoverable workflow slot type.",
        )

    if not db_wfseq.is_orphaned_workflow_member(doc_id):
        raise MutationPolicyError(
            409,
            "not_orphaned",
            f"Document {doc_id} is not an orphaned workflow member.",
        )

    group_id = doc.get("group_id")
    project_id = doc.get("project_id")
    if not group_id or not project_id:
        raise MutationPolicyError(
            409,
            "no_group_or_project",
            "The orphaned document has no group or project and cannot be recovered.",
        )

    target = None
    if body.item_seq is None:
        target = db_wfseq.get_pending_head_by_group(group_id, project_id)
    else:
        sequence = db_wfseq.find_sequence_by_group_root(group_id)
        if sequence is not None:
            target = next(
                (
                    item for item in (db_wfseq.get_sequence_items(sequence["id"]) or [])
                    if item.get("item_seq") == body.item_seq
                ),
                None,
            )

    if target is None:
        requested = "the current workflow head" if body.item_seq is None else f"item_seq={body.item_seq}"
        raise MutationPolicyError(
            409,
            "no_available_slot",
            f"Cannot recover {doc_id}: {requested} does not identify an available slot.",
        )
    if target.get("result_doc_id"):
        raise MutationPolicyError(
            409,
            "slot_occupied",
            (
                f"Cannot recover {doc_id}: workflow slot item_seq={target.get('item_seq')} "
                f"is already filled by {target.get('result_doc_id')}."
            ),
        )

    expected_type = str(target.get("type") or "").upper()
    actual_type = str(doc.get("type_code") or "").upper()
    if expected_type != actual_type:
        raise MutationPolicyError(
            409,
            "slot_type_mismatch",
            (
                f"Cannot recover {doc_id}: workflow slot item_seq={target.get('item_seq')} "
                f"expects type {expected_type}, but the document type is {actual_type}."
            ),
        )

    file_path = doc.get("file_path")
    if not file_path:
        raise MutationPolicyError(
            409,
            "no_file_path",
            f"Cannot recover {doc_id}: the document has no registered file path.",
        )

    # the occupancy check above reads the slot, this claims it, and between
    # the two another registration can land. register_workflow_result refuses to evict
    # in that case; surface the refusal as the same 409 the pre-check would have given
    # instead of a 500. The pre-check stays — it answers before any write and can name
    # item_seq, which the exception (slot id only) cannot.
    try:
        registered = register_workflow_result(
            item_id=target["id"],
            registered_path=storage_paths.to_storage_relative(file_path, project_id),
            registered_doc_id=doc_id,
            registered_at=now_iso(),
            actor_user_id=current_user["user_id"],
        )
    except WorkflowSlotConflictError as exc:
        raise MutationPolicyError(
            409,
            "slot_occupied",
            (
                f"Cannot recover {doc_id}: workflow slot item_seq={target.get('item_seq')} "
                f"is already filled by {exc.existing_doc_id}."
            ),
        ) from exc
    return {
        "document": registered,
        "item_seq": target.get("item_seq"),
        "recovered": True,
    }


@router.post("/documents/{doc_id}/review_transitions/{action}")
async def document_review_transition_endpoint(
    doc_id: str,
    action: str,
    body: DocumentTransitionRequest = DocumentTransitionRequest(),
    current_user: dict = Depends(get_current_user),
    request: Request = None,
) -> dict[str, Any]:
    """Transition the document review state (doc_review_status column).

    action: approve | reject | mark_revised
    Permission: approve → document.approve, reject → document.reject, mark_revised → document.update
    M026 §8-1.
    """
    # the transition + AC cascade are sync DB/git
    # work — run them in the threadpool so a slow transition cannot stall the
    # event loop. Only the SSE broadcast below needs the loop; HTTPExceptions
    # raised inside the closure propagate unchanged through run_sync.
    def _transition_sync():
        user_permissions = _member_permissions(current_user, _doc_project(doc_id))
        # task 4: pipeline_service's approval-rejection messages (empty body /
        # "not the current workflow head") became ko/en/ja dictionaries, and this is the
        # human approve/reject path — the one surface where a reviewer actually reads
        # them. Without this hop the dictionary would exist with nothing selecting a
        # branch. `request` is optional (older tests and the git-action RPC call this
        # function directly), and an absent header keeps the previous "ko".
        locale = (request.headers.get("x-locale") if request is not None else None) or "ko"

        # Capture the pre-transition state for SSE emission
        prev_doc = db_docs.get_by_id(doc_id)
        prev_review_status = prev_doc.get("doc_review_status") if prev_doc else None

        _guard_group_not_disposed(prev_doc, doc_id)
        _guard_group_not_ai_running(prev_doc, doc_id)

        # Git-active AC approval is owned by the RPC orchestrator above.  The
        # path-shaped legacy endpoint has no git_action field and must not bypass
        # finalize-before-approval by approving the document directly.
        #
        # git-active alone used to be enough to demand git_action, which
        # blocked approval for groups whose worktree is still registered but that
        # provably have nothing left to merge/push (no-work / already-applied).
        # group_finalize_is_noop() is the same real-Git-state judgment the finalize
        # panel/gate already use -- only require
        # git_action when there is an actual pending choice.
        if action == "approve" and str((prev_doc or {}).get("type_code") or "").upper() == "AC":
            group_id = (prev_doc or {}).get("group_id") or ""
            project_id = group_id.split(".", 1)[0] if group_id else ""
            cfg = git_service.db_git.get_config(project_id) if project_id else None
            state = git_service.db_git.get_state(group_id) if group_id else None
            if (
                cfg and cfg.get("enabled") and state and state.get("worktree_registered")
                and not git_service.group_finalize_is_noop(group_id)
            ):
                raise HTTPException(
                    status_code=422,
                    detail="git_action is required for final approval of a git-active group",
                )

        try:
            result = transition_document_review(
                doc_id=doc_id,
                action=action,
                actor_user_id=current_user["user_id"],
                user_permissions=user_permissions,
                comment=body.comment,
                locale=locale,
                mutation_principal=human_principal(current_user),
                expected_revision=body.expected_revision,
                request_key=body.request_key,
                expected_command_admission_fingerprint=body.expected_command_admission_fingerprint,
            )
        except (tr2_service.Tr2ValidationError, MutationPolicyError):
            raise
        except ValueError as exc:
            detail = str(exc)
            status_code = 404 if "not found" in detail else 400
            raise HTTPException(status_code=status_code, detail=detail)
        except WFPermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc))
        except TransitionError as exc:
            raise HTTPException(status_code=409, detail=str(exc))
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc))

        # AC (final approval) approval finalizes the group's R/B workflow (wf_done).
        if action == "approve" and (result or {}).get("type_code") == "AC":
            try:
                project_id = result.get("project_id")
                group_id = result.get("group_id")
                if project_id and group_id:
                    group_docs = db_docs.list_documents(
                        project_id=project_id, group_id=group_id, limit=200
                    )
                    roots = [item for item in group_docs if item.get("type_code") in {"R", "B"}]
                    roots.sort(key=lambda item: (item.get("seq") or 0, item.get("doc_id") or ""))
                    if roots:
                        db_docs.update(roots[0]["doc_id"], {"doc_review_status": "wf_done"})
                        # realize the git none→awaiting_choice transition
                        # NOW so the header badge SSE (git_pending_changed) fires at
                        # approval time instead of on the next status query. Never raises.
                        git_service.realize_wf_done_transition(group_id)
            except Exception:
                pass

        # a Graph-owned Flow hands the decision to the result binder.
        from flowgate.flow.graph.http import v01_contact as _graph_contact
        _graph_contact.after_review_decided((result or {}).get("group_id"), doc_id, action)

        # K1 — TR approval commit point. It belongs here for three reasons:
        #   * The approval transition is already committed to the DB (pipeline_service does not open
        #     its own transaction). Approval therefore stands regardless of what Git does.
        #   * This closure already runs inside anyio.to_thread, so synchronous Git commands cannot
        #     block the event loop; no additional to_thread wrapper is needed.
        #   * Both path-based and RPC approvals converge here, so one line covers both surfaces.
        # The hook itself checks whether this is a TR and Git is enabled, and never raises.
        tr_commit = (
            tr_commit_service.on_document_approved(doc_id, result)
            if action == "approve" else None
        )

        return prev_review_status, result, tr_commit

    try:
        prev_review_status, result, tr_commit = await anyio.to_thread.run_sync(_transition_sync)
    except tr2_service.Tr2ValidationError as exc:
        return JSONResponse(status_code=TR2_ERRORS[exc.code].http_status,
                            content=error_payload(exc.code, details=exc.details))
    except MutationPolicyError as exc:
        return JSONResponse(status_code=exc.status_code, content=exc.body())

    # SSE broadcast
    try:
        from flowgate.infra.events.publisher import broadcast_event, FlowEvent
        from flowgate.infra.events.event_types import EventType
        payload: dict[str, Any] = {
            "doc_id": doc_id,
            "prev_status": prev_review_status,
            "next_status": result.get("doc_review_status"),
            "rejection_reason": body.comment if action == "reject" else None,
            # DocHeader's fg:doc_review_status_changed listener replaces
            # the open tab's whole (already-enriched, from GET /document) rejection_history
            # array with whatever this payload carries -- enrich here too, the same way
            # GET /document does.
            "rejection_history": enrich_rejection_history_provenance(
                _parse_rejection_history(result.get("rejection_history"))
            ),
        }
        # the strip marker and the Git panel repaint off this event,
        # so the commit result rides along instead of forcing a poll. Only present on a
        # TR approval — every other event stays byte-identical.
        if tr_commit is not None:
            payload["metadata"] = {"tr_commit": tr_commit}
        await broadcast_event(FlowEvent(
            event_type=EventType.DOC_REVIEW_STATUS_CHANGED,
            payload=payload,
            audience="*",
            doc_id=doc_id,
            project=result.get("project_id"),
        ))
    except Exception:
        pass  # SSE emission failure does not affect the transition result

    # the key exists only for a TR approval. A non-TR approval response is
    # byte-identical to what it was before this feature, so no existing caller changes.
    if tr_commit is not None:
        return {"document": result, "tr_commit": tr_commit}
    return {"document": result}


@router.post("/documents/{doc_id}/register_result", status_code=201)
async def register_document_result_endpoint(
    doc_id: str,
    body: DocumentTransitionRequest = DocumentTransitionRequest(),
    current_user: dict = Depends(get_current_user),
) -> dict[str, Any]:
    """Register a workflow result + automatically transition a rejected document to 'revised'.

    Re-registering a result for a document in rejected state automatically
    transitions doc_review_status to 'revised'.
    """
    from flowgate.infra.db.connection import now_iso as _now_iso
    from flowgate.flow.workflow.repository import workflow_sequences as _db_wseq

    # permission check, result registration and the
    # auto submit transition are sync DB work — run them in the threadpool so
    # they cannot stall the event loop. Only the SSE broadcast below needs the
    # loop; HTTPExceptions raised inside the closure propagate through run_sync.
    def _register_sync():
        user_permissions = _project_permissions(current_user, _doc_project(doc_id))
        if "document.update" not in user_permissions and "own.draft" not in user_permissions:
            raise HTTPException(status_code=403, detail="document.update or own.draft permission required.")

        doc = db_docs.get_by_id(doc_id)
        if not doc:
            raise HTTPException(status_code=404, detail=f"Document not found: {doc_id}")

        # (6th pass): register_result mutates the document
        # (register_workflow_result + rejected->revised transition). A disposed (DC)
        # group must not accept result re-registration that flips review_status. This
        # endpoint lives in workflow.py, so documents.py's _reject_if_group_disposed
        # never covered it — the exact gap the review flagged. Fails open for live groups.
        _guard_group_not_disposed(doc, doc_id)
        _guard_group_not_ai_running(doc, doc_id)

        # Look up the workflow sequence and head item (item_id required)
        seq = _db_wseq.get_sequence_by_doc_id(doc_id)
        if not seq:
            raise HTTPException(status_code=404, detail="Workflow sequence not found.")
        head_item = _db_wseq.get_effective_head(seq["id"])
        if not head_item:
            raise HTTPException(status_code=404, detail="Workflow head item not found.")

        prev_review_status = doc.get("doc_review_status")
        result = register_workflow_result(
            item_id=head_item["id"],
            registered_path=doc.get("file_path") or "",
            registered_doc_id=doc_id,
            registered_at=_now_iso(),
            actor_user_id=current_user["user_id"],
        )

        # Route doc_review_status transitions through
        # transition_document_review() (single writer)
        next_review_status = prev_review_status
        try:
            _updated = transition_document_review(
                doc_id=doc_id,
                action="submit",
                actor_user_id=current_user["user_id"],
                user_permissions=user_permissions,
            )
            if _updated:
                next_review_status = _updated.get("doc_review_status", prev_review_status)
        except TransitionError:
            # submit transition not needed in the current state
            # (pending_review/revised, etc.) — normal path
            pass
        except Exception:
            pass

        return doc, prev_review_status, next_review_status, result

    doc, prev_review_status, next_review_status, result = await anyio.to_thread.run_sync(_register_sync)

    # Broadcast SSE when an automatic transition occurs
    if next_review_status != prev_review_status:
        try:
            from flowgate.infra.events.publisher import broadcast_event, FlowEvent
            from flowgate.infra.events.event_types import EventType
            await broadcast_event(FlowEvent(
                event_type=EventType.DOC_REVIEW_STATUS_CHANGED,
                payload={
                    "doc_id": doc_id,
                    "prev_status": prev_review_status,
                    "next_status": next_review_status,
                    "rejection_reason": None,
                },
                audience="*",
                doc_id=doc_id,
                project=doc.get("project_id"),
            ))
        except Exception:
            pass

    return {"document": result or doc}


@router.get("/documents/{doc_id}/prompt")
def document_prompt_endpoint(
    doc_id: str,
    current_user: dict = Depends(get_current_user),
) -> dict[str, Any]:
    """Generate the next-action prompt (D017 r1 §5, Hook §10).

    Permission: document.read
    Record the prompt_copied event (PM decision No.5).
    """
    user_permissions = _project_permissions(current_user, _doc_project(doc_id))
    if "document.read" not in user_permissions:
        raise HTTPException(status_code=403, detail="document.read permission required.")

    try:
        result = build_prompt(
            doc_id=doc_id,
            actor_user_id=current_user["user_id"],
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))
    return result
