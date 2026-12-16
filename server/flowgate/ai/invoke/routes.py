"""AI invoke endpoints.

POST /api/v1/ai-invoke/start          — admit + launch a run (session auth)
GET  /api/v1/ai-invoke/{run_id}       — status (running / finished payload)
GET  /api/v1/ai-invoke/active         — active run for a group (session auth)
POST /api/v1/ai-invoke/{run_id}/cancel — tree-kill cancel

The work token is minted server-side and injected only into the run's
environment — unlike the copy-mention flow, the raw token is never returned to
the browser (notation rules).
"""
from __future__ import annotations

from typing import Optional
import functools
import logging
import uuid

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from flowgate.workspace.document.repository import documents as db_docs
from flowgate.workspace.project.repository import projects as db_projects
from flowgate.ai.invoke.repository import project_ai_leases as db_project_ai_leases
from flowgate.account.identity.rbac.permission import has_permission
from flowgate.ai.invoke import service as ai_invoke_service
from flowgate.ai.groups import service as ai_group_service
from flowgate.flow.card.identity import card_memo_hooks
from flowgate.interaction.chat.runtime import start_requests as chat_start_requests
from flowgate.flow.graph.ports import graph_execution_hooks
from flowgate.delivery.gate.merge import review as git_service
from flowgate.ai.prompt import invoke_mention as invoke_mention_service
from flowgate.account.identity.tokens import service as token_service
from flowgate.account.identity.tokens import scratch as token_scratch
from flowgate.flow.workflow.decision import service as workflow_decision_service
from flowgate.flow.workplan.plan import service as work_plan_service
from flowgate.ai.providers import execution_policy as ai_execution_policy_service
from flowgate.flow.workflow.pipeline import prompt_copy as prompt_copy_service
from flowgate.ai.source.auth_outbound import verify_bearer
from flowgate.shared.id_validators import (
    validate_doc_id,
    validate_group_id,
    validate_project_id,
)

router = APIRouter(prefix="/api/v1/ai-invoke", tags=["AiInvoke"])
logger = logging.getLogger(__name__)


def _operator_facing_api_base(request: Request) -> str:
    """The OPERATOR-FACING API base for this request — never a CLI target.

    Named, rather than calling ``token_routes._build_api_base`` inline, because
    the two bases in this flow are easy to confuse: the operator base (the browser's
    origin, no explicit port in this deployment) was passed through to the CLI worker, which
    then called ``http://127.0.0.1/flowgate/api/v1`` — outside the reverse proxy's
    ``Host: flowgate.stg`` route, so every worker request got an empty 200 back
    and no chat ever arrived.

    Every ``api_base_url=`` in this module is this operator base and nothing else.
    It is what a person would see in a copied mention. The AGENT-FACING base is
    derived from it downstream, in one place: ``ai_invoke_service.
    _resolve_agent_api_base`` (``FLOWGATE_AGENT_API_BASE`` when set, otherwise
    loopback keeping the explicit operator port or ``settings.FLOWGATE_PORT``).
    This applies both at CLI launch (``_canonicalize_cli_prompt``)
    and to the API provider's server-mediated self-HTTP
    (``_resolve_transport_api_base``) -- not "CLI launch" alone anymore. Do not
    rewrite the base here, and do not hand this value to a subprocess as
    ``FLOWGATE_API_BASE``.
    """
    from flowgate.account.identity.tokens import routes as _token_routes

    return _token_routes._build_api_base(request)


class DocumentReviewLoopRequest(BaseModel):
    review_count: int
    reviewer_provider_id: str
    review_criteria: str
    rework_provider_id: str
    rework_timeout_sec: int
    rework_message: str = ""
    failure_restart_max_attempts: int
    total_timeout_sec: int


class AiInvokeStartRequest(BaseModel):
    project: str
    module: Optional[str] = None
    group: Optional[str] = None
    doc_ref: Optional[str] = None
    action_scope: str = "new"
    # Top-level review admission intent. Internal REVIEW<->REWORK loop hops do not use
    # this route contract and therefore never pass this gate.
    review_intent: str = "normal"
    mode: str = "single"
    continuation_target_seq: Optional[int] = None
    continuation_review_mode: bool = False
    continuation_instruction_mode: Optional[str] = None
    # the ai_direct chain's per-item_seq N/T auto-approve selection.
    # Validated (422) below when the request is a fresh continuous 'new' start.
    continuation_auto_approve_item_seqs: Optional[list[int]] = None
    # item_seq (string keys) -> provider_id, from ContinuousWorkDialog's
    # per-step override table. Session-scoped — consulted once, at start_run, never persisted.
    continuation_provider_overrides: Optional[dict[str, str]] = None
    # handoff-note tab values — a common note for every hop and item_seq (string
    # keys) -> note overrides for individual hops. Session-scoped, same as the provider map.
    continuation_default_note: Optional[str] = None
    continuation_note_overrides: Optional[dict[str, str]] = None
    # + this run's wall-clock budget in seconds.
    # The name says `continuation_` but the field is mode-independent and always was: the
    # range check below never looked at `mode`, and the start_run call at the bottom of this
    # module forwards it unconditionally. ContinuousWorkDialog sends it for a continuous hop;
    # AiInvokeDialog sends it for a single rejection rework. Session-scoped like
    # the fields above — omitted, or out of range, falls back to the engine's own default for
    # that mode (ai_invoke_service._resolve_timeout_sec).
    continuation_step_timeout_sec: Optional[int] = None
    # The dialog's restart-count selection — how many
    # times a no-output hop retries on the SAME step-assigned provider. Session-scoped
    # like the field above; omitted or unrecognized falls back to the engine's own
    # default (ai_invoke_service.RESTART_MAX_ATTEMPTS_DEFAULT).
    continuation_restart_max_attempts: Optional[int] = None
    # Review selections: item_seq (string or int keys) -> review count, and -> reviewer
    # provider_id. Session-scoped like the maps above. Deliberately NOT narrowed to
    # dict[str, int] / dict[str, str]: a narrowed type would make pydantic emit FastAPI's own
    # error envelope for a bad value while every other failure here emits validation_failed,
    # and an unmanned caller would then have to parse two shapes. One envelope, produced by
    # workflow_decision_service's normalizers below.
    continuation_review_count_overrides: Optional[dict] = None
    continuation_reviewer_overrides: Optional[dict] = None
    provider_id: Optional[str] = None
    requested_ai_group_id: Optional[str] = None
    continuation_reworker_provider_id: Optional[str] = None
    # provider_id alone may be an auto-restored default. This explicit signal says the person
    # actively chose it, so start_run can let it outrank an automatically stamped sequence row.
    provider_pinned: Optional[bool] = None
    # One-request acknowledgement; never persisted or accepted for continuous runs.
    capability_warning_ack: Optional[bool] = None
    merge_id: Optional[int] = None
    # Parallel-invoke extras: context the matching copy-mention flow
    # assembled in the browser, so the invoke prompt can stay byte-identical.
    selected_docs: Optional[list[str]] = None      # next_step_message reference docs
    messages: Optional[list[str]] = None           # next_step_message / resolve_conflict / edit user messages
    reject_reason: Optional[str] = None            # rework: live (possibly unsaved) reason
    design_types: Optional[list[str]] = None       # design_handoff selected types
    design_mode: Optional[str] = None              # design_handoff "batch" | "single"
    design_first_label: Optional[str] = None       # design_handoff single-mode type label
    work_plan_scope: Optional[dict] = None
    document_review_loop: Optional[DocumentReviewLoopRequest] = None
    # The automatic-resolution checkbox on the resolver dialog's action
    # bar, sent ONLY with action_scope=resolve_conflict. record_auto_authority stamps
    # this value onto the session BEFORE the run starts — the run's own eventual
    # /resolve or /resolve-token submission never carries or can change it.
    auto: Optional[bool] = None
    # names one AI-call press of a chat (8..200 of [A-Za-z0-9._:-]). The
    # browser resends the same press with the same id after a /start that got no answer,
    # and gets the run the first request admitted -- running or finished -- instead of a
    # second run. Chat only; see services/chat_start_requests.py.
    client_request_id: Optional[str] = None
    # how the browser came to pick provider_id for this chat call --
    # user_pick / stored / last_answered / default_fallback. Recorded on the run
    # (ai_invoke_runs.client_provider_origin) so a run on an unexpected AI can be traced to the
    # screen path that chose it. Chat only; it never changes which provider runs.
    client_provider_origin: Optional[str] = None
    # the screen this chat call was made from -- mobile (the phone / tablet screen) or desktop. Fixed on the
    # chat token; a mobile-screen chat works in the chat alone (flowgate.account.identity.tokens.client_device). Chat only.
    client_device: Optional[str] = None
    # The mode the chat screen showed for this call (read_only / execute / edit_once / edit). The call is
    # taken with the narrower of it and the stored mode; it never widens the grant. Omitted: the stored mode. Chat only.
    client_source_access_mode: Optional[str] = None


