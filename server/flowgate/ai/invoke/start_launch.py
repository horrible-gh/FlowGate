"""Launch of an AI run start: the project lease, a chat press sent again, the start itself and its failures."""
from __future__ import annotations

import logging
import uuid

from fastapi import HTTPException
from fastapi.responses import JSONResponse

from flowgate.ai.invoke.repository import project_ai_leases as db_project_ai_leases
from flowgate.ai.invoke import service as ai_invoke_service
from flowgate.flow.graph.ports import graph_execution_hooks
from flowgate.delivery.gate.merge import review as git_service
from flowgate.account.identity.tokens import scratch as token_scratch
from flowgate.ai.invoke.routes_support import (
    AiInvokeStartRequest, _err, _operator_facing_api_base, _replayed_chat_start,
)
from flowgate.ai.invoke.start_checks import StartPlan
from flowgate.ai.invoke.start_fields import chat_start_requests
from flowgate.shared import ai_run_ports

logger = logging.getLogger("flowgate.ai.invoke.routes")


def _settling_start_claim(claim, user_id: str, body: "AiInvokeStartRequest"):
    """Wrap ``start_run`` so a reserved press records its outcome.

    Admitted -> later resends of the press get that run; refused or failed (any exception,
    including the HTTP refusals the route maps below) -> the press is forgotten, so a
    resend is an ordinary fresh request (a refused admission leaves nothing behind).
    No reservation -> ``start_run`` unchanged."""
    def wrap(start):
        if claim is None:
            return start
        doc_ref, request_id = body.doc_ref or "", body.client_request_id

        def run(**kwargs):
            try:
                # Admission checks this press's stop between its long steps.
                with chat_start_requests.admitting(user_id, doc_ref, request_id, claim.token):
                    result = start(**kwargs)
            except BaseException:
                ai_run_ports.chat_edge_allowance_start_failed(body.edge_allowance_id)
                if chat_start_requests.release(user_id, doc_ref, request_id, claim.token):
                    _spend_stopped_edit_once(user_id, kwargs["project_id"], kwargs["group_id"], body)
                raise
            run_id = str((result or {}).get("run_id") or "")
            if run_id:
                if chat_start_requests.complete(user_id, doc_ref, request_id, claim.token, run_id):
                    # B: the user stopped this press while it was being
                    # admitted. Its run is cancelled before this answer leaves, so the browser
                    # follows a run that is already stopping.
                    try:
                        ai_invoke_service.cancel_run(run_id)
                    except Exception:
                        logger.warning("chat start: cancel after admission failed run_id=%s", run_id,
                                       exc_info=True)
                    result = {**result, "status": "cancelling", "start_cancelled": True}
            else:
                chat_start_requests.release(user_id, doc_ref, request_id, claim.token)
            return result
        return run
    return wrap


def _spend_stopped_edit_once(user_id: str, project_id: str, group_id: str, body: "AiInvokeStartRequest") -> None:
    """The user stopped this press before it started: its edit-once is over. One that would have gone on with the
    edit-once of a blocked call spends nothing: the allowance is ready again, and so is that edit-once."""
    if not ai_run_ports.chat_edge_allowance_carries(body.edge_allowance_id):
        chat_start_requests.spend_stopped_edit_once(
            user_id, project_id, group_id, body.client_source_access_mode)


