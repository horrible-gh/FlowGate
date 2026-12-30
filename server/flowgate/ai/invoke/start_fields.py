"""Field checks of an AI run start: everything that can be judged without the database."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from fastapi.responses import JSONResponse

from flowgate.ai.invoke import service as ai_invoke_service
from flowgate.interaction.chat.runtime import start_requests as chat_start_requests
from flowgate.account.identity.tokens import service as token_service
from flowgate.flow.workflow.decision import service as workflow_decision_service
from flowgate.ai.providers import execution_policy as ai_execution_policy_service
from flowgate.shared.id_validators import (
    validate_doc_id,
    validate_group_id,
    validate_project_id,
)
from flowgate.ai.invoke.routes_support import (
    AiInvokeStartRequest, CLIENT_PROVIDER_ORIGINS, PENDING_MESSAGE_SEQS_MAX, _ALLOWED_SCOPES, _validation_failed,
)


@dataclass(frozen=True)
class StartFields:
    """What the field checks work out for the steps after them."""
    group_id: str
    continuation_review_count_overrides: Optional[dict]
    continuation_reviewer_overrides: Optional[dict]


def check_fields(body: AiInvokeStartRequest, auth: dict) -> JSONResponse | StartFields:
    """Every field error of the request in one answer, or the normalized values."""
    errors: list[dict] = []
    loop = body.document_review_loop
    if loop is not None:
        # 'rework' is the rejected-state entry's scope (both
        # entry points open with action_scope='rework' — see AiInvokeDialog.vue's
        # reviewLoopAvailable comment). compute_review_baseline() (admission.py) still decides
        # the first hop from the document's own status, unchanged — this only widens WHICH
        # entry scopes may request the loop at all.
        if body.action_scope not in ("review", "rework"):
            errors.append({"loc": "document_review_loop", "msg": "requires action_scope=review or rework"})
        if body.mode != "single":
            errors.append({"loc": "document_review_loop", "msg": "requires mode=single"})
        if not body.doc_ref:
            errors.append({"loc": "doc_ref", "msg": "required for document_review_loop"})
        if body.continuation_review_count_overrides is not None or body.continuation_reviewer_overrides is not None:
            errors.append({"loc": "document_review_loop", "msg": "cannot be combined with continuation review overrides"})
        if body.provider_id is not None or body.provider_pinned not in (None, False):
            errors.append({"loc": "provider_id", "msg": "top-level provider selection is not allowed with document_review_loop"})
        allowed = {
            # the ceiling is dynamic; SSOT is
            # ai_execution_policy_service.repeat_count_choices, not a literal set here.
            # "failure_restart_max_attempts" widens on purpose — the review said failure
            # restart shares the SAME [-1, 0, 1..max] shape as every other repeat count.
            "review_count": set(ai_execution_policy_service.repeat_count_choices(allow_zero=False, user_id=auth.get("issued_to"))),
            "review_criteria": {"document_type_default", "last_rejection_only"},
            "rework_timeout_sec": {1800, 3600, 7200},
            "failure_restart_max_attempts": set(
                ai_execution_policy_service.repeat_count_choices(allow_zero=True, user_id=auth.get("issued_to"))
            ),
            "total_timeout_sec": {3600, 7200, 14400},
        }
        for field, choices in allowed.items():
            if getattr(loop, field) not in choices:
                errors.append({"loc": f"document_review_loop.{field}", "msg": f"must be one of {sorted(choices, key=str)}"})
        if not loop.reviewer_provider_id.strip() or not loop.rework_provider_id.strip():
            errors.append({"loc": "document_review_loop", "msg": "both stage providers are required"})
    if body.mode not in ("single", "continuous"):
        errors.append({"loc": "mode", "msg": "must be single or continuous"})
    if body.action_scope not in _ALLOWED_SCOPES:
        errors.append({"loc": "action_scope", "msg": f"must be one of {', '.join(_ALLOWED_SCOPES)}"})
    if body.review_intent not in ("normal", "rerun"):
        errors.append({"loc": "review_intent", "msg": "must be normal or rerun"})
    if body.action_scope != "review" and body.review_intent != "normal":
        errors.append({"loc": "review_intent", "msg": "rerun is only available for review"})
    if body.mode == "continuous" and body.action_scope not in ("new", "edit", "workflow_decide"):
        errors.append({"loc": "mode", "msg": "continuous mode is not available for this action_scope"})
    if body.mode == "continuous" and body.continuation_target_seq is None:
        errors.append({"loc": "continuation_target_seq", "msg": "required for continuous mode"})
    if body.continuation_step_timeout_sec is not None and not (
        ai_invoke_service.STEP_TIMEOUT_MIN_SEC
        <= body.continuation_step_timeout_sec
        <= ai_invoke_service.STEP_TIMEOUT_MAX_SEC
    ):
        errors.append({
            "loc": "continuation_step_timeout_sec",
            "msg": f"must be between {ai_invoke_service.STEP_TIMEOUT_MIN_SEC} and "
                   f"{ai_invoke_service.STEP_TIMEOUT_MAX_SEC} seconds",
        })
    restart_max_attempts_choices = ai_invoke_service.restart_max_attempts_choices(auth.get("issued_to"))
    if (
        body.continuation_restart_max_attempts is not None
        and body.continuation_restart_max_attempts not in restart_max_attempts_choices
    ):
        errors.append({
            "loc": "continuation_restart_max_attempts",
            "msg": "must be one of "
                   f"{restart_max_attempts_choices}",
        })
    if (
        body.action_scope == "workflow_decide"
        and body.mode == "continuous"
        and body.continuation_target_seq != -1
    ):
        errors.append({"loc": "continuation_target_seq", "msg": "must be -1 for a pre-decision run"})
    try:
        validate_project_id(body.project)
    except ValueError as exc:
        errors.append({"loc": "project", "msg": str(exc)})
    module_part = body.module if body.module else "none"
    group_id = f"{body.project}.{module_part}.{body.group or '0000'}"
    if body.action_scope != "resolve_base_dirty":
        if not body.group:
            errors.append({"loc": "group", "msg": "required"})
        else:
            try:
                validate_group_id(group_id)
            except ValueError as exc:
                errors.append({"loc": "group", "msg": str(exc)})
    if body.action_scope == "resolve_base_dirty":
        if body.mode != "single":
            errors.append({"loc": "mode", "msg": "resolve_base_dirty must be single"})
    elif body.action_scope == "resolve_conflict":
        if body.merge_id is None:
            errors.append({"loc": "merge_id", "msg": "required for resolve_conflict"})
        if body.mode != "single":
            errors.append({"loc": "mode", "msg": "resolve_conflict must be single"})
    else:
        if not body.doc_ref:
            errors.append({"loc": "doc_ref", "msg": "required"})
        else:
            try:
                validate_doc_id(body.doc_ref)
            except ValueError as exc:
                errors.append({"loc": "doc_ref", "msg": str(exc)})
    # shape and value checks are CHEAP, so they run here with the rest of the
    # field validation — before the project lookup, before the token, before the scratch
    # directory. A request that will be refused must not leave anything behind.
    #
    # workflow_decide is excluded for the same reason continuation_auto_approve_item_seqs is:
    # before the decision there are no item_seqs to key on, so the maps are dropped to None
    # rather than refused. `single` is excluded because it has no next hop to review.
    continuation_review_count_overrides = None
    continuation_reviewer_overrides = None
    if body.mode == "continuous" and body.action_scope != "workflow_decide":
        try:
            continuation_review_count_overrides = (
                workflow_decision_service.normalize_continuation_review_count_overrides(
                    body.continuation_review_count_overrides, user_id=auth.get("issued_to")
                )
            )
        except ValueError as exc:
            errors.append({"loc": "continuation_review_count_overrides", "msg": str(exc)})
        try:
            continuation_reviewer_overrides = (
                workflow_decision_service.normalize_continuation_reviewer_overrides(
                    body.continuation_reviewer_overrides,
                    continuation_review_count_overrides,
                )
            )
        except ValueError as exc:
            errors.append({"loc": "continuation_reviewer_overrides", "msg": str(exc)})
    elif body.mode == "continuous" and body.action_scope == "workflow_decide":
        # No item_seq exists before the decision, so only the run-level default reviewer
        # ("*") is accepted; per-step maps stay dropped as before.
        try:
            default_reviewer = workflow_decision_service.normalize_continuation_reviewer_overrides(
                body.continuation_reviewer_overrides, allow_default=True,
            )
            if default_reviewer and set(default_reviewer) != {workflow_decision_service.REVIEWER_DEFAULT_KEY}:
                raise ValueError("workflow_decide accepts only the default reviewer key")
            continuation_reviewer_overrides = default_reviewer
        except ValueError as exc:
            errors.append({"loc": "continuation_reviewer_overrides", "msg": str(exc)})
    if body.client_request_id is not None:
        if body.action_scope != "chat":
            errors.append({"loc": chat_start_requests.FIELD, "msg": "only available for action_scope=chat"})
        elif not chat_start_requests.valid(body.client_request_id):
            errors.append({"loc": chat_start_requests.FIELD,
                           "msg": "must be 8..200 letters, digits, '.', '_', ':' or '-'"})
    if body.edge_allowance_id is not None:
        if body.action_scope != "chat":
            errors.append({"loc": "edge_allowance_id", "msg": "only available for action_scope=chat"})
        elif body.client_request_id is None:
            errors.append({"loc": "edge_allowance_id", "msg": "requires client_request_id"})
    if body.client_provider_origin is not None:
        if body.action_scope != "chat":
            errors.append({"loc": "client_provider_origin", "msg": "only available for action_scope=chat"})
        elif body.client_provider_origin not in CLIENT_PROVIDER_ORIGINS:
            errors.append({"loc": "client_provider_origin",
                           "msg": "must be one of " + ", ".join(sorted(CLIENT_PROVIDER_ORIGINS))})
    if body.client_device is not None:
        from flowgate.account.identity.tokens import client_device as chat_client_device
        if body.action_scope != "chat":
            errors.append({"loc": chat_client_device.FIELD, "msg": "only available for action_scope=chat"})
        elif body.client_device not in chat_client_device.VALUES:
            errors.append({"loc": chat_client_device.FIELD,
                           "msg": "must be one of " + ", ".join(sorted(chat_client_device.VALUES))})
    if body.client_source_access_mode is not None:
        shown_mode_values = token_service.CLIENT_SOURCE_ACCESS_VALUES
        if body.action_scope != "chat":
            errors.append({"loc": token_service.CLIENT_SOURCE_ACCESS_FIELD,
                           "msg": "only available for action_scope=chat"})
        elif body.client_source_access_mode not in shown_mode_values:
            errors.append({"loc": token_service.CLIENT_SOURCE_ACCESS_FIELD,
                           "msg": "must be one of " + ", ".join(sorted(shown_mode_values))})
    if body.pending_message_seqs is not None:
        if body.action_scope != "chat":
            errors.append({"loc": "pending_message_seqs", "msg": "only available for action_scope=chat"})
        elif len(body.pending_message_seqs) > PENDING_MESSAGE_SEQS_MAX or min(body.pending_message_seqs, default=1) < 1:
            errors.append({"loc": "pending_message_seqs",
                           "msg": f"must be at most {PENDING_MESSAGE_SEQS_MAX} message numbers of 1 or more"})
    if errors:
        return _validation_failed(errors)
    return StartFields(
        group_id=group_id,
        continuation_review_count_overrides=continuation_review_count_overrides,
        continuation_reviewer_overrides=continuation_reviewer_overrides,
    )