# the values client_provider_origin may take.
CLIENT_PROVIDER_ORIGINS = frozenset({"user_pick", "stored", "last_answered", "default_fallback"})


# Wire scope → token scope. The extra invoke scopes reuse the edit/new token
# grants (the inbox only honours new/edit/review/workflow_decide); what differs
# is the MENTION each scope feeds the worker.
_TOKEN_SCOPE = {
    "new": "new",
    "edit": "edit",
    "workflow_decide": "workflow_decide",
    "chat": "chat",
    "rework": "edit",
    "vr_correction": "edit",
    "next_step_message": "new",
    "design_handoff": "new",
    "work_plan_fill": "edit",
    # [AI invoke]: a proposal WRITES a work plan that does not exist yet, so it
    # takes a 'new' token and goes through advance_workflow — the same path [copy mention] uses,
    # which is what keeps the pasted text and the invoked text one function's output.
    # Not to be confused with work_plan_fill, which EDITS an existing plan.
    "work_plan_proposal": "new",
}
# review/resolve_conflict/workflow_sequence_edit/test_run keep their OWN token scope (the
# identity fallthrough of `_TOKEN_SCOPE.get`), because each is minted by a dedicated service
# that also builds its mention — see the issue_builder branches in `start_ai_invoke`.
#
# workflow_sequence_edit and test_run were the last two token scopes with a
# [copy mention] entrance but no in-app AI invoke — their surfaces (WorkflowDecisionModal,
# TestRunStrip) sit outside MainPanel's invoke wiring, so the parallel-invoke pass
# never reached them and this allowlist kept the gap structural.
_ALLOWED_SCOPES = (
    *_TOKEN_SCOPE.keys(),
    "review",
    "failure_origin_review",
    "resolve_conflict",
    "workflow_sequence_edit",
    "test_run",
    "resolve_base_dirty",
)

# Keep each locale on a single source line for the Korean text census.
_RESOLVE_BASE_DIRTY_CONTRACT = {
    "ko": "## 기준 브랜치 변경 판정\n\n아래 tracked dirty 파일을 각각 commit 또는 discard로 판정하십시오.\n{files}\n\n판정 뒤 resolve_base_dirty(decisions:[{{path,action}}], complete, commit_message) 도구로 보고하십시오. project_id와 source root는 입력하지 마십시오.\n\n",
    "ja": "## 基準ブランチ変更の判定\n\n以下のtracked dirtyファイルをそれぞれcommitまたはdiscardと判定してください。\n{files}\n\n判定後、resolve_base_dirty(decisions:[{{path,action}}], complete, commit_message) ツールで報告してください。project_idとsource rootは入力しないでください。\n\n",
    "en": "## Base Branch Change Resolution\n\nClassify each tracked dirty file below as commit or discard.\n{files}\n\nReport your decisions with the resolve_base_dirty(decisions:[{{path,action}}], complete, commit_message) tool. Do not pass project_id or source root as input.\n\n",
}


def _err(exc: HTTPException) -> JSONResponse:
    detail = exc.detail if isinstance(exc.detail, dict) else {"code": "error", "message": str(exc.detail)}
    return JSONResponse(status_code=exc.status_code, content=detail)


def _validation_failed(errors: list[dict]) -> JSONResponse:
    message = next(
        (
            str(error.get("msg")).strip()
            for error in errors
            if error.get("msg") is not None and str(error.get("msg")).strip()
        ),
        "Validation failed.",
    )
    return JSONResponse(
        status_code=422,
        content={"code": "validation_failed", "message": message, "errors": errors},
    )


def _continuation_target_error(doc_ref: str, target_seq: int) -> Optional[dict]:
    """Reject a continuation target that is not a remaining step of the real sequence.

    Checking only "not null" and "-1 for a pre-decision
    run" lets invalid targets fail silently at chain-termination time
    (inbox_routes: ``completed_seq >= target_seq``) — an already-done seq stops the chain
    after one document, and a too-large seq runs the sequence to its end. Neither surfaces an
    error, which for an UNMANNED run is a safety problem, not just a UX one.

    The UI now picks the target from the live sequence, but /ai-invoke/start is reachable
    without it, so the rule the hint text only ever *described* is enforced here.

    Returns an error dict for :func:`_validation_failed`, or None when the target is fine.
    """
    from flowgate.flow.workflow.repository import workflow_sequences as db_wfseq

    try:
        seq = db_wfseq.get_sequence_for_member_doc(doc_ref)
        items = db_wfseq.get_sequence_items(seq["id"]) if seq is not None else []
    except Exception:  # noqa: BLE001
        # This is a typo guard, not a security control — the run's own DB work would surface a
        # real outage anyway. Fail OPEN so a lookup failure cannot turn a start that worked
        # before 0242 into a 500 from a validation helper.
        return None
    if seq is None:
        # Undecided (or non-sequence) document: there are no item_seqs to validate against.
        # The pre-decision run is already covered by the -1 sentinel rule above.
        return None
    if not items:
        return None
    match = next((i for i in items if i.get("item_seq") == target_seq), None)
    if match is None:
        return {"loc": "continuation_target_seq",
                "msg": f"step {target_seq} does not exist in this workflow sequence"}
    # Slot status (mirrors workflow_head_routes._derive_status): a slot is
    # done once its result document exists AND is approved.
    if match.get("result_doc_id") is not None and match.get("result_doc_review_status") == "approved":
        return {"loc": "continuation_target_seq",
                "msg": f"step {target_seq} is already complete — pick a remaining step"}
    return None