def prepare_launch(plan: StartPlan, continuous_first_hop: bool):
    """The answer when no run is to be started here, otherwise ``(project_lease_owner, start_claim)``."""
    body, request, user_id, group_id = plan.body, plan.request, plan.user_id, plan.group_id
    locale = plan.locale
    continuation_auto_approve_item_seqs = plan.continuation_auto_approve_item_seqs
    continuation_review_count_overrides = plan.continuation_review_count_overrides
    continuation_reviewer_overrides = plan.continuation_reviewer_overrides

    project_lease_owner = None
    if body.action_scope == "resolve_base_dirty":
        project_lease_owner = "acquiring:" + uuid.uuid4().hex
        existing = db_project_ai_leases.get_active(body.project)
        if existing or db_project_ai_leases.acquire(body.project, project_lease_owner) is None:
            existing = existing or db_project_ai_leases.get_active(body.project) or {}
            return JSONResponse(status_code=409, content={
                "code": "base_dirty_run_in_progress",
                "message": "A base-dirty AI run is already active for this project.",
                "run_id": existing.get("run_id"),
            })

    if body.action_scope == "resolve_conflict" and body.merge_id is not None:
        # This AI invocation is one of the exactly two
        # human-authenticated moments record_auto_authority may be called from — stamp
        # the session's auto_authority BEFORE the run starts, so the run's own eventual
        # resolve submission has nothing left to decide about it.
        try:
            git_service.record_auto_authority(group_id, int(body.merge_id), bool(body.auto))
        except git_service.GitServiceError as exc:
            return JSONResponse(status_code=exc.status, content={"code": exc.code, "message": exc.message})

    try:
        result = None
        if continuous_first_hop:
            # a head that is a reviewed WorkPlan N/T starts at its review
            # hop. The ordinary first hop would materialize it as pending_review and then
            # roll back on head_in_progress. None: nothing such waits -- start as before.
            result = ai_invoke_service.start_chain_at_instruction_review(
                project_id=body.project,
                group_id=group_id,
                doc_ref=body.doc_ref,
                target_seq=body.continuation_target_seq,
                issued_to=user_id,
                api_base_url=_operator_facing_api_base(request),
                locale=locale,
                instruction_mode=body.continuation_instruction_mode,
                auto_approve_item_seqs=continuation_auto_approve_item_seqs,
                review_count_overrides=continuation_review_count_overrides,
                reviewer_overrides=continuation_reviewer_overrides,
                provider_overrides=body.continuation_provider_overrides,
                base_provider_id=body.provider_id,
                provider_pinned=bool(body.provider_pinned),
                note_overrides=body.continuation_note_overrides,
                default_note=body.continuation_default_note,
                step_timeout_sec=body.continuation_step_timeout_sec,
                restart_max_attempts=body.continuation_restart_max_attempts,
            )
    except HTTPException as exc:
        return _err(exc)
    except ValueError as exc:
        return JSONResponse(status_code=409, content={
            "code": "workflow_decision_conflict", "message": str(exc)})
    if result is not None:
        return JSONResponse(status_code=200, content=result)

    # a resend of a press this server has already seen answers with what
    # the first request did, before anything of a second run is created.
    start_claim = None
    if body.client_request_id is not None:
        start_claim = chat_start_requests.claim(user_id, body.doc_ref or "", body.client_request_id)
        if start_claim.kind == chat_start_requests.STARTED:
            return JSONResponse(status_code=200, content=_replayed_chat_start(
                start_claim.run_id, body, group_id))
        if start_claim.kind == chat_start_requests.PENDING:
            return JSONResponse(status_code=409, content={
                "code": "start_pending",
                "message": "This AI call is still starting; ask again shortly.",
            })
        if start_claim.kind == chat_start_requests.CANCELLED:
            # B: the user stopped this press before it reached admission.
            _spend_stopped_edit_once(user_id, body.project, group_id, body)
            return JSONResponse(status_code=409, content={
                "code": "start_cancelled",
                "message": "This AI call was stopped before it started.",
            })
        # after the resend check: a resend of the press that took the allowance is told its run above.
        if body.edge_allowance_id is not None:
            try:
                ai_run_ports.chat_edge_allowance_check(body.edge_allowance_id, body.doc_ref, user_id)
            except BaseException as exc:
                chat_start_requests.release(user_id, body.doc_ref or "", body.client_request_id, start_claim.token)
                if isinstance(exc, HTTPException):
                    return _err(exc)
                raise
    return project_lease_owner, start_claim


