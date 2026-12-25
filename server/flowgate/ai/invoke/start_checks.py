"""Checks of an AI run start that need the project, the caller's rights or the workflow; the first refusal answers."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from fastapi import Request
from fastapi.responses import JSONResponse

from flowgate.workspace.project.repository import projects as db_projects
from flowgate.account.identity.rbac.permission import has_permission
from flowgate.ai.groups import service as ai_group_service
from flowgate.delivery.gate.merge import review as git_service
from flowgate.ai.invoke.routes_support import (
    AiInvokeStartRequest, _TOKEN_SCOPE, _continuation_target_error, _validation_failed,
)
from flowgate.ai.invoke.start_fields import StartFields, workflow_decision_service


@dataclass(frozen=True)
class StartPlan:
    """The values of a start request that passed every check, handed to the steps after it."""
    body: AiInvokeStartRequest
    request: Request
    user_id: str
    group_id: str
    dirty: list
    locale: str
    is_continuous: bool
    token_scope: str
    continuation_auto_approve_item_seqs: list[int]
    continuation_review_count_overrides: Optional[dict]
    continuation_reviewer_overrides: Optional[dict]


def check_start(
    body: AiInvokeStartRequest, request: Request, auth: dict, fields: StartFields,
) -> JSONResponse | StartPlan:
    """The first refusal, or the plan of the start."""
    continuation_review_count_overrides = fields.continuation_review_count_overrides
    continuation_reviewer_overrides = fields.continuation_reviewer_overrides
    dirty: list = []

    if db_projects.get_by_id(body.project) is None:
        return JSONResponse(status_code=404, content={"code": "project_not_found",
                                                      "message": f"Project not found: {body.project}"})

    user_id = auth["issued_to"]
    if not (bool(auth.get("is_admin")) or has_permission(user_id, body.project, "project.run")):
        return JSONResponse(status_code=403, content={"code": "permission_denied",
                                                      "message": "project.run required"})

    # Empty work wins over admission state: there is nothing to delegate even if an
    # older run still exists. This ordering is part of the public error contract.
    if body.action_scope == "resolve_base_dirty":
        base_dirty = ((git_service.project_git_status(body.project).get("status") or {})
                      .get("base_dirty") or {})
        dirty = base_dirty.get("files") or []
        if not dirty:
            return JSONResponse(status_code=409, content={
                "code": "base_dirty_empty", "message": "No tracked base changes to resolve."})
        # #1: those files are a merge that is stopped on a conflict, not stray
        # edits — committing or discarding them would destroy the merge. Say so instead of
        # letting this fall through to a generic refusal further down.
        merge_in_progress = base_dirty.get("merge_in_progress")
        if merge_in_progress:
            return JSONResponse(status_code=409, content={
                "code": "base_dirty_merge_in_progress",
                "message": "The base checkout is mid-merge; resolve the conflict instead.",
                **{k: v for k, v in merge_in_progress.items() if v is not None},
            })

    if body.continuation_reworker_provider_id is not None:
        if body.mode != "continuous":
            return _validation_failed([{"loc": "continuation_reworker_provider_id", "msg": "requires continuous mode"}])
        # the requester's own runnable AI counts as available.
        if body.continuation_reworker_provider_id not in ai_group_service._available(user_id):
            return JSONResponse(status_code=422, content={"code": "reworker_unavailable",
                                                          "message": "The selected reworker is unavailable."})

    if body.requested_ai_group_id is not None:
        if body.mode != "continuous":
            return _validation_failed([{"loc": "requested_ai_group_id", "msg": "requires continuous mode"}])
        try:
            ai_group_service.validate_start(body.requested_ai_group_id, user_id)
        except ai_group_service.AIGroupError as exc:
            return JSONResponse(status_code=exc.status, content={"code": exc.code, "message": str(exc)})
        available = ai_group_service._available(user_id)
        if not body.provider_id:
            return JSONResponse(status_code=422, content={"code": "ai_group_work_executor_required",
                                                          "message": "A concrete provider_id is required."})
        concrete_ids = [body.provider_id]
        if body.continuation_reworker_provider_id:
            concrete_ids.append(body.continuation_reworker_provider_id)
        concrete_ids.extend((body.continuation_provider_overrides or {}).values())
        concrete_ids.extend((body.continuation_reviewer_overrides or {}).values())
        if any(provider_id not in available for provider_id in concrete_ids):
            return JSONResponse(status_code=422, content={"code": "ai_group_provider_unavailable",
                                                          "message": "A concrete provider is unavailable."})

    # Needs the DB, so it runs after the cheap field checks above.
    if (
        body.mode == "continuous"
        and body.action_scope != "workflow_decide"
        and body.doc_ref
        and body.continuation_target_seq is not None
    ):
        target_error = _continuation_target_error(body.doc_ref, body.continuation_target_seq)
        if target_error:
            return _validation_failed([target_error])

    # this is the FRESH client request naming the selection — the entry
    # point where the full 422 validation (including "already done") runs. workflow_decide
    # is excluded: no item_seq exists before the decision.
    continuation_auto_approve_item_seqs: list[int] = []
    if body.mode == "continuous" and body.action_scope != "workflow_decide":
        try:
            continuation_auto_approve_item_seqs = (
                workflow_decision_service.normalize_continuation_auto_approve_item_seqs(
                    body.continuation_auto_approve_item_seqs
                )
            )
            if body.doc_ref and continuation_auto_approve_item_seqs:
                workflow_decision_service.validate_continuation_auto_approve_item_seqs(
                    continuation_auto_approve_item_seqs,
                    body.doc_ref,
                    body.continuation_target_seq,
                )
        except ValueError as exc:
            return _validation_failed([{
                "loc": "continuation_auto_approve_item_seqs", "msg": str(exc),
            }])

    # The sequence-aware half of review validation. Needs the DB, so it runs
    # after the cheap checks and after the auto-approve selection is
    # normalized — eligibility reads BOTH, because which steps have worker output depends on
    # the instruction mode this very request is asking for.
    if body.mode == "continuous" and body.action_scope != "workflow_decide":
        if body.doc_ref and continuation_review_count_overrides:
            try:
                workflow_decision_service.validate_continuation_review_item_seqs(
                    continuation_review_count_overrides,
                    body.doc_ref,
                    body.continuation_target_seq,
                    instruction_mode=body.continuation_instruction_mode,
                    auto_approve_item_seqs=continuation_auto_approve_item_seqs,
                )
            except ValueError as exc:
                return _validation_failed([{
                    "loc": "continuation_review_count_overrides", "msg": str(exc),
                }])
        # A reviewer this project does not have fails VISIBLY on a fresh request instead of
        # switching silently: the pick exists to get the output read by someone else, and a
        # quiet substitution can land on self-review. Resume is the deliberate opposite
        # (ai_invoke_service._resumable_reviewer_overrides) — there is nobody left to ask.
        unavailable = workflow_decision_service.unavailable_reviewer_provider_ids(
            body.project, continuation_reviewer_overrides,
        )
        if unavailable:
            return JSONResponse(status_code=422, content={
                "code": "reviewer_unavailable",
                "message": "The selected reviewer is not enabled for this project.",
                "reviewer_provider_ids": unavailable,
            })

    if body.mode == "continuous" and body.action_scope == "workflow_decide" and continuation_reviewer_overrides:
        unavailable = workflow_decision_service.unavailable_reviewer_provider_ids(
            body.project, continuation_reviewer_overrides,
        )
        if unavailable:
            return JSONResponse(status_code=422, content={
                "code": "reviewer_unavailable",
                "message": "The selected reviewer is not enabled for this project.",
                "reviewer_provider_ids": unavailable,
            })

    return StartPlan(
        body=body,
        request=request,
        user_id=user_id,
        group_id=fields.group_id,
        dirty=dirty,
        locale=request.headers.get("x-locale") or "ko",
        is_continuous=body.mode == "continuous",
        token_scope=_TOKEN_SCOPE.get(body.action_scope, body.action_scope),
        continuation_auto_approve_item_seqs=continuation_auto_approve_item_seqs,
        continuation_review_count_overrides=continuation_review_count_overrides,
        continuation_reviewer_overrides=continuation_reviewer_overrides,
    )