def _require_user(request: Request):
    auth = verify_bearer(request)
    if isinstance(auth, JSONResponse):
        return auth
    if not auth.get("_is_user_jwt"):
        return JSONResponse(status_code=403, content={"code": "user_session_required",
                                                      "message": "A user session is required."})
    return auth


def _require_project_run(auth: dict, project_id: str):
    if not (bool(auth.get("is_admin")) or has_permission(auth["issued_to"], project_id, "project.run")):
        return JSONResponse(status_code=403, content={"code": "permission_denied",
                                                      "message": "project.run required"})
    return None


def _require_run_control(auth: dict, run_id: str):
    # Resolve the target on the server; never authorize against a caller-supplied project.
    try:
        payload = ai_invoke_service.get_run_detail(run_id)
    except HTTPException as exc:
        return _err(exc)
    project_id = str(payload.get("project_id") or payload.get("group_id") or "").split(".", 1)[0]
    return _require_project_run(auth, project_id)


def build_rework_mention(*, base: str, doc_ref: Optional[str], group_id: str,
                         reject_reason: Optional[str], locale: Optional[str]) -> str:
    """The whole prompt a rework (`action_scope="rework"`) worker reads.

    Module level, not a closure inside the route, so this exact composition can be
    exercised without minting a token and starting a run — the alternative is a test that
    re-implements the ordering and then agrees with itself.

    Two chunks may precede the standard edit mention, in this order:
    the rejection reasons, then the previous-run handoff. Both are omitted when they have
    nothing to say, and when BOTH are omitted the return value is `base` itself — the
    prompt every non-timeout rework has always got, byte for byte.
    """
    doc = db_docs.get_by_id(doc_ref) or {} if doc_ref else {}
    # read the group's newest finished run BEFORE this one starts. The run
    # being launched writes its own row only at finalize, so the row found here really is
    # the previous hop's. `previous_timeout_handoff` answers None for everything except a
    # timeout on this same document, and an empty block for None is what keeps the
    # composition below byte-identical to what it produced before.
    handoff = invoke_mention_service.build_previous_run_section(
        ai_invoke_service.previous_timeout_handoff(group_id, doc_ref), locale,
    )
    # The rejection section and the join are the shared assembly.
    return invoke_mention_service.compose_rework_mention(base, doc, reject_reason, handoff=handoff)


def _explicit_request(route):
    """A person's own AI request. A review / rework hop it asks of a
    Graph attempt is the person's explicit review request, which the Graph takes on an idle run too
    (``graph_execution_hooks.explicit_request``); nothing else about the route changes."""
    @functools.wraps(route)
    def handler(*args, **kwargs):
        with graph_execution_hooks.explicit_request():
            return route(*args, **kwargs)
    return handler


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
                chat_start_requests.release(user_id, doc_ref, request_id, claim.token)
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


def _replayed_chat_start(run_id: str, body: "AiInvokeStartRequest", group_id: str) -> dict:
    """The answer to a resent press -- the run its first request admitted.

    ``status`` is the live record's when the run is still in memory (None once it has
    been purged); the browser follows the run through GET /ai-invoke/{run_id} either way."""
    status = None
    try:
        record = ai_invoke_service.get_run_record(run_id)
        status = record.get("status") if record else None
    except Exception:
        status = None
    return {
        "ok": True, "run_id": run_id, "status": status, "replayed": True,
        "mode": body.mode, "project_id": body.project, "group_id": group_id,
        "action_scope": body.action_scope, "doc_ref": body.doc_ref,
    }