def launch(plan: StartPlan, mention_builder, issue_builder, project_lease_owner, start_claim) -> JSONResponse:
    """Start the run and answer; a failed start gives back what this request holds."""
    body, request, user_id, group_id = plan.body, plan.request, plan.user_id, plan.group_id
    locale, is_continuous, token_scope = plan.locale, plan.is_continuous, plan.token_scope
    continuation_auto_approve_item_seqs = plan.continuation_auto_approve_item_seqs
    continuation_review_count_overrides = plan.continuation_review_count_overrides
    continuation_reviewer_overrides = plan.continuation_reviewer_overrides

    recovery_exec_id = None
    try:
        # an explicit legacy-result re-review first proves its original
        # attribution and binds a real review assignment/execution atomically.
        if body.document_review_loop and body.action_scope == "review":
            recovery_exec_id = graph_execution_hooks.call(
                "request_result_recovery", body.project, group_id, body.doc_ref, user_id,
                body.document_review_loop.dict())
        start = ai_invoke_service.start_run
        if body.action_scope == "resolve_conflict" and body.merge_id is not None:
            # Track a manual resolution so the server can continue while conflicts remain.
            from flowgate.delivery.gate.merge import resolver_continue
            start = resolver_continue.human_started(
                start, provider_id=body.provider_id, user_id=user_id, locale=locale, messages=body.messages)
        result = _settling_start_claim(start_claim, user_id, body)(start)(
            project_id=body.project,
            module=body.module,
            group_id=group_id,
            doc_ref=(body.project if body.action_scope == "resolve_base_dirty" else body.doc_ref or ""),
            action_scope=token_scope,
            mode=body.mode,
            continuation_target_seq=body.continuation_target_seq,
            continuation_review_mode=body.continuation_review_mode,
            continuation_instruction_mode=body.continuation_instruction_mode,
            continuation_locale=locale if is_continuous else None,
            issued_to=user_id,
            api_base_url=_operator_facing_api_base(request),
            mention_builder=mention_builder,
            # The service computes the durable baseline and selects review vs rework before resolving the chain.
            provider_id=body.provider_id,
            requested_ai_group_id=body.requested_ai_group_id,
            provider_pinned=body.provider_pinned,
            continuation_reworker_provider_id=body.continuation_reworker_provider_id,
            issue_builder=issue_builder,
            merge_id=body.merge_id,
            continuation_provider_overrides=body.continuation_provider_overrides,
            continuation_default_note=body.continuation_default_note,
            continuation_note_overrides=body.continuation_note_overrides,
            continuation_auto_approve_item_seqs=continuation_auto_approve_item_seqs,
            continuation_step_timeout_sec=body.continuation_step_timeout_sec,
            continuation_restart_max_attempts=body.continuation_restart_max_attempts,
            # Already normalized above: keys unified to strings, count 0 and orphan reviewers
            # dropped, empty maps folded to None. start_run stores them on the run only for
            # mode="continuous", so the single / workflow_decide paths keep passing None.
            continuation_review_count_overrides=continuation_review_count_overrides,
            continuation_reviewer_overrides=continuation_reviewer_overrides,
            graph_exec_id=recovery_exec_id,
            document_review_loop=(body.document_review_loop.dict() if body.document_review_loop else None),
            review_intent=(body.review_intent if body.action_scope == "review" else None),
            capability_warning_ack=body.capability_warning_ack,
            client_provider_origin=body.client_provider_origin,
            client_device=body.client_device,
            client_source_access_mode=body.client_source_access_mode,
            **({"edge_allowance_id": body.edge_allowance_id} if body.edge_allowance_id is not None else {}),
        )
    except HTTPException as exc:
        if recovery_exec_id:
            graph_execution_hooks.call("start_failed", recovery_exec_id, RuntimeError("explicit_review_start_failed"))
        if project_lease_owner:
            db_project_ai_leases.release(body.project, project_lease_owner)
        return _err(exc)
    except LookupError as exc:
        if recovery_exec_id:
            graph_execution_hooks.call("start_failed", recovery_exec_id, RuntimeError("explicit_review_start_failed"))
        if project_lease_owner:
            db_project_ai_leases.release(body.project, project_lease_owner)
        return JSONResponse(status_code=404, content={
            "code": "workflow_decision_unavailable", "message": str(exc)})
    except token_scratch.TokenScratchStorageUnsafe:
        if recovery_exec_id:
            graph_execution_hooks.call("start_failed", recovery_exec_id, RuntimeError("explicit_review_start_failed"))
        if project_lease_owner:
            db_project_ai_leases.release(body.project, project_lease_owner)
        return JSONResponse(status_code=409, content={
            "code": "token_scratch_storage_unsafe",
            "message": "The configured storage root is unsafe. Ask an administrator to correct it, then retry."})
    except ValueError as exc:
        if project_lease_owner:
            db_project_ai_leases.release(body.project, project_lease_owner)
        return JSONResponse(status_code=409, content={
            "code": "workflow_decision_conflict", "message": str(exc)})
    except Exception:
        # (rejection 1-2): the three handlers above name the failures
        # start_run is EXPECTED to raise. Anything else is a defect, and the one thing
        # that must not outlive it is the project admission lease this request took a
        # few lines up: a raw IntegrityError from the group-lease insert left it behind
        # on every press, so a single 500 turned into "this project's AI cleanup is
        # already running" for the next two minutes with nothing the operator could do
        # about it. Release, then re-raise so the defect is still reported and logged.
        if project_lease_owner:
            db_project_ai_leases.release(body.project, project_lease_owner)
        raise
    if body.action_scope == "resolve_base_dirty":
        run_id = str(result.get("run_id") or "")
        if not run_id:
            # (rejection 2): nothing to activate, so nothing stole the
            # acquiring row either -- it is still this request's, and this request is
            # refusing. Leaving it behind is what made one failed press read as "this
            # project's AI cleanup is already running" until the 120s TTL expired.
            db_project_ai_leases.release(body.project, project_lease_owner)
            return JSONResponse(status_code=409, content={"code": "run_lease_lost", "message": "Project run lease was lost."})
        if db_project_ai_leases.activate(body.project, project_lease_owner, run_id) is None:
            # activate answering None means the acquiring row is no longer
            # this owner's -- another start replaced it. Cancel our own run and leave that
            # row alone; releasing here would delete the lease that is guarding it.
            ai_invoke_service.cancel_run(run_id, user_id=user_id, is_admin=True)
            return JSONResponse(status_code=409, content={"code": "run_lease_lost", "message": "Project run lease was lost."})
        result.update({"group_id": None, "doc_ref": "", "docs_target": 0})
    return JSONResponse(status_code=200, content=result)
