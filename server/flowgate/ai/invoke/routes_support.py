"""Request models, scope tables and helpers of the AI invoke endpoints.

Moved out of ``routes`` unchanged so that module stays as small as its route list allows;
``routes`` re-exports every name, so ``routes.<name>`` keeps working. The route handlers,
``_require_user`` (the caller check every handler starts with) and the helpers that use the
upper-layer hooks stay in ``routes``.
"""
from __future__ import annotations

from typing import Optional

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from flowgate.workspace.document.repository import documents as db_docs
from flowgate.account.identity.rbac.permission import has_permission
from flowgate.ai.invoke import service as ai_invoke_service
from flowgate.ai.prompt import invoke_mention as invoke_mention_service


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
    # The [allow this time] the user pressed on a blocked answer: this one call may do what was blocked. Chat only, and
    # only together with client_request_id.
    edge_allowance_id: Optional[str] = None
    # The messages that wait for this answer (sent while the chat's AI was answering). The call's context reaches back
    # to the oldest one no AI turn has read. Chat only.
    pending_message_seqs: Optional[list[int]] = None


# More than a browser keeps waiting per chat.
PENDING_MESSAGE_SEQS_MAX = 100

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


class ChatStartCancelRequest(BaseModel):
    doc_ref: str
    client_request_id: str