@router.post("/start")
@_explicit_request
def start_ai_invoke(body: AiInvokeStartRequest, request: Request):
    auth = _require_user(request)
    if isinstance(auth, JSONResponse):
        return auth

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
    # "mode is always single; this dialog never starts a continuous work chain."
    if body.action_scope == "work_plan_proposal" and body.mode != "single":
        errors.append({"loc": "mode", "msg": "work_plan_proposal must be single"})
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
    if errors:
        return _validation_failed(errors)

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

    # The mention is built through the exact token_routes path so the prompt the
    # invoked AI reads stays byte-identical to the copy-mention flow.
    from flowgate.account.identity.tokens import routes as _token_routes

    locale = request.headers.get("x-locale") or "ko"
    is_continuous = body.mode == "continuous"
    token_scope = _TOKEN_SCOPE.get(body.action_scope, body.action_scope)

    def _standard_mention(raw_token: str, scratch_dir: str, ref_doc_ids=None):
        return _token_routes._build_mention_for_token(
            doc_ref=body.doc_ref,
            group_id=group_id,
            project_id=body.project,
            scratch_dir=scratch_dir,
            raw_token=raw_token,
            request=request,
            ref_doc_ids=ref_doc_ids,
            action_scope=token_scope,
            locale=locale,
            continuous=is_continuous,
            merge_id=body.merge_id,
            # (incidental): the review-mode flag previously never reached the
            # mention builder, so a review-mode first hop got the no-stop block instead
            # of the Q-allowed review variant.
            continuous_review_mode=body.continuation_review_mode,
        )

    def _mention_builder(raw_token: str, scratch_dir: str):
        # Each extra scope reproduces the text its [copy mention] counterpart put on the
        # clipboard (parallel-invoke; builders in invoke_mention_service).
        if body.action_scope == "chat":
            # one inspect, reused for both token_id and the real
            # source_access this token was fixed with at issue time.
            _chat_token_rec = token_service.inspect_for_replay(raw_token)
            return invoke_mention_service.build_conversation_mention(
                doc_id=body.doc_ref,
                project=body.project,
                module=body.module,
                group_name=group_id,
                raw_token=raw_token,
                token_id=_chat_token_rec["token_id"],
                api_base_url=_operator_facing_api_base(request),
                # the AI turn header carries the provider. Unlike the copy path,
                # here the server knows who is being invoked — but only when the run
                # cannot fall back to a different provider (see the helper's docstring).
                provider=ai_invoke_service.resolve_pinned_provider_name(
                    body.project, body.provider_id,
                ),
                provider_id=body.provider_id,
                # whoever pressed [AI invoke]. Their saved range decides how
                # far back the worker is told to start reading.
                user_id=user_id,
                source_access=_chat_token_rec.get("source_access"),
                # "execute" for an execute-mode chat token.
                command_access=_chat_token_rec.get("command_access"),
                # the screen the call was made from, as fixed on the token ("mobile": no card surface).
                client_device=_chat_token_rec.get("client_device"),
                client_source_access_mode=body.client_source_access_mode,
                # this token belongs to a live run, so the CLI
                # provider is told how to request commands for it (chat run hook port).
                command_execution=True,
                locale=locale,
            )
        if body.action_scope == "rework":
            base = _standard_mention(raw_token, scratch_dir)
            if not base:
                return None
            return build_rework_mention(
                base=base, doc_ref=body.doc_ref, group_id=group_id,
                reject_reason=body.reject_reason, locale=locale,
            )
        if body.action_scope == "vr_correction":
            try:
                prompt = prompt_copy_service.build_prompt(
                    doc_id=body.doc_ref, actor_user_id=user_id, locale=locale,
                ).get("prompt_text") or ""
            except Exception:
                prompt = ""
            # The copied VR prompt carries no token; the invoked worker still needs
            # credentials, so the standard edit mention follows the copy text.
            base = _standard_mention(raw_token, scratch_dir)
            if not base:
                return None
            return (prompt + invoke_mention_service.SECTION_SEPARATOR + base) if prompt else base
        if body.action_scope == "resolve_base_dirty":
            base = _standard_mention(raw_token, scratch_dir)
            if not base:
                return None
            files = "\n".join(f"- {path}" for path in dirty)
            contract = _RESOLVE_BASE_DIRTY_CONTRACT.get(
                locale, _RESOLVE_BASE_DIRTY_CONTRACT["en"]
            ).format(files=files)
            return contract + base
        if body.action_scope == "resolve_conflict":
            from flowgate.delivery.gate.merge import conflict as conflict_service
            base = _standard_mention(raw_token, scratch_dir)
            if not base:
                return None
            from flowgate.ai.invoke.engine.admission import CONFLICT_MENTION_MAX_CHARS
            messages = list(body.messages or [])
            mention = invoke_mention_service.prepend_messages_section(base, messages, locale)
            # The commit list is guidance only. It gets whatever room the admission
            # limit leaves after the mention without it, so adding it can never turn an
            # acceptable prompt into conflict_prompt_too_large; with no room it is left out.
            probe = invoke_mention_service.prepend_messages_section(base, messages + ["x"], locale)
            room = CONFLICT_MENTION_MAX_CHARS - len(mention) - (len(probe) - len(mention) - 1)
            commits = conflict_service.update_conflict_commits(
                group_id, int(body.merge_id), max_chars=room,
            ) if room > 0 else ""
            if commits:
                with_commits = invoke_mention_service.prepend_messages_section(
                    base, messages + [commits], locale,
                )
                if len(with_commits) <= CONFLICT_MENTION_MAX_CHARS:
                    return with_commits
                logger.warning("resolve_conflict commit list dropped: over limit group=%s merge=%s",
                               group_id, body.merge_id)
            return mention
        if body.action_scope == "next_step_message":
            base = _standard_mention(raw_token, scratch_dir, ref_doc_ids=body.selected_docs)
            if not base:
                return None
            return invoke_mention_service.prepend_messages_section(
                base, body.messages or [], locale,
            )
        if body.action_scope == "design_handoff":
            context = invoke_mention_service.build_design_handoff_context(
                types=body.design_types or [],
                mode=body.design_mode or "batch",
                doc_ref=body.doc_ref,
                locale=locale,
                first_label=body.design_first_label,
            )
            base = _standard_mention(raw_token, scratch_dir)
            if not base:
                return None
            return context + invoke_mention_service.SECTION_SEPARATOR + base
        if body.action_scope == "edit":
            # (CH): the per-document AI invoke ([edit-AI invoke], reused by
            # the v0.2 document tab) hands the person's comment to the AI as next_step_message does, and an AI
            # working on a Designer card's document reads that card's memos turned on for AI reading.
            base = _standard_mention(raw_token, scratch_dir)
            if not base:
                return None
            base = card_memo_hooks.prepend_memo_section(base, group_id, doc_id=body.doc_ref)
            return invoke_mention_service.prepend_messages_section(base, body.messages or [], locale)
        return _standard_mention(raw_token, scratch_dir)

    issue_builder = None
    # set only on the continuous first-hop branch below.
    continuous_first_hop = False
    # the rejected-state rework entry may now also carry
    # document_review_loop. It must reuse this SAME stage-aware issuer, not a second copy —
    # `loop_stage` (set below by admission.py from compute_review_baseline()) is what actually
    # decides review-scoped vs rework-scoped issuance, so the loop's first hop comes out
    # identical whether the dialog was opened on 'review' or on 'rework'. An ordinary
    # one-shot rework (no loop) must NOT take this path — it stays on _build_mention's
    # 'rework' branch below, unchanged.
    if body.action_scope == "review" or (body.action_scope == "rework" and loop is not None):
        # the keyword MUST be declared here. _call_issue_builder
        # inspects this signature and only hands the run id to a builder that names it, so a
        # bare `def _issue_review():` minted a review token with ai_run_id NULL — and the
        # reviewing worker was then refused by the very lease its own run had just taken
        # (mutation_policy: GROUP_AI_RUN_OWNER_MISMATCH). `_issue_first_hop` below is the
        # shape every issuer in this file has to keep.
        def _issue_review(ai_run_id: Optional[str] = None):
            # a document_review_loop hop currently at the rework stage needs an
            # edit-scoped token — its worker calls POST /inbox action=edit, which 403s
            # ("Context binding mismatch") on anything but an edit-scoped token. This mirrors
            # _spawn_rework_hop's issue_rework_request for the continuous-chain review gate.
            # start_run/_worker set this attribute to the loop's current stage before every
            # issue/reissue call for a loop run; a plain (non-loop) review invocation never
            # sets it, so it keeps issuing a review-scoped token exactly as before.
            if getattr(_issue_review, "loop_stage", None) == ai_invoke_service.REWORK_HOP_KIND:
                return invoke_mention_service.issue_rework_request(
                    doc_id=body.doc_ref,
                    issued_to=user_id,
                    api_base_url=_operator_facing_api_base(request),
                    locale=locale,
                    ai_run_id=ai_run_id,
                )
            issued = workflow_decision_service.request_review(
                doc_id=body.doc_ref,
                issued_to=user_id,
                api_base_url=_operator_facing_api_base(request),
                ref_doc_ids=None,
                locale=locale,
                ai_run_id=ai_run_id,
            )
            return {
                "raw_token": issued["token"],
                "token_id": issued["token_id"],
                "scratch_dir": issued["scratch_dir"],
                "mention": issued.get("mention") or "",
            }
        issue_builder = _issue_review
    if body.action_scope == "failure_origin_review":
        def _issue_failure_origin_review(ai_run_id: Optional[str] = None):
            from flowgate.delivery.verify.repository import ts_runs as db_test_runs
            from flowgate.delivery.report.review import (
                failure_origin_review as failure_origin_review_service,
            )

            runs = db_test_runs.list_by_doc(body.doc_ref or "")
            target = next(
                (run for run in runs if run.get("status") == "failed"
                 and run.get("failure_origin") is None),
                None,
            )
            if target is None:
                raise HTTPException(status_code=409, detail="failure_origin_target_missing")
            doc = db_docs.get_by_id(body.doc_ref or "")
            if doc is None:
                raise HTTPException(status_code=404, detail="doc_not_found")
            return failure_origin_review_service.issue_failure_origin_review(
                doc=doc, run=target, issued_to=user_id,
                api_base_url=_operator_facing_api_base(request), ai_run_id=ai_run_id,
            )
        issue_builder = _issue_failure_origin_review
    if body.action_scope == "workflow_sequence_edit":
        # (defect 1): the invoke twin of WorkflowDecisionModal's [copy mention].
        # Same issuer as POST /workflow/sequence-edit-request, so the worker reads the exact
        # prompt the clipboard path produced — only the delivery differs.
        # same structural gap as review, simply never exercised since the
        # lease landed. Declared here so it can never surface as its own bug report.
        def _issue_sequence_edit(ai_run_id: Optional[str] = None):
            issued = workflow_decision_service.request_sequence_edit(
                doc_id=body.doc_ref or "",
                issued_to=user_id,
                api_base_url=_operator_facing_api_base(request),
                locale=locale,
                ai_run_id=ai_run_id,
            )
            return {
                "raw_token": issued["raw_token"],
                "token_id": issued["token_id"],
                "scratch_dir": issued["scratch_dir"],
                "mention": issued.get("mention") or "",
            }
        issue_builder = _issue_sequence_edit
    if body.action_scope == "work_plan_fill":
        def _issue_work_plan_fill(ai_run_id: Optional[str] = None):
            issued = work_plan_service.request_work_plan_fill(
                doc_id=body.doc_ref or "",
                issued_to=user_id,
                api_base_url=_operator_facing_api_base(request),
                scope=body.work_plan_scope or {
                    "quantity_type_codes": [],
                    "step_keys": [],
                    "provider_ids": [],
                },
                locale=locale,
                ai_run_id=ai_run_id,
            )
            return {
                "raw_token": issued["raw_token"],
                "token_id": issued["token_id"],
                "scratch_dir": issued["scratch_dir"],
                "mention": issued.get("mention") or "",
            }
        issue_builder = _issue_work_plan_fill
    if body.action_scope == "work_plan_proposal":
        # [AI invoke — run it immediately with the same scope, references and authoring rules]:
        # the invoke twin of the proposal dialog's [copy mention]. Both call advance_workflow,
        # so the head advances once and the worker reads the very mention a person would
        # have pasted — including the work-plan-scope section built from this scope.
        def _issue_work_plan_proposal(ai_run_id: Optional[str] = None):
            adv = workflow_decision_service.advance_workflow(
                doc_id=body.doc_ref or "",
                issued_to=user_id,
                api_base_url=_operator_facing_api_base(request),
                ref_doc_ids=body.selected_docs,
                locale=locale,
                continuous=False,
                ai_run_id=ai_run_id,
                work_plan_scope=body.work_plan_scope,
            )
            return {
                "raw_token": adv["token"],
                "token_id": adv["token_id"],
                "scratch_dir": adv["scratch_dir"],
                "mention": adv["mention"] or "",
            }
        issue_builder = _issue_work_plan_proposal
    if body.action_scope == "test_run":
        # (defect 2): the invoke twin of TestRunStrip's delegation copy.
        # issue_test_run_request returns the raw token under "token" (not "raw_token"),
        # so it is remapped here to the issue_builder contract start_run expects.
        def _issue_test_run(ai_run_id: Optional[str] = None):
            from flowgate.delivery.verify.runs import service as test_run_service

            issued = test_run_service.issue_test_run_request(
                doc_id=body.doc_ref or "",
                issued_to=user_id,
                api_base_url=_operator_facing_api_base(request),
                locale=locale,
                ai_run_id=ai_run_id,
            )
            return {
                "raw_token": issued["token"],
                "token_id": issued["token_id"],
                "scratch_dir": issued["scratch_dir"],
                "mention": issued.get("mention") or "",
            }
        issue_builder = _issue_test_run
    if body.action_scope == "workflow_decide":
        def _issue_workflow_decision(ai_run_id: Optional[str] = None):
            return workflow_decision_service.request_workflow_decision(
                doc_id=body.doc_ref or "",
                issued_to=user_id,
                api_base_url=_operator_facing_api_base(request),
                locale=locale,
                continuous=is_continuous,
                continuation_review_mode=body.continuation_review_mode,
                continuation_instruction_mode=body.continuation_instruction_mode,
                ai_run_id=ai_run_id,
            )
        issue_builder = _issue_workflow_decision
    elif is_continuous and body.action_scope == "new" and not body.continuation_review_mode:
        # ④ / the review: the continuous first hop used to mint the
        # token directly, bypassing advance_workflow — the ONLY place instruction heads
        # (N/T) are auto-created + auto-approved for an unmanned chain. Starting on an
        # N/T head therefore handed the AI the instruction document to write by hand.
        # Route the first hop through advance_workflow, exactly like every later inbox
        # self-chain hop. Review mode stays on the direct-issue path above: the
        # pre-flight Q phase must not create documents.
        def _issue_first_hop(ai_run_id: Optional[str] = None):
            adv = workflow_decision_service.advance_workflow(
                doc_id=body.doc_ref,
                issued_to=user_id,
                api_base_url=_operator_facing_api_base(request),
                locale=locale,
                continuous=True,
                continuation_target_seq=body.continuation_target_seq,
                continuation_review_mode=body.continuation_review_mode,
                # defect ②: forward the instruction mode, exactly like
                # _issue_workflow_decision above. Omitting it let it normalize to
                # auto_approved, which then got baked into the token and propagated down the
                # whole chain — so [write the instruction, then proceed](ai_direct) died on every hop, not just
                # the first, and N/T instruction steps were silently auto-approved away.
                continuation_instruction_mode=body.continuation_instruction_mode,
                # the first hop's token carries its run id too, so the
                # tokens table can answer "which execution held this?" from hop 1 onward.
                ai_run_id=ai_run_id,
                continuation_auto_approve_item_seqs=continuation_auto_approve_item_seqs,
            )
            return {
                "raw_token": adv["token"],
                "token_id": adv["token_id"],
                "scratch_dir": adv["scratch_dir"],
                "mention": adv["mention"],
                # which document this hop's worker actually was, and which
                # N/T the server handled with no worker attached at all. These must reach the
                # run record for "the N/T vanished" to be explainable afterwards.
                "worker_document_type": adv.get("worker_document_type"),
                "auto_handled_item_seqs": adv.get("auto_handled_item_seqs") or [],
            }
        issue_builder = _issue_first_hop
        continuous_first_hop = True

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
            return JSONResponse(status_code=409, content={
                "code": "start_cancelled",
                "message": "This AI call was stopped before it started.",
            })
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
            # F179-2: a person's resolve press; the server goes on with its run while files are left.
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
            mention_builder=_mention_builder,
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


class ChatStartCancelRequest(BaseModel):
    doc_ref: str
    client_request_id: str


# Declared before ``/{run_id}/cancel`` on purpose: that pattern would otherwise take
# ``/start/cancel`` with run_id="start".
@router.post("/start/cancel")
def cancel_chat_start(body: ChatStartCancelRequest, request: Request):
    """Stop a chat AI-call press by its ``client_request_id``.

    The browser has no run id until /start answers, and that answer can take many seconds
    (worktree, scratch and token preparation). This stops the press wherever it is:

    * ``cancelled`` -- nothing was started and nothing will be (a /start still on its way
      with this id is refused with 409 ``start_cancelled``);
    * ``cancel_pending`` -- admission is still running; the run is cancelled as soon as it
      is admitted, and the /start answer names that run (``start_cancelled: true``);
    * ``cancelling`` / ``finished`` -- the run already existed; it was cancelled like
      ``POST /{run_id}/cancel`` (``finished``: it had ended already).

    Scoped to the caller and the chat document, like the start registry itself."""
    auth = _require_user(request)
    if isinstance(auth, JSONResponse):
        return auth
    errors: list[dict] = []
    if not (body.doc_ref or "").strip():
        errors.append({"loc": "doc_ref", "msg": "doc_ref is required"})
    if not chat_start_requests.valid(body.client_request_id):
        errors.append({"loc": chat_start_requests.FIELD,
                       "msg": "must be 8..200 letters, digits, '.', '_', ':' or '-'"})
    if errors:
        return _validation_failed(errors)
    denied = _require_project_run(auth, body.doc_ref.split(".", 1)[0])
    if denied is not None:
        return denied
    outcome = chat_start_requests.cancel(auth["issued_to"], body.doc_ref, body.client_request_id)
    if outcome.state == chat_start_requests.STARTED and outcome.run_id:
        try:
            answer = ai_invoke_service.cancel_run(outcome.run_id)
            status = (answer or {}).get("status")
        except HTTPException as exc:
            if exc.status_code != 404:
                return _err(exc)
            status = "finished"  # purged from memory: the run has ended
        return JSONResponse(status_code=200, content={
            "ok": True, "run_id": outcome.run_id,
            "state": "finished" if status == "finished" else "cancelling",
        })
    return JSONResponse(status_code=200, content={
        "ok": True, "run_id": None,
        "state": "cancel_pending" if outcome.state == chat_start_requests.PENDING else "cancelled",
    })


@router.get("/providers")
def get_ai_invoke_providers(project: str, request: Request):
    """Return only safe provider briefs for the header runtime selector."""
    auth = _require_user(request)
    if isinstance(auth, JSONResponse):
        return auth
    try:
        validate_project_id(project)
    except ValueError as exc:
        return _validation_failed([{"loc": "project", "msg": str(exc)}])
    if db_projects.get_by_id(project) is None:
        return JSONResponse(status_code=404, content={"code": "project_not_found",
                                                      "message": f"Project not found: {project}"})
    user_id = auth["issued_to"]
    if not (bool(auth.get("is_admin")) or has_permission(user_id, project, "project.document.read")):
        return JSONResponse(status_code=403, content={"code": "permission_denied",
                                                      "message": "project.document.read required"})
    effective = ai_invoke_service.list_runtime_providers(project, user_id)
    from flowgate.infra.db.connection import get_store
    from flowgate.workspace.conversation.media.image import provider_accepts_images
    for provider in effective.get("providers", []):
        row = get_store()._fetch_one(
            "SELECT exec_type, kind, exec_location FROM ai_providers WHERE provider_id = ?",
            [provider["id"]])
        provider["accepts_images"] = provider_accepts_images(row or {})
    return JSONResponse(status_code=200, content=effective)


@router.get("/active")
def get_active_ai_invoke(group_id: str, request: Request, conflict_progress: bool = False,
                         conflict_resolve: bool = False):
    """Restore the group-scoped progress indicator after navigation or reload.

    ``conflict_progress=1`` adds ``conflict_progress``
    (``{"done", "total"}`` or null) for a live conflict resolver. Opt-in, because counting reads the
    session's files; every other caller gets the answer unchanged.

    F179: ``conflict_resolve=1`` (the conflict screens) also answers active between two runs of a conflict
    resolve the server goes on with - the last run's id, ``running``, ``resolve_conflict`` - so the screen
    stays on the resolver and its stop reaches the continuation. Opt-in like the one above."""
    auth = _require_user(request)
    if isinstance(auth, JSONResponse):
        return auth
    try:
        validate_group_id(group_id)
    except ValueError as exc:
        return _validation_failed([{"loc": "group_id", "msg": str(exc)}])
    project = group_id.split(".", 1)[0]
    if db_projects.get_by_id(project) is None:
        return JSONResponse(status_code=404, content={"code": "project_not_found",
                                                      "message": f"Project not found: {project}"})
    user_id = auth["issued_to"]
    if not (bool(auth.get("is_admin")) or has_permission(user_id, project, "project.document.read")):
        return JSONResponse(status_code=403, content={"code": "permission_denied",
                                                      "message": "project.document.read required"})
    content = ai_invoke_service.get_active_status(group_id)
    if conflict_resolve and not content.get("active"):
        try:
            from flowgate.delivery.gate.merge import resolver_continue
            going_on = resolver_continue.going_on(group_id)
        except Exception:  # noqa: BLE001 - the plain answer stands
            going_on = None
        if going_on is not None:
            content = {**content, "active": True, "run_id": going_on["run_id"], "status": "running",
                       "action_scope": "resolve_conflict"}
    if conflict_progress:
        from flowgate.ai.invoke.engine import diagnostics as _diagnostics
        content = {**content, "conflict_progress": _diagnostics.conflict_progress(content)}
    return JSONResponse(status_code=200, content=content)


@router.get("/active-all")
def get_active_all_ai_invoke(request: Request):
    """Miniplayer bootstrap: every live run the requesting user
    started plus every chain they paused, in one shot — restores the widget list after
    a reload or a server restart (runs are in-memory, paused rows are DB-persisted)."""
    auth = _require_user(request)
    if isinstance(auth, JSONResponse):
        return auth
    return JSONResponse(status_code=200, content=ai_invoke_service.active_all(auth["issued_to"]))


@router.get("/flow-activity")
def get_flow_ai_activity(project_id: str, request: Request):
    """the AI runs inside the project's Flows that every viewer of a Flow sees in the bell's run tab —
    the automatic Q&A responders with the card whose question each answers (``flow_activity``). ``/active-all``
    stays the requesting user's own runs. Needs the project's read permission (the Flow read permission)."""
    auth = _require_user(request)
    if isinstance(auth, JSONResponse):
        return auth
    try:
        validate_project_id(project_id)
    except ValueError as exc:
        return _validation_failed([{"loc": "project_id", "msg": str(exc)}])
    if db_projects.get_by_id(project_id) is None:
        return JSONResponse(status_code=404, content={"code": "project_not_found",
                                                      "message": f"Project not found: {project_id}"})
    if not (bool(auth.get("is_admin")) or has_permission(auth["issued_to"], project_id, "project.document.read")):
        return JSONResponse(status_code=403, content={"code": "permission_denied",
                                                      "message": "project.document.read required"})
    from flowgate.ai.invoke import flow_activity  # noqa: PLC0415

    return JSONResponse(status_code=200, content=flow_activity.flow_ai_activity(project_id))


@router.get("/project-activity")
def get_project_activity(project_id: str, request: Request):
    """Graph run state and live chat per Flow of the project (mobile tree). Same checks as /flow-activity."""
    auth = _require_user(request)
    if isinstance(auth, JSONResponse):
        return auth
    try:
        validate_project_id(project_id)
    except ValueError as exc:
        return _validation_failed([{"loc": "project_id", "msg": str(exc)}])
    if db_projects.get_by_id(project_id) is None:
        return JSONResponse(status_code=404, content={"code": "project_not_found",
                                                      "message": f"Project not found: {project_id}"})
    if not (bool(auth.get("is_admin")) or has_permission(auth["issued_to"], project_id, "project.document.read")):
        return JSONResponse(status_code=403, content={"code": "permission_denied",
                                                      "message": "project.document.read required"})
    from flowgate.ai.invoke import project_activity  # noqa: PLC0415

    return JSONResponse(status_code=200, content=project_activity.project_activity(project_id))


@router.post("/resume")
@_explicit_request
def resume_ai_invoke(body: dict, request: Request):
    """Resume a user-paused continuous chain. Group-keyed:
    a paused chain has no live run to address."""
    auth = _require_user(request)
    if isinstance(auth, JSONResponse):
        return auth
    group_id = str(body.get("group_id") or "")
    try:
        validate_group_id(group_id)
    except ValueError as exc:
        return _validation_failed([{"loc": "group_id", "msg": str(exc)}])
    project = group_id.split(".", 1)[0]
    if db_projects.get_by_id(project) is None:
        return JSONResponse(status_code=404, content={"code": "project_not_found",
                                                      "message": f"Project not found: {project}"})
    user_id = auth["issued_to"]
    if not (bool(auth.get("is_admin")) or has_permission(user_id, project, "project.run")):
        return JSONResponse(status_code=403, content={"code": "permission_denied",
                                                      "message": "project.run required"})

    locale = request.headers.get("x-locale") or "ko"
    try:
        result = ai_invoke_service.resume_chain(
            group_id=group_id,
            user_id=user_id,
            api_base_url=_operator_facing_api_base(request),
            locale=locale,
            is_admin=bool(auth.get("is_admin")),
        )
    except HTTPException as exc:
        return _err(exc)
    return JSONResponse(status_code=200, content=result)


@router.delete("/paused/{group_id}")
def release_paused_ai_invoke(group_id: str, request: Request):
    """Explicit user cancel/release of a group-keyed PAUSED CHAIN row.

    Paused-row release ONLY: this is neither a live-run cancel (POST
    /{run_id}/cancel) nor a lease force-release (POST /leases/{group_id}/release) --
    the name and the service it calls (release_paused_chain, never
    force_release_group_lease) both say so. Declared ahead of GET /{run_id} for the
    same path-shadowing reason as GET /leases and POST /leases/{group_id}/release.
    """
    auth = _require_user(request)
    if isinstance(auth, JSONResponse):
        return auth
    try:
        validate_group_id(group_id)
    except ValueError as exc:
        return _validation_failed([{"loc": "group_id", "msg": str(exc)}])
    project = group_id.split(".", 1)[0]
    if db_projects.get_by_id(project) is None:
        return JSONResponse(status_code=404, content={"code": "project_not_found",
                                                      "message": f"Project not found: {project}"})
    user_id = auth["issued_to"]
    if not (bool(auth.get("is_admin")) or has_permission(user_id, project, "project.run")):
        return JSONResponse(status_code=403, content={"code": "permission_denied",
                                                      "message": "project.run required"})
    try:
        result = ai_invoke_service.release_paused_chain(
            group_id=group_id,
            user_id=user_id,
            is_admin=bool(auth.get("is_admin")),
        )
    except HTTPException as exc:
        return _err(exc)
    return JSONResponse(status_code=200, content=result)


@router.delete("/runs/{run_id}/card")
def dismiss_ai_invoke_run_card(run_id: str, request: Request):
    """Durable [remove from list] for a FINISHED run's monitor card.

    The finished-card counterpart of DELETE /paused/{group_id}: that one releases a
    paused-chain row, this one marks a document-review-loop card as removed so
    /ai-invoke/active-all stops rebuilding it on every bootstrap. Neither deletes any
    history -- the run and its loop stay readable through GET /ai-invoke/{run_id}.

    Declared ahead of GET /{run_id} for the same path-shadowing reason as GET /runs
    below: "runs" must never be read as a run id.
    """
    auth = _require_user(request)
    if isinstance(auth, JSONResponse):
        return auth
    denied = _require_run_control(auth, run_id)
    if denied is not None:
        return denied
    try:
        return JSONResponse(status_code=200, content=ai_invoke_service.dismiss_review_loop_card(
            run_id=run_id,
            user_id=auth["issued_to"],
            is_admin=bool(auth.get("is_admin")),
        ))
    except HTTPException as exc:
        return _err(exc)


@router.get("/runs")
def list_ai_invoke_runs(
    request: Request,
    group_id: Optional[str] = None,
    project: Optional[str] = None,
    limit: Optional[int] = None,
    cursor: Optional[str] = None,
    doc_ref: Optional[str] = None,
):
    """Browse past runs by number — until now a run was only
    reachable by its id, so a dead chain with no card left could not be found at
    all. Declared ahead of GET /{run_id} so "runs" is never read as a run id."""
    auth = _require_user(request)
    if isinstance(auth, JSONResponse):
        return auth
    if (group_id is None) == (project is None):
        return _validation_failed([{"loc": "group_id",
                                    "msg": "exactly one of group_id or project is required"}])
    if group_id is not None:
        try:
            validate_group_id(group_id)
        except ValueError as exc:
            return _validation_failed([{"loc": "group_id", "msg": str(exc)}])
    if project is not None:
        try:
            validate_project_id(project)
        except ValueError as exc:
            return _validation_failed([{"loc": "project", "msg": str(exc)}])
    project_id = project if project is not None else group_id.split(".", 1)[0]
    if db_projects.get_by_id(project_id) is None:
        return JSONResponse(status_code=404, content={"code": "project_not_found",
                                                      "message": f"Project not found: {project_id}"})
    user_id = auth["issued_to"]
    if not (bool(auth.get("is_admin")) or has_permission(user_id, project_id, "project.document.read")):
        return JSONResponse(status_code=403, content={"code": "permission_denied",
                                                      "message": "project.document.read required"})
    try:
        options = {"cursor": cursor, "doc_ref": doc_ref} if cursor is not None or doc_ref is not None else {}
        result = ai_invoke_service.list_runs(group_id=group_id, project=project, limit=limit, **options)
    except HTTPException as exc:
        return _err(exc)
    return JSONResponse(status_code=200, content=result)


@router.get("/rework-hint")
def get_ai_invoke_rework_hint(group_id: str, doc_ref: str, request: Request):
    """Return the previous-run timeout kind used by the rework prompt handoff."""
    auth = _require_user(request)
    if isinstance(auth, JSONResponse):
        return auth
    errors = []
    try:
        validate_group_id(group_id)
    except ValueError as exc:
        errors.append({"loc": "group_id", "msg": str(exc)})
    try:
        validate_doc_id(doc_ref)
    except ValueError as exc:
        errors.append({"loc": "doc_ref", "msg": str(exc)})
    if errors:
        return _validation_failed(errors)
    project = group_id.split(".", 1)[0]
    if db_projects.get_by_id(project) is None:
        return JSONResponse(status_code=404, content={"code": "project_not_found",
                                                      "message": f"Project not found: {project}"})
    user_id = auth["issued_to"]
    if not (bool(auth.get("is_admin")) or has_permission(user_id, project, "project.document.read")):
        return JSONResponse(status_code=403, content={"code": "permission_denied",
                                                      "message": "project.document.read required"})
    handoff = ai_invoke_service.previous_timeout_handoff(group_id, doc_ref)
    return JSONResponse(status_code=200, content={
        "ok": True,
        "timeout_kind": handoff.get("timeout_kind") if handoff else None,
    })


@router.get("/leases")
def list_ai_invoke_leases(project: str, request: Request):
    """Locked-group inventory for the manual-unlock screen.
    Declared ahead of GET /{run_id} so "leases" is never read as a run id."""
    auth = _require_user(request)
    if isinstance(auth, JSONResponse):
        return auth
    try:
        validate_project_id(project)
    except ValueError as exc:
        return _validation_failed([{"loc": "project", "msg": str(exc)}])
    if db_projects.get_by_id(project) is None:
        return JSONResponse(status_code=404, content={"code": "project_not_found",
                                                      "message": f"Project not found: {project}"})
    user_id = auth["issued_to"]
    if not (bool(auth.get("is_admin")) or has_permission(user_id, project, "project.document.read")):
        return JSONResponse(status_code=403, content={"code": "permission_denied",
                                                      "message": "project.document.read required"})
    from flowgate.ai.invoke.repository import group_ai_leases as db_leases

    items = []
    for lease in db_leases.list_active_by_project(project):
        run_id = str(lease.get("run_id") or "")
        items.append({
            "group_id": lease.get("group_id"),
            "run_id": run_id,
            "state": lease.get("state"),
            "acquired_at": lease.get("acquired_at"),
            "heartbeat_at": lease.get("heartbeat_at"),
            "expires_at": lease.get("expires_at"),
            "run_live": ai_invoke_service.is_run_live(run_id),
        })
    return JSONResponse(status_code=200, content={"ok": True, "project": project, "items": items})


@router.post("/leases/{group_id}/release")
def release_ai_invoke_lease(group_id: str, request: Request):
    """Manual escape hatch for a lease its owning process can never release again.
    Declared ahead of GET /{run_id} for the same path-shadowing
    reason as GET /leases above."""
    auth = _require_user(request)
    if isinstance(auth, JSONResponse):
        return auth
    try:
        validate_group_id(group_id)
    except ValueError as exc:
        return _validation_failed([{"loc": "group_id", "msg": str(exc)}])
    project = group_id.split(".", 1)[0]
    if db_projects.get_by_id(project) is None:
        return JSONResponse(status_code=404, content={"code": "project_not_found",
                                                      "message": f"Project not found: {project}"})
    user_id = auth["issued_to"]
    if not (bool(auth.get("is_admin")) or has_permission(user_id, project, "project.run")):
        return JSONResponse(status_code=403, content={"code": "permission_denied",
                                                      "message": "project.run required"})
    try:
        result = ai_invoke_service.force_release_group_lease(group_id)
    except HTTPException as exc:
        return _err(exc)
    return JSONResponse(status_code=200, content=result)


@router.get("/lease-events")
def list_ai_invoke_lease_events(
    group_id: str, request: Request,
    run_id: Optional[str] = None, token_id: Optional[str] = None,
    event_type: Optional[str] = None, since: Optional[str] = None,
    until: Optional[str] = None, limit: int = 200,
):
    """Durable lease/admission forensic history.

    Admin-only on purpose: this is the append-only audit trail behind a
    group's lease acquire/activate/handoff/release/reclaim/admission-reject
    decisions, not a signal ordinary document readers are meant to see -- unlike
    GET /leases above, `project.document.read` is not enough here.
    Declared ahead of GET /{run_id} for the same path-shadowing reason as
    /leases and /leases/{group_id}/release.

    ``since``/``until`` are the time-range filter: inclusive ISO-8601
    bounds on ``created_at`` so an incident window can be isolated instead of
    always pulling the whole group history."""
    auth = _require_user(request)
    if isinstance(auth, JSONResponse):
        return auth
    try:
        validate_group_id(group_id)
    except ValueError as exc:
        return _validation_failed([{"loc": "group_id", "msg": str(exc)}])
    if not bool(auth.get("is_admin")):
        return JSONResponse(status_code=403, content={"code": "permission_denied",
                                                      "message": "admin required"})
    from flowgate.ai.invoke.repository import group_ai_lease_events as db_lease_events

    items = db_lease_events.list_for_group(
        group_id, run_id=run_id, token_id=token_id, event_type=event_type,
        since=since, until=until, limit=limit,
    )
    return JSONResponse(status_code=200, content={"ok": True, "group_id": group_id, "items": items})


@router.get("/{run_id}")
def get_ai_invoke_status(run_id: str, request: Request):
    auth = _require_user(request)
    if isinstance(auth, JSONResponse):
        return auth
    try:
        payload = ai_invoke_service.get_run_detail(run_id)
    except HTTPException as exc:
        return _err(exc)
    # a persisted run outlives its worktree session, so a run id
    # alone could otherwise open another project's run — checked after the lookup,
    # so an unknown id is still a 404 regardless of the caller's permissions.
    project_id = str(payload.get("project_id") or payload.get("group_id") or "").split(".", 1)[0]
    user_id = auth["issued_to"]
    if not (bool(auth.get("is_admin")) or has_permission(user_id, project_id, "project.document.read")):
        return JSONResponse(status_code=403, content={"code": "permission_denied",
                                                      "message": "project.document.read required"})
    return JSONResponse(status_code=200, content=payload)


@router.post("/{run_id}/pause")
def pause_ai_invoke(run_id: str, request: Request):
    """Boundary pause for a continuous run: the in-flight step
    completes, the chain stops before the next token — never a mid-step freeze."""
    auth = _require_user(request)
    if isinstance(auth, JSONResponse):
        return auth
    denied = _require_run_control(auth, run_id)
    if denied is not None:
        return denied
    try:
        return JSONResponse(status_code=200,
                            content=ai_invoke_service.pause_run(run_id, auth["issued_to"]))
    except HTTPException as exc:
        return _err(exc)


@router.post("/{run_id}/cancel")
def cancel_ai_invoke(run_id: str, request: Request):
    auth = _require_user(request)
    if isinstance(auth, JSONResponse):
        return auth
    denied = _require_run_control(auth, run_id)
    if denied is not None:
        return denied
    try:
        return JSONResponse(status_code=200, content=ai_invoke_service.cancel_run(run_id))
    except HTTPException as exc:
        return _err(exc)

