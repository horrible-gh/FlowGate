"""Token issuance endpoint (D020 §2-7).

POST /api/v1/token/issue
Auth: login session cookie (get_current_user dependency)
"""
from __future__ import annotations
from flowgate.ai.prompt import terminal_prompt

import json
import logging
import re
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from flowgate.account.identity.auth.middleware import get_current_user
from flowgate.workspace.document.repository import documents as db_documents
from flowgate.workspace.project.repository import groups as db_groups
from flowgate.ai.invoke.repository import group_ai_leases as db_group_ai_leases
from flowgate.workspace.project.repository import projects as db_projects
from flowgate.flow.workflow.repository import workflow_sequences as db_wfseq
from flowgate.workspace.document.core.constants import is_server_assembled_type
from flowgate.account.identity.rbac.permission import has_permission
from flowgate.workspace.project.templates import provision as template_provision
from flowgate.ai.prompt import invoke_mention as invoke_mention_service
from flowgate.ai.prompt.mention import service as mention_service
from flowgate.infra.process import route_logging
from flowgate.account.identity.tokens import service as token_service
from flowgate.delivery.gate.merge import review as git_service
from flowgate.delivery.gate.merge import review_messages
from flowgate.flow.workflow.decision.service import (
    normalize_continuation_auto_approve_item_seqs,
    normalize_continuation_instruction_mode,
    validate_continuation_auto_approve_item_seqs,
)
from flowgate.shared.id_validators import (
    validate_project_id,
    validate_group_id,
    validate_doc_id,
)
from config import settings

router = APIRouter(prefix="/api/v1", tags=["TokenIssue"])

# this module had NO logger at all, so the incident's
# /token/issue call — which the client used to reach as a silent fallback after an advance
# refusal — left no trace whatsoever and could not be told apart from "never called". Arrival
# and final status are recorded now, under the same correlation id the advance route uses.
_log = route_logging.get_logger(__name__)


class TokenIssueInternalError(RuntimeError):
    """An unexpected /token/issue failure, re-raised with no message of its own.

    0449 TR0005 rev4: the ``except Exception`` branch below used to re-raise the original
    exception unchanged. That exception still has to escape past this router for FastAPI's
    default 500 handling to apply — but escaping the app is exactly what hands it to
    Starlette's ``ServerErrorMiddleware``, which builds the generic response and then
    re-raises so the ASGI server can see it. Uvicorn's own request cycle catches that at the
    server boundary and logs it with ``exc_info=True`` through ``logging.getLogger
    ("uvicorn.error")`` — a logger this module does not own and cannot route through
    :func:`route_logging.log_route_event`'s closed field list. If the escaping exception's
    message ever interpolated the token/mention `_issue_token` was minting (a mint or render
    helper raising mid-step), that text lands in the global server log regardless of anything
    this module does with its own logger. Swapping in this fixed-message type before the
    re-raise (``from None``, so the original is not chained into the printed traceback) keeps
    the "still raises, not swallowed into a response" contract while guaranteeing nothing
    escapes the app boundary but a type name and this literal string.
    """

# Wire scopes accepted on the request, and the TOKEN scope each one is minted under.
# Chat has a dedicated append-only grant; its wire scope also selects the compact mention.
_WIRE_SCOPES = ("new", "edit", "chat", "resolve_conflict")
_WIRE_TOKEN_SCOPE = {"chat": "chat"}


def _finish_chat_handoff(result: dict, mention: Optional[str], user_id: str) -> str:
    """0515 T0009 §9 -- /token/issue's post-mint handoff gate for a CH token.

    Every CH token (read_only / edit / edit_once) is revoked when the mention that
    would hand it to a worker never materializes -- ``one_shot_claimed`` is NOT
    consulted to decide whether cleanup runs (T0009 §9 "do not decide whether cleanup runs
    based on one_shot_claimed"). A one-shot (edit_once) claim that DID win the
    claim CAS additionally has to commit here before the token may leave this
    function: commit() is what turns CLAIMED into CONSUMED and makes the claim
    un-revocable by a later stale-recovery sweep (T0009 §4.3, §5).
    """
    token_id = result["token_id"]
    if not mention:
        token_service.revoke(token_id, reason="chat_mention_build_failed")
        _log.warning(
            "chat_token_revoked_before_handoff token_id=%s user_id=%s",
            token_id, user_id,
        )
        raise HTTPException(
            status_code=500,
            detail={
                "code": "chat_token_revoked_before_handoff",
                "message": (
                    "Conversation mention could not be built; the minted token was revoked."
                ),
            },
        )

    if result.get("one_shot_claimed"):
        from flowgate.interaction.chat.repository import user_chat_source_access as db_source_access
        from flowgate.infra.db.connection import now_iso

        try:
            outcome = db_source_access.commit(user_id, result["project"], result["group_id"], token_id, now_iso())
        except Exception:
            _log.error(
                "chat_one_shot_commit_failed token_id=%s user_id=%s",
                token_id, user_id, exc_info=True,
            )
            # "exception: token revoke + rollback": the marker's post-failure shape
            # is unknown, so roll it back to edit_once explicitly rather than leaving a
            # CLAIMED row nothing will ever recover (the token itself is being revoked,
            # so it can never come back to finish this commit itself).
            token_service.revoke(token_id, reason="chat_one_shot_commit_failed")
            try:
                db_source_access.rollback(token_id, now_iso())
            except Exception:
                _log.warning(
                    "edit_once rollback failed after commit exception for token %s",
                    token_id, exc_info=True,
                )
            raise HTTPException(
                status_code=500,
                detail={
                    "code": "chat_one_shot_commit_failed",
                    "message": (
                        "Committing the one-shot claim failed; the token was revoked "
                        "and the claim rolled back."
                    ),
                },
            ) from None
        if outcome == "ALREADY_CLEARED":
            _log.warning(
                "chat_one_shot_claim_superseded token_id=%s user_id=%s",
                token_id, user_id,
            )
            # A user PATCH or a stale-recovery sweep cleared the marker first (the earlier implementation
            # §3.4, §9) -- handoff never proceeds for this token regardless of cause.
            token_service.revoke(token_id, reason="chat_one_shot_claim_superseded")
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "chat_one_shot_claim_superseded",
                    "message": (
                        "The one-shot claim was cleared before handoff (a newer save "
                        "or recovery landed first)."
                    ),
                },
            )
    return mention


class TokenIssueRequest(BaseModel):
    project: str
    module: Optional[str] = None
    group: str
    # "new" | "edit" | "chat" | "resolve_conflict" | null → auto-determined (T244 §1-2).
    # "chat" mints the dedicated append-only conversation grant.
    action_scope: Optional[str] = None
    doc_ref: Optional[str] = None
    selected_docs: Optional[list] = None  # T384: selected document list (for mention reference doc inclusion)
    # Continuous work (option B): when continuation_target_seq is set,
    # the minted token carries the unmanned-chain stop point + AI-review-mode flag and the
    # mention swaps its Q-guard for the delegation/unmanned block. This is the fallback path;
    # the FE primarily issues the first continuation token via /workflow/advance.
    continuation_target_seq: Optional[int] = None
    continuation_review_mode: bool = False
    merge_id: Optional[int] = None
    continuation_instruction_mode: Optional[str] = None
    # the ai_direct chain's per-item_seq N/T auto-approve selection —
    # this is the fallback direct-issue path, so a fresh selection is validated (422) here
    # too, exactly like /workflow/advance and /ai-invoke/start.
    continuation_auto_approve_item_seqs: Optional[list[int]] = None
    # F175-11: the mode the chat screen showed when the mention was copied; only narrows the stored mode
    # (token_service.narrow_chat_mode). Omitted: the stored mode. Chat only.
    client_source_access_mode: Optional[str] = None


class TokenIssueResponse(BaseModel):
    ok: bool
    raw_token: str
    token_id: str
    expires_at: str
    scratch_dir: str
    action_scope: str                    # resolved action_scope (T244 §1-2)
    doc_ref: Optional[str] = None        # normalized doc_ref (T244 §1-3)
    group_id: Optional[str] = None       # group_id in canonical form (D013 §3-1, T269)
    mention: Optional[str] = None        # M020-format worker mention (when sequence head exists)


@router.post("/token/issue", response_model=TokenIssueResponse)
def issue_token(
    body: TokenIssueRequest,
    request: Request,
    current_user: dict = Depends(get_current_user),
):
    """Token issuance endpoint (D020 §2-7) — see :func:`_issue_token` for the steps.

    This wrapper exists only to record that the request reached this endpoint and how it
    ended (0449 T0004 item 6). Refusals (`HTTPException`) are re-raised untouched — their
    `.detail` is a deliberate, already-safe client message, so the wire contract for those is
    exactly what it was; only the operational record changed. An unexpected failure is not:
    it still ends as a raised exception (never swallowed into a response), but rev4 swaps in
    :class:`TokenIssueInternalError` first, because the original exception has to escape this
    function for FastAPI's generic-500 handling to run, and escaping puts it in front of
    Uvicorn's own ASGI-boundary logging — outside this module's leak-proof logger entirely.
    """
    cid = route_logging.correlation_id(request)
    group_hint = f"{body.project}.{body.module or 'none'}.{body.group}"

    def _log_issue(
        event: str, *, status=None, code=None, group_id=None, token_id=None,
        fault=None, level=logging.INFO,
    ):
        route_logging.log_route_event(
            _log,
            endpoint=route_logging.TOKEN_ISSUE_ENDPOINT,
            event=event,
            status=status,
            code=code,
            doc_id=body.doc_ref,
            group_id=group_id or group_hint,
            token_id=token_id,
            correlation_id=cid,
            fault=fault,
            level=level,
        )

    _log_issue("received", code=body.action_scope or "auto")
    try:
        response = _issue_token(body, request, current_user)
    except HTTPException as exc:
        # A refusal is a decision, not a fault: status + the endpoint's own reason, no body.
        _log_issue("refused", status=exc.status_code, code=f"http_{exc.status_code}")
        raise
    except git_service.GitServiceError as exc:
        # rev4: also a deliberate, structured refusal — status/code/message/details built to be
        # shown, exactly like HTTPException — not the unexpected-fault case the sanitizing
        # branch below exists for. main.py's GitServiceError handler needs the original object
        # (routers/main.py builds the {ok:false, error:{code,message}} envelope from its
        # .status/.code/.message), so this must reach that handler untouched; swallowing it into
        # TokenIssueInternalError below would turn a controlled 404/409 into a bare 500
        # (test_git_service_error_envelope_0233.py pins this).
        _log_issue("refused", status=exc.status, code=f"git_{exc.code}")
        raise
    except Exception as exc:
        # see the same guard in workflow_decision_routes: a
        # `logger.exception` record carries `str(exc)` and the whole traceback, and this is the
        # one endpoint where the exception in flight is most likely to have a raw token in its
        # message. The signature keeps the triage value without the text.
        _log_issue(
            "failed",
            status=500,
            code="internal_error",
            fault=route_logging.exception_signature(exc),
            level=logging.ERROR,
        )
        # rev4: `raise` alone (re-raising `exc` itself) was still a leak — see
        # TokenIssueInternalError's docstring. `exc`'s message never reaches this module's own
        # logger, but it still has to escape this function for the 500 to happen at all, and
        # Uvicorn logs whatever escapes with exc_info=True at the ASGI server boundary, outside
        # route_logging's closed field list entirely. `from None` drops the original from the
        # printed chain so only the fixed message below is ever visible past this point.
        raise TokenIssueInternalError("token issuance failed unexpectedly") from None
    _log_issue(
        "issued",
        status=200,
        code=response.action_scope,
        group_id=response.group_id,
        token_id=response.token_id,
    )
    return response


def _issue_token(
    body: TokenIssueRequest,
    request: Request,
    current_user: dict,
) -> TokenIssueResponse:
    """Token issuance endpoint (D020 §2-7).

    1. Session check (get_current_user)
    2. action_scope validation (if explicit) / auto-determination (if null, T244 §1-2)
    3. Project existence check
    4. Group resolution (group_name → group_id)
    5. Issuance permission check (project.document.read)
    6. doc_ref canonical form validation
    7. token_service.issue() call
    """
    # Step 1: action_scope handling (validate if explicit, defer auto-determination if null)
    if body.action_scope is not None and body.action_scope not in _WIRE_SCOPES:
        raise HTTPException(
            status_code=400,
            detail=f"action_scope must be one of {', '.join(_WIRE_SCOPES)}",
        )
    if body.action_scope == "chat" and not body.doc_ref:
        raise HTTPException(status_code=422, detail="doc_ref is required for chat")
    if (body.client_source_access_mode is not None
            and body.client_source_access_mode not in token_service.CLIENT_SOURCE_ACCESS_VALUES):
        raise HTTPException(status_code=422, detail="client_source_access_mode must be one of "
                            + ", ".join(sorted(token_service.CLIENT_SOURCE_ACCESS_VALUES)))

    # Step 1-b: project_id / group / doc_ref canonical form validation (T261)
    try:
        validate_project_id(body.project)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))

    # Assemble canonical group_id from short group name
    module_part = body.module if body.module else "none"
    canonical_group_id = f"{body.project}.{module_part}.{body.group}"
    try:
        validate_group_id(canonical_group_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    if body.doc_ref is not None:
        try:
            validate_doc_id(body.doc_ref)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc))
    if body.action_scope == "resolve_conflict" and body.merge_id is None:
        raise HTTPException(status_code=422, detail="merge_id is required for resolve_conflict")

    # Step 2: project existence check
    project = db_projects.get_by_id(body.project)
    if project is None:
        raise HTTPException(status_code=404, detail=f"Project not found: {body.project}")

    # Step 3: group resolution
    group_id = _resolve_group(body.project, canonical_group_id)

    # Step 4: issuance permission check (document.read)
    user_id: str = current_user["user_id"]
    if not has_permission(user_id, body.project, "project.document.read"):
        raise HTTPException(
            status_code=403,
            detail="Token issuance permission denied (project.document.read required)",
        )

    # Step 5: doc_ref canonical form validation — moved to Step 1-b in T261

    # Step 6: auto-determine action_scope (T244 §1-2)
    if body.action_scope is not None:
        wire_scope = body.action_scope
    else:
        wire_scope = _determine_action_scope(body.doc_ref)
    # The mention is chosen by the WIRE scope, the token by the mapped one.
    resolved_action_scope = _WIRE_TOKEN_SCOPE.get(wire_scope, wire_scope)
    if body.client_source_access_mode is not None and resolved_action_scope != "chat":
        raise HTTPException(status_code=422, detail="client_source_access_mode is only available for chat")
    if resolved_action_scope == "resolve_conflict" and group_id is None:
        raise HTTPException(status_code=404, detail=f"Group not found: {canonical_group_id}")
    if resolved_action_scope == "resolve_conflict":
        active_lease = db_group_ai_leases.get_active(group_id)
        if active_lease is not None:
            raise HTTPException(
                status_code=403,
                detail=(
                    f"Cannot issue a resolve_conflict token while group '{group_id}' has an "
                    f"active AI-run lease (run_id={active_lease.get('run_id')})."
                ),
            )

    # The dialog request carries the chosen locale in x-locale; persist it on a continuation
    # token so the unmanned self-chain honors it on every hop.
    req_locale = request.headers.get("x-locale") or "ko"
    is_continuous = body.continuation_target_seq is not None

    # this is the direct-issue fallback for an ordinary action_scope='new'
    # token — "here is a token, go write the next document". When the workflow head is a type
    # the server assembles (TSR, from a test run) there is no document for a person to write,
    # so the token would only ever be spent on a submission the inbox now refuses. Refused
    # here too, matching /workflow/advance, so no dead token is ever minted.
    #
    # this used to skip the check whenever `is_continuous` was true, on the
    # theory that an unmanned chain reaching a TSR head is always handed a test_run-scoped
    # token by advance_workflow instead. That theory does not hold *here*: advance_workflow
    # mints its token via a direct in-process call to token_service.issue (see
    # workflow_decision_service.py), never through this HTTP route, so this endpoint is never
    # the legitimate carrier of that hand-off regardless of what the caller puts on the wire.
    # A caller hitting this route directly could set action_scope='new' and tack on any
    # continuation_target_seq to flip is_continuous=true and walk straight past the guard to
    # token_service.issue(action_scope='new') — the exact hand-written-TSR token this gate
    # exists to deny. The check now applies whenever the wire scope is 'new', continuous or
    # not; continuation-mode requests for an ordinary (non-server-assembled) head are untouched.
    if resolved_action_scope == "new" and group_id:
        try:
            _head = db_wfseq.get_pending_head_by_group(group_id, body.project)
        except Exception:  # noqa: BLE001 — stores without workflow support keep the legacy path
            _head = None
        _head_type = str((_head or {}).get("type") or "").upper()
        if is_server_assembled_type(_head_type):
            raise HTTPException(
                status_code=409,
                detail=(
                    f"{_head_type} is assembled by the server from a test run and cannot be "
                    "written by hand. Run the test on the approved TS document."
                ),
            )

    # a fresh selection arriving here is validated  the same way
    # /workflow/advance and /ai-invoke/start do — this endpoint is the fallback direct-issue
    # path (T244 §1-2 docstring on issue_token above).
    continuation_auto_approve_item_seqs: list[int] = []
    if is_continuous:
        try:
            continuation_auto_approve_item_seqs = normalize_continuation_auto_approve_item_seqs(
                body.continuation_auto_approve_item_seqs
            )
            if body.doc_ref and continuation_auto_approve_item_seqs:
                validate_continuation_auto_approve_item_seqs(
                    continuation_auto_approve_item_seqs,
                    body.doc_ref,
                    body.continuation_target_seq,
                )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc))

    # Step 7: issue token
    result = token_service.issue(
        project=body.project,
        group_id=group_id,
        action_scope=resolved_action_scope,
        doc_ref=body.doc_ref,
        issued_to=user_id,
        continuation_target_seq=body.continuation_target_seq,
        continuation_review_mode=body.continuation_review_mode,
        continuation_locale=req_locale if is_continuous else None,
        merge_id=body.merge_id if resolved_action_scope == "resolve_conflict" else None,
        continuation_instruction_mode=(
            normalize_continuation_instruction_mode(body.continuation_instruction_mode)
            if is_continuous else None
        ),
        continuation_auto_approve_item_seqs=(
            continuation_auto_approve_item_seqs if is_continuous else None
        ),
        client_source_access_mode=body.client_source_access_mode,
    )

    # Step 8: build M020 mention (when doc_ref + sequence head exist)
    # Continuous work (the earlier change): a continuation token swaps the mention's Q-guard for the
    # delegation/unmanned/no-stop/autonomous block (mention_service continuous branch).
    if wire_scope == "chat":
        # the browser used to assemble this text itself and throw the
        # server's mention away. It is served from here now, so the [copy mention] path and the
        # in-app AI-invoke path cannot drift. No provider is passed: this mention goes to
        # whoever the user pastes it to, which the server cannot know — the worker fills
        # the slot in, or leaves it out.
        mention = invoke_mention_service.build_conversation_mention(
            doc_id=body.doc_ref,
            project=body.project,
            module=body.module,
            group_name=canonical_group_id,
            raw_token=result["raw_token"],
            token_id=result["token_id"],
            api_base_url=_build_api_base(request),
            # the range is this user's own setting and the server reads it
            # from their authentication. The request body still carries nothing about it.
            user_id=user_id,
            # the capability token_service.issue just fixed on this
            # token, so the mention's CRUD section matches the real grant.
            source_access=result.get("source_access"),
            command_access=result.get("command_access"),
            one_shot_claimed=result.get("one_shot_claimed", False),
            locale=req_locale,
            client_source_access_mode=body.client_source_access_mode,
        )
        # mention-build failure/empty always revokes the just-minted CH
        # token; a one-shot claim that won additionally has to commit before the token
        # (and its mention) may leave this function.
        mention = _finish_chat_handoff(result, mention, user_id)
    else:
        mention = _build_mention_for_token(
            doc_ref=body.doc_ref,
            group_id=group_id,
            project_id=body.project,
            scratch_dir=result["scratch_dir"],
            raw_token=result["raw_token"],
            request=request,
            ref_doc_ids=body.selected_docs,
            action_scope=resolved_action_scope,
            locale=req_locale,
            continuous=is_continuous,
            merge_id=body.merge_id,
            continuous_review_mode=bool(is_continuous and body.continuation_review_mode),
        )

    return TokenIssueResponse(
        ok=True,
        raw_token=result["raw_token"],
        token_id=result["token_id"],
        expires_at=result["expires_at"],
        scratch_dir=result["scratch_dir"],
        action_scope=resolved_action_scope,
        doc_ref=body.doc_ref,
        group_id=result.get("group_id"),
        mention=terminal_prompt.finalize(mention, locale=req_locale) if mention else mention,
    )


def _resolve_group(project_id: str, group_name: str) -> Optional[str]:
    """Resolve group_name → group_id. Direct group_id match → title match."""
    # direct group_id match
    grp = db_groups.get_by_id(group_name)
    if grp and grp.get("project_id") == project_id:
        return grp["group_id"]

    # title match
    grp = _get_group_by_title(project_id, group_name)
    if grp:
        return grp["group_id"]

    return None


def _get_group_by_title(project_id: str, title: str) -> Optional[dict]:
    """Fetch a group by project_id + title."""
    from flowgate.infra.db.connection import get_store
    return get_store()._fetch_one(
        "SELECT * FROM groups WHERE project_id = ? AND title = ? AND deleted_at IS NULL",
        [project_id, title],
    )


# ── T244 helpers ─────────────────────────────────────────────────────────────

def _determine_action_scope(doc_ref_raw: Optional[str]) -> str:
    """Return 'edit' if doc_ref exists in the documents table, else 'new' (T244 §1-2)."""
    if not doc_ref_raw:
        return "new"
    doc = db_documents.get_by_id(doc_ref_raw)
    return "edit" if doc is not None else "new"


# ── M020 mention helpers ──────────────────────────────────────────────────────

from flowgate.workspace.document.core.type_code import DOC_ID_TAIL_RE as _DOC_CODE_RE


def _derive_status(result_doc_id, result_review: str | None) -> str:
    """Derive workflow slot status from result_doc_id + doc_review_status (D030 §2 SSOT)."""
    if result_doc_id is None:
        return "pending"
    if result_review == "approved":
        return "done"
    return "in_progress"


def _build_api_base(request: Request) -> str:
    """Build the OPERATOR-FACING API base URL from the request.

    Operator-facing means: the origin the caller's browser actually reached this
    server on. That is the correct base for mention text a person copies and for
    URLs the browser itself will call back.

    It is NOT the agent-facing base, and it must not be handed to a CLI worker
    process as its API base. A CLI worker runs on the server host and may not be
    able to reach the operator origin at all: in the 0472 B0001 deployment this
    base carries no explicit port, so reusing it for the CLI produced
    ``http://127.0.0.1/flowgate/api/v1``, which falls outside the reverse proxy's
    ``Host: flowgate.stg`` route and answered every worker request with an empty
    200. The agent-facing canonical base is derived from this value in exactly one
    place, ``ai_invoke_service._resolve_agent_api_base``
    (``FLOWGATE_AGENT_API_BASE`` when set, otherwise loopback keeping the explicit
    operator port or ``settings.FLOWGATE_PORT``). Callers pass this operator base
    down and let that resolver do the rewrite; never rewrite it here.
    """
    base = str(request.base_url).rstrip("/")
    context = settings.CONTEXT.rstrip("/")
    return f"{base}{context}/api/v1"


def _build_mention_for_token(
    doc_ref: Optional[str],
    group_id: Optional[str],
    project_id: str,
    scratch_dir: str,
    raw_token: str,
    request: Optional[Request] = None,
    ref_doc_ids: Optional[list] = None,
    action_scope: str = "new",
    locale: str = "ko",
    continuous: bool = False,
    merge_id: Optional[int] = None,
    continuous_review_mode: bool = False,
    # the ENGINE has no Request object — it builds the rework hop's mention
    # from a background thread. The only thing `request` was ever used for here is the API
    # base, so callers that already know it hand it over directly and pass no Request.
    api_base_url: Optional[str] = None,
    # only meaningful with
    # action_scope="resolve_conflict" — whether this run is the merge review's
    # explicit [수정 적용] write turn, which gets an EXTRA mention section (the
    # bound write-plan submission endpoint) that an ordinary resolve/[반려]/
    # propose-only run does not.
    write_requested_by_human: bool = False,
    allow_test_edits: bool = False,
    # (rejection 3): only meaningful with action_scope="resolve_conflict" -
    # whether this run is a merge-review CONVERSATION turn (a question typed at the approval
    # screen) rather than a resolver run. It gets a different prompt entirely.
    review_conversation: bool = False,
) -> Optional[str]:
    """R015 token issuance flow — R018 improved mention generation.

    Returns a mention whenever parent document info is available.
    Generates with placeholders even when no sequence/head exists.
    Includes the 5 most recent group documents in section 4 (section omitted if 0).
    """
    resolved_api_base = api_base_url or _build_api_base(request)
    if action_scope == "resolve_conflict":
        if merge_id is None:
            return None
        if not group_id:
            # an ordinary branch merge has no group — its resolver run is
            # project-scoped and its session is addressed by project.
            _owner_group, owner_project = git_service.merge_session_owner_args(merge_id)
            if not owner_project or owner_project != project_id:
                return None
        if review_conversation:
            return _build_review_conversation_mention(
                group_id=group_id,
                project_id=project_id,
                merge_id=merge_id,
                raw_token=raw_token,
                api_base_url=resolved_api_base,
                write_requested_by_human=write_requested_by_human,
                allow_test_edits=allow_test_edits,
                # work item 4-3 / the design: the history is rendered in the
                # locale of the run that is about to CONSUME it -- the one this mention is
                # being built for -- never in an earlier turn's `source_locale`.
                locale=locale,
            )
        return _build_conflict_mention(
            group_id=group_id,
            project_id=project_id,
            merge_id=merge_id,
            scratch_dir=scratch_dir,
            raw_token=raw_token,
            api_base_url=resolved_api_base,
            write_requested_by_human=write_requested_by_human,
            allow_test_edits=allow_test_edits,
            locale=locale,
        )

    if not doc_ref or not group_id:
        return None

    # Fetch parent document (use canonical doc_ref as-is)
    parent_doc = db_documents.get_by_id(doc_ref)
    if parent_doc is None:
        return None

    # Fetch workflow sequence head — proceed with placeholder if absent
    head_type = ""
    head_status = ""
    # Predecessor document for Section 1 'Document information': the
    # document the current step builds upon. Defaults to the spine doc for the first
    # step or a sequence-less doc; threading fields keep using parent_doc regardless.
    head_context_doc = parent_doc
    # #1 / the earlier implementation: Section 3 'Reference documents' should carry the two most
    # recent predecessor documents (the previous step's result + the one before it)
    # so the worker receives "previous + previous-previous + R" = 3 docs. This mirrors
    # advance_workflow (workflow_decision_service) — the client (NextActionModal) only
    # passes the spine R and the step's own instruction in selected_docs, so without
    # this merge the token path drops the 2-predecessor (e.g. NR is lost when building
    # TR). build_mention dedupes by slash-path, so a predecessor that coincides with an
    # already-selected doc collapses to one line.
    merged_ref_ids = list(ref_doc_ids or [])
    # (B, defensive): resolve the sequence from the doc_ref even when it is a
    # produced child (a slot's result_doc_id, e.g. an approved CH/N) rather than the root
    # R. The root-only get_sequence_by_doc_id returned None for such a doc_ref, dropping
    # head_type/head_status and degrading the mention to a non-next-step copy. The
    # FE now passes the parent R (A fix), but resolving members here keeps the token mention
    # correct if any caller still hands a child doc_ref.
    seq = db_wfseq.get_sequence_for_member_doc(doc_ref)
    if seq is not None:
        head = db_wfseq.get_effective_head(seq["id"])
        if head is not None:
            head_type = head["type"]
            head_status = _derive_status(head.get("result_doc_id"), head.get("result_doc_review_status"))
            pred_doc_id = db_wfseq.get_predecessor_result_doc_id(seq["id"], head.get("id"))
            if pred_doc_id:
                head_context_doc = db_documents.get_by_id(pred_doc_id) or parent_doc
            for _pid in db_wfseq.get_predecessor_result_doc_ids(seq["id"], head.get("id"), limit=2):
                if _pid and _pid not in merged_ref_ids:
                    merged_ref_ids.append(_pid)

    # Recent group documents (R018 §2-3, P005 §3-3) — up to 5.
    # Anchor at the group's latest document, not the workflow-owning parent (whose
    # seq is the group minimum); otherwise docs created after the parent — e.g. a
    # memo produced earlier in this sequence — never appear in the recent-docs list.
    # Fall back to the parent seq for an empty group.
    recent_before_seq = db_documents.get_group_max_seq(group_id) or parent_doc.get("seq", 0)
    group_recent_docs = db_documents.fetch_recent_group_docs(
        group_id=group_id,
        before_seq=recent_before_seq,
        limit=5,
    )

    token_rec = {
        "project": project_id,
        "group_id": group_id,
        "scratch_dir": scratch_dir,
    }
    api_base_url = resolved_api_base
    current_review = _load_current_revision_review(parent_doc) if action_scope == "edit" else None
    edit_reason = (
        "rejected"
        if action_scope == "edit" and parent_doc.get("doc_review_status") == "rejected"
        else "user_comment"
    )
    return mention_service.build_mention_from_token_rec(
        token_rec=token_rec,
        head_type=head_type,
        head_status=head_status,
        parent_doc=parent_doc,
        api_base_url=api_base_url,
        raw_token=raw_token,
        group_recent_docs=group_recent_docs if group_recent_docs else None,
        ref_doc_ids=merged_ref_ids if merged_ref_ids else None,
        action_scope=action_scope,
        current_review=current_review,
        edit_reason=edit_reason,
        locale=locale,
        head_context_doc=head_context_doc,
        continuous=continuous,
        # (incidental): forward the review-mode flag so a continuous
        # review-phase mention carries the Q-allowed review variant, not no-stop.
        continuous_review_mode=continuous_review_mode,
    )


# the marker patterns resolve_conflicts' own parser uses
# (git_service._CONFLICT_OPEN_RE/_CLOSE_RE, git/conflict.py _CONFLICT_BASE_RE/_SEP_RE), so
# chunk N in the mention is chunk N when a `chunks` submission is assembled.
_CHUNK_BASE_RE = re.compile(r"^\|{7}( |$)")
_CHUNK_SEP_RE = re.compile(r"^={7}$")


def _split_conflict_chunks(content: str) -> list[dict]:
    chunks: list[dict] = []
    state: Optional[str] = None
    current = {"ours": [], "base": [], "theirs": []}
    ours_label = ""
    theirs_label = ""
    start_line = 0
    # Line numbers count the way `/remote/read` start_line/end_line do (str.splitlines),
    # so a chunk's range can be read back as-is.
    for line_no, line in enumerate(content.splitlines(), start=1):
        if git_service._CONFLICT_OPEN_RE.match(line):
            state = "ours"
            current = {"ours": [], "base": [], "theirs": []}
            ours_label = line[7:].strip()
            theirs_label = ""
            start_line = line_no
            continue
        if state == "ours" and _CHUNK_BASE_RE.match(line):
            state = "base"
            continue
        if state in ("ours", "base") and _CHUNK_SEP_RE.match(line):
            state = "theirs"
            continue
        if state == "theirs" and git_service._CONFLICT_CLOSE_RE.match(line):
            theirs_label = line[7:].strip()
            chunks.append({
                "ours_label": ours_label,
                "theirs_label": theirs_label,
                "start_line": start_line,
                "end_line": line_no,
                "ours": current["ours"],
                "base": current["base"],
                "theirs": current["theirs"],
            })
            state = None
            continue
        if state in current:
            current[state].append(line)
    return chunks


def _conflict_task_section(kind: str, tr: dict) -> str:
    """The mention's task paragraph — the one part a TR conflict cannot share (TR0019).

    Everything else about a conflict is genuinely the same for both kinds: the same chunk
    payload, the same bound endpoint, the same "no markers left" completion test. The task
    is not. A merge asks "combine these two branches"; a revert asks "remove exactly what
    this TR did and keep everything that landed on top", and an AI told to merge that will
    happily keep both sides — which reads as a clean resolution and silently re-applies the
    commit the person just asked to cancel.
    """
    if kind == "group_update":
        # flowgate.v02test.0068: an update conflict used to get the merge paragraph below. That
        # told the worker a person approves the result (nobody does: the accepted submission IS
        # the commit) and never said which side is which - here the sides are the reverse of a
        # finalize merge.
        return (
            "## Git conflict auto-resolve task (base update)\n"
            "---\n"
            "The base branch is being merged INTO this Flow's own work branch, and both changed "
            "the same lines. In every chunk `ours` (the `<<<<<<< HEAD` block) is THIS FLOW's "
            "branch and `theirs` (the `>>>>>>>` block) is the BASE branch - work other Flows "
            "already merged. `base` is the common ancestor: read it to see what each side "
            "actually changed.\n"
            "Resolve every conflict so that BOTH sides' intent survives: this Flow's work stays, "
            "and nothing the base branch gained is lost. Keeping both blocks verbatim is a "
            "resolution only when the two are genuinely independent; when they are two versions "
            "of the same thing, merge them into the one version that does what both authors "
            "wanted.\n"
            "Git already merged the base branch's other changes into the rest of each conflicted "
            "file. Start from the conflicted file as it is now and replace only the marker "
            "blocks - do NOT submit this Flow's old copy of the file, which would undo those "
            "changes (the server refuses it).\n"
            "Before you decide a chunk, read the whole file and the surrounding code with the "
            "read/grep/glob/diff/log/show tools - a chunk resolved correctly in isolation can "
            "still leave a name undefined, an import dropped or a branch unreachable.\n"
            "Do not ask the user to choose chunks. Produce each resolved file -- its complete "
            "contents, or every one of its chunks resolved -- with all conflict markers "
            "removed, then call the bound resolve endpoint.\n"
            "There is NO human review step here: once the last conflict is accepted the server "
            "commits the merge at once and answers `updated`, and the Git run that was waiting "
            "continues by itself. A 422 answer means nothing was written: read its `details`, "
            "fix exactly what it names and submit again - do not end your run while "
            "`remaining_conflicts` is not empty. If `details.files[].supersede_ready` is present, "
            "resend the same content with that `supersede` declaration added.\n\n"
        )
    if kind not in ("tr_revert", "tr_reapply"):
        # #5 (the resolution came back wrong). This branch used to say two
        # sentences — resolve autonomously, strip the markers — which is a description of a
        # SYNTACTICALLY finished file, not of a correct merge. It also still described the
        # pre-the earlier implementation world where a submission committed: since the earlier implementation a general merge stops at
        # `resolved_pending_review` and a person reads the whole candidate diff, exactly as
        # the tr_* branch below has always told its worker. Both facts belong in the task.
        return (
            "## Git conflict auto-resolve task\n"
            "---\n"
            "Two branches changed the same lines. Resolve every conflict so that BOTH sides' "
            "intent survives — carry over each side's behaviour change, not each side's text. "
            "Keeping both blocks verbatim is a resolution only when the two are genuinely "
            "independent; when they are two versions of the same thing, merge them into the "
            "one version that does what both authors wanted. The `base` block in a zdiff3 "
            "chunk is the common ancestor: read it to see what each side actually changed.\n"
            "Before you decide a chunk, read the whole file and the surrounding code with the "
            "read/grep/glob/diff/log/show tools — a chunk resolved correctly in isolation can "
            "still leave a name undefined, an import dropped or a branch unreachable.\n"
            "Do not ask the user to choose chunks. Produce each resolved file -- its complete "
            "contents, or every one of its chunks resolved -- with all conflict markers "
            "removed, then call the bound resolve endpoint.\n"
            "Your call ends at `resolved_pending_review`, not at a commit: a person reads the "
            "whole candidate diff and presses the approve button. Leave the tree in the state "
            "you would want them to read, and say in your final message which chunks you were unsure "
            "about — an honest doubt is cheaper for them than a confident wrong merge.\n\n"
        )
    code = tr.get("doc_code") or "a TR"
    subject = tr.get("subject") or ""
    if kind == "tr_revert":
        goal = (
            f"The group worktree is UNDOING the commit that {code} made when it was approved "
            f"(\"{subject}\"), and later work touches the same lines.\n"
            "Resolve every file so that ONLY that commit's changes are removed and every later "
            "change survives byte for byte."
        )
    else:
        goal = (
            f"The group worktree is PUTTING BACK the commit that {code} made "
            f"(\"{subject}\") after a rewind cancelled it, and other work has landed since.\n"
            "Resolve every file so that only that commit's changes return and nothing written "
            "after the cancel is lost."
        )
    return (
        "## TR commit conflict — auto-resolve task\n"
        "---\n"
        "This is NOT a branch merge. Do not resolve it by keeping both sides.\n"
        f"{goal}\n"
        "Do not ask the user to choose chunks. Produce complete file contents with all conflict "
        "markers removed, then call the bound resolve endpoint.\n"
        "Your call ends at `resolved_pending_review`, not at a commit: a person reads the diff and "
        "presses the commit button. Leave the tree in the state you would want them to read.\n\n"
    )


# the ko/en/ja procedure copy for the merge-review
# write-plan channel's ONLY instructional text -- the JSON schema, URL, and header lines
# below stay identical across locales (an API contract, not product copy).
_WRITE_PLAN_COPY = {
    "ko": {
        "heading": "## Write plan 제출",
        "intro": (
            "이 재지시는 [수정 적용]으로 시작되었습니다 — 질문/설명이 아니라 실제 소스 변경을 요구합니다. "
            "직접 파일을 쓰는 도구는 이 실행에 없습니다: 아래 anchored write plan을 만들어 이 창구로 "
            "제출하는 것이 유일한 반영 경로이며, 서버가 격리된 곳에서 검증한 뒤 원자적으로 반영하거나 "
            "실패 시 그대로 롤백합니다."
        ),
        "note_test_edits_allowed": (
            "테스트 경로 편집이 이번 재지시에서 허용되었습니다 (allow_test_edits=true) — "
            "제품 코드와 같은 절차로 operations[]에 넣어도 됩니다."
        ),
        "note_test_edits_denied": (
            "테스트 경로(server/tests/**, client/tests/**, 경로 세그먼트 test/tests)의 변경은 "
            "operations[]에 넣지 마십시오 — 이유와 함께 held_test_operations[]에만 넣고, "
            "적용되지 않은 채 사람에게 표시됩니다."
        ),
        "bullet_fingerprint": (
            "- `base_fingerprint`은 위 세션이 보여준 `review_fingerprint`와 정확히 같아야 합니다 (달라졌으면 "
            "제출 전에 read/grep/glob/stat/diff/log/show 도구로 현재 상태를 다시 확인하십시오)."
        ),
        "bullet_anchor": (
            "- `edit`의 `anchor.body_base64`는 치환 대상 자체의 정확한 바이트이며, 적용 전 파일에서 겹치지 "
            "않는 일치 수가 `expected_count`와 정확히 같아야 합니다."
        ),
        "bullet_create_file": (
            "- `create_file`은 세션이 보여준 스냅샷에 없는 경로에만 허용됩니다 — 기존 파일을 덮어쓰는 "
            "fallback이 아닙니다."
        ),
        "bullet_bytes_paths": (
            "- 모든 바이트 필드는 base64입니다. 경로는 프로젝트 소스 루트 상대 경로이며 절대 경로, `..`, "
            "`.git` 내부 경로는 거절됩니다."
        ),
        "bullet_token_binding": (
            "- 이 창구는 이 group_id와 merge_id에 바인딩된 토큰만 받습니다. 다른 git/config/finalize "
            "엔드포인트는 이 토큰으로 접근할 수 없습니다."
        ),
    },
    "en": {
        "heading": "## Write plan submission",
        "intro": (
            "This re-instruction was started with [Apply changes] -- it requires an actual source "
            "change, not a question or an explanation. There is no tool that writes files directly "
            "in this run: building the anchored write plan below and submitting it to this endpoint "
            "is the only path to affect the tree, and the server validates it in isolation before "
            "applying it atomically, or rolling back untouched on failure."
        ),
        "note_test_edits_allowed": (
            "Test-path edits were allowed for this re-instruction (allow_test_edits=true) -- they "
            "may go into operations[] through the same procedure as product code."
        ),
        "note_test_edits_denied": (
            "Do not put changes to test paths (server/tests/**, client/tests/**, any path segment "
            "named test/tests) into operations[] -- put them only into held_test_operations[] with "
            "a reason; they are shown to a human, unapplied."
        ),
        "bullet_fingerprint": (
            "- `base_fingerprint` must exactly match the `review_fingerprint` shown by the session "
            "above (if it has changed, re-check the current state with the read/grep/glob/stat/diff/"
            "log/show tools before submitting)."
        ),
        "bullet_anchor": (
            "- `edit`'s `anchor.body_base64` must be the exact bytes of the replacement target "
            "itself, and the number of non-overlapping matches in the file before applying must "
            "equal `expected_count` exactly."
        ),
        "bullet_create_file": (
            "- `create_file` is only allowed for a path absent from the snapshot the session showed "
            "-- it is not a fallback for overwriting an existing file."
        ),
        "bullet_bytes_paths": (
            "- All byte fields are base64. Paths are relative to the project source root; absolute "
            "paths, `..`, and paths inside `.git` are rejected."
        ),
        "bullet_token_binding": (
            "- This endpoint only accepts a token bound to this group_id and merge_id. Other git/"
            "config/finalize endpoints cannot be reached with this token."
        ),
    },
    "ja": {
        "heading": "## Write plan の提出",
        "intro": (
            "この再指示は[修正を適用]で始まりました — 質問や説明ではなく、実際のソース変更を要求します。"
            "このランには直接ファイルを書き込むツールはありません: 以下のanchored write planを作成して"
            "この窓口に提出することが唯一の反映経路であり、サーバーが分離された場所で検証したうえで"
            "原子的に反映するか、失敗時はそのままロールバックします。"
        ),
        "note_test_edits_allowed": (
            "この再指示ではテストパスの編集が許可されています(allow_test_edits=true) — "
            "製品コードと同じ手順でoperations[]に入れても構いません。"
        ),
        "note_test_edits_denied": (
            "テストパス(server/tests/**、client/tests/**、パスのセグメントがtest/testsのもの)の変更は "
            "operations[]に入れないでください — 理由とともにheld_test_operations[]にのみ入れ、"
            "適用されないまま人に表示されます。"
        ),
        "bullet_fingerprint": (
            "- `base_fingerprint`は上のセッションが示した`review_fingerprint`と正確に一致している必要が "
            "あります(変わっていた場合は提出前にread/grep/glob/stat/diff/log/showツールで現在の状態を "
            "再確認してください)。"
        ),
        "bullet_anchor": (
            "- `edit`の`anchor.body_base64`は置換対象そのものの正確なバイトであり、適用前のファイルで "
            "重複しない一致数が`expected_count`と正確に一致する必要があります。"
        ),
        "bullet_create_file": (
            "- `create_file`はセッションが示したスナップショットに存在しないパスにのみ許可されます "
            "— 既存ファイルを上書きするフォールバックではありません。"
        ),
        "bullet_bytes_paths": (
            "- すべてのバイトフィールドはbase64です。パスはプロジェクトソースルートからの相対パスであり、"
            "絶対パス、`..`、`.git`内部のパスは拒否されます。"
        ),
        "bullet_token_binding": (
            "- この窓口はこのgroup_idとmerge_idに紐づけられたトークンのみを受け付けます。他のgit/config/"
            "finalizeエンドポイントはこのトークンでアクセスできません。"
        ),
    },
}


def _build_write_plan_section(
    *, group_id: Optional[str], merge_id: int, raw_token: str, api_base_url: str, allow_test_edits: bool,
    locale: str = "ko",
) -> str:
    """flowgate.default.0481 T0008 item 1 / L0007 §2.5-§2.9, Q&A on 0009-TR: the
    ONLY way this run's write turn can change the source tree. There is no write
    tool in this run's read-only toolset (SCOPE_BOUND_TOOLS demotes
    action_scope=resolve_conflict to "read") — the anchored plan below, submitted
    to the bound endpoint, is the sole channel, and the server validates and
    applies it in isolation (git_service's L0007 §2.6 apply engine), never trusting the
    plan's own claims about the source tree."""
    from flowgate.delivery.gate.repository import git_integration as db_git

    copy = _WRITE_PLAN_COPY[template_provision.normalize_locale(locale)]
    session = db_git.get_session(merge_id)
    context = db_git.session_context(session) if session is not None else {}
    base_fingerprint = context.get("review_fingerprint") or "<unknown — the review screen was not in a pending state>"
    write_plan_url = f"{api_base_url}{git_service.merge_route_prefix(merge_id, group_id)}/write-plan-token"
    test_edit_note = (
        copy["note_test_edits_allowed"] if allow_test_edits else copy["note_test_edits_denied"]
    )
    example = {
        "schema_version": "flowgate.write-plan.v1",
        "base_fingerprint": base_fingerprint,
        "operations": [
            {
                "operation_id": "op1",
                "kind": "edit",
                "path": "server/modules/example.py",
                "expected_before_blob": "<git blob oid of the file BEFORE this edit>",
                "anchor": {"body_base64": "<exact non-empty preimage bytes, base64>", "expected_count": 1},
                "replacement_bytes_base64": "<replacement bytes, base64>",
                "purpose": "<non-empty reason>",
            },
            {
                "operation_id": "op2",
                "kind": "create_file",
                "path": "server/modules/new_file.py",
                "absent": True,
                "content_bytes_base64": "<complete bytes, base64>",
                "mode": "100644",
                "purpose": "<non-empty reason>",
            },
        ],
        "held_test_operations": [],
    }
    return (
        f"{copy['heading']}\n"
        "---\n"
        f"{copy['intro']}\n\n"
        f"POST {write_plan_url}\n"
        f"Authorization: Bearer {raw_token}\n"
        "Content-Type: application/json\n\n"
        "```json\n"
        f"{json.dumps(example, ensure_ascii=False, indent=2)}\n"
        "```\n\n"
        f"{copy['bullet_fingerprint']}\n"
        f"{copy['bullet_anchor']}\n"
        f"{copy['bullet_create_file']}\n"
        f"{copy['bullet_bytes_paths']}\n"
        f"- {test_edit_note}\n"
        f"{copy['bullet_token_binding']}\n\n"
    )


# (rejection 3): how much of the approval screen's chat is replayed to
# the run answering it, and how much of one turn survives the replay. Both caps exist so a
# long review cannot push the task section out of a model's context, not for privacy.
_REVIEW_CONVERSATION_MAX_TURNS = 20
_REVIEW_CONVERSATION_MAX_TURN_CHARS = 1500
_REVIEW_CONVERSATION_MAX_FILES = 80


def _build_review_conversation_mention(
    *,
    group_id: Optional[str],
    project_id: str,
    merge_id: int,
    raw_token: str,
    api_base_url: str,
    write_requested_by_human: bool = False,
    allow_test_edits: bool = False,
    locale: str = "ko",
) -> Optional[str]:
    """The prompt for a merge-review CONVERSATION turn (0481 T0010 rev6, rejection 3).

    A question typed into the approval screen used to be launched with
    `_build_conflict_mention`: "two branches changed the same lines, resolve every
    conflict, produce complete file contents, call the bound resolve endpoint", followed
    by a conflict-session dump that is empty by then -- the conflicts were resolved before
    the review even opened. Nothing in it said a human was waiting for an answer, and not
    one turn of the conversation was included. So the run did what it was told: it reported
    "conflict_count: 0, chunks: [], there is nothing to resolve, tell me what is confusing",
    it could not resolve "what was the problem THIS time?" to anything, and when it obeyed
    the endpoint instruction anyway its submission re-froze the candidate -- which made its
    own answer stale and deleted it. This mention replaces all three: the task is to answer,
    the conversation is replayed, and there is no resolve endpoint in it (resolve_conflicts
    refuses one from this run regardless).
    """
    _owner_group, owner_project = git_service.merge_session_owner_args(merge_id, group_id)
    brief = (
        git_service.review_conversation_brief(None, merge_id, project_id=owner_project)
        if owner_project else git_service.review_conversation_brief(group_id, merge_id)
    )
    if not brief:
        return None

    changes = brief.get("changes") or []
    shown = changes[:_REVIEW_CONVERSATION_MAX_FILES]
    changed_lines = "\n".join(
        f"- {(row.get('status') or '?')} {row.get('path')}" for row in shown
    ) or "- (no changed paths recorded)"
    if len(changes) > len(shown):
        changed_lines += f"\n- ... and {len(changes) - len(shown)} more"

    turns = (brief.get("conversation") or [])[-_REVIEW_CONVERSATION_MAX_TURNS:]
    lines = []
    for index, turn in enumerate(turns, start=1):
        who = "reviewer" if turn.get("role") == "human" else "you (AI)"
        status = turn.get("status") or ""
        tag = f" [{status}]" if status and status != "accepted" else ""
        body = " ".join((turn.get("message") or "").split())
        if len(body) > _REVIEW_CONVERSATION_MAX_TURN_CHARS:
            body = body[:_REVIEW_CONVERSATION_MAX_TURN_CHARS] + " ...(truncated)"
        # work item 4 / the design: two shapes live in this log at once and
        # both have to replay. A turn WITH `message_code` is a server notice -- rendered
        # here, in this run's locale -- and its `message`, when there is one, is the
        # previous run's own answer, which is content and stays verbatim on its own line.
        # A turn WITHOUT a code is a legacy record (or a human/AI message) and is read
        # exactly as it was stored. Neither shape may produce an empty line: a turn with
        # no code and no text still says what state it ended in.
        # Rejection finding: only `body` used to be bounded here, so a large
        # write plan's `paths` -- interpolated verbatim into the rendered notice -- made
        # this line unbounded where the old stored `message` sentence would have been
        # truncated. The rendered notice gets the SAME cap, applied separately from body's.
        code = turn.get("message_code")
        if code:
            notice = " ".join(review_messages.render_turn_message(
                code, turn.get("message_params"), locale, status,
            ).split())
            if len(notice) > _REVIEW_CONVERSATION_MAX_TURN_CHARS:
                notice = notice[:_REVIEW_CONVERSATION_MAX_TURN_CHARS] + " ...(truncated)"
            lines.append(f"[{index}] {who}{tag}: {notice}")
            if body:
                lines.append(f"    answer: {body}")
        elif body:
            lines.append(f"[{index}] {who}{tag}: {body}")
        else:
            notice = " ".join(
                review_messages.render_turn_message(None, None, locale, status).split()
            )
            if len(notice) > _REVIEW_CONVERSATION_MAX_TURN_CHARS:
                notice = notice[:_REVIEW_CONVERSATION_MAX_TURN_CHARS] + " ...(truncated)"
            lines.append(f"[{index}] {who}{tag}: {notice}")
        # §2.1: the causes of a failed apply are DIAGNOSTIC data, not product copy --
        # handed over structured, the same way `last_error` below is, never folded into
        # the sentence above.
        turn_errors = turn.get("apply_errors")
        if isinstance(turn_errors, list) and turn_errors:
            lines.append(f"    apply_errors: {json.dumps(turn_errors, ensure_ascii=False)}")
    history = "\n".join(lines) or "(empty - the message above is the first turn)"

    last_error = brief.get("last_error")
    held = brief.get("held_test_operations") or []
    extra = ""
    if last_error:
        extra += f"last_error: {json.dumps(last_error, ensure_ascii=False)}\n"
    if held:
        extra += f"held_test_operations: {len(held)} (submitted earlier, not applied)\n"

    write_plan_section = (
        _build_write_plan_section(
            group_id=group_id, merge_id=merge_id, raw_token=raw_token,
            api_base_url=api_base_url, allow_test_edits=allow_test_edits,
            locale=locale,
        )
        if write_requested_by_human else ""
    )
    write_note = (
        "The reviewer asked for the change to be applied, so this turn MAY also submit one "
        "anchored write "
        "plan through the section below. Answer first; the plan is optional and is applied "
        "by the server, never by you.\n"
        if write_requested_by_human else
        "This turn changes nothing. You have read-only source tools and no write channel: "
        "your entire output is your final message.\n"
    )

    return (
        terminal_prompt.prepare("## Document information\n"
        "---\n"
        f"project: {project_id}\n"
        + (f"group: {group_id}\n" if group_id else "owner: branch_merge (project-scoped, no group)\n")
        + "type: merge_review_conversation\n"
        f"merge_id: {merge_id}\n\n"
        "## Merge review conversation - your task\n"
        "---\n"
        "A human reviewer is at the merge approval screen, reading a frozen commit "
        "candidate, and has just sent you the message in the section above. Answer it.\n"
        "This is NOT a conflict-resolution job. The conflicts were resolved before this "
        "review opened, there is nothing left to resolve, and a resolution submitted from a "
        "conversation turn is refused (409 review_conversation_cannot_resolve) precisely "
        "because it would re-freeze the candidate the reviewer is reading and throw your own "
        "answer away with it.\n"
        "Read '## Conversation so far' BEFORE you answer. The new message is almost always a "
        "follow-up to it - \"what was the problem this time?\" points at the turns above, not "
        "at the current state of the working tree - and answering a question about an earlier "
        "failure with a fresh report of `git status` is the exact behaviour this screen was "
        "rejected for. Never ask the reviewer to repeat something that is already in that "
        "section.\n"
        "Use the read/grep/glob/diff/log/show tools when the answer needs evidence: the "
        "candidate below names both commits and every path the merge would carry, so you can "
        "read either side and say what actually changed.\n"
        "Answer in the language the reviewer wrote in. If you do not know, say so plainly and "
        "say what you would need to find out - that is an answer; a confident guess is not.\n"
        + write_note
        + "\n"
        + write_plan_section
        + "## Review candidate\n"
        "---\n"
        f"review_state: {brief.get('review_state')}\n"
        f"base_head: {brief.get('base_head')}\n"
        f"merge_head: {brief.get('merge_head')}\n"
        f"resolved_by: {brief.get('resolver_provider') or '(unknown)'}\n"
        + extra
        + f"changed paths ({len(changes)}):\n"
        f"{changed_lines}\n\n"
        "## Conversation so far\n"
        "---\n"
        "Oldest first. 'reviewer' is the human at the approval screen; 'you (AI)' is an "
        "earlier turn of this same conversation, possibly by another provider. A [tag] is "
        "that turn's outcome. The reviewer's newest message is NOT repeated here - it is the "
        "one at the top of this prompt.\n"
        f"{history}\n", kind='merge_review', locale=locale)
    )


_SUPERSEDE_MENTION_SECTION = (
    # the one case where the correct result equals one side verbatim.
    # Worded as a narrow exception with server-side evidence, never as a shortcut.
    "For a target-side move, use companion_candidates from the conflict payload. On the original "
    "file send companion_files: [{path, content}] with the moved file in full, preserving the "
    "incoming chunk there, and supersede side=ours with a reason. Unrelated paths are rejected.\n\n"
    "## Superset declaration (`supersede`)\n"
    "---\n"
    "A chunk resolved to exactly one side's text, where BOTH sides changed it, is rejected "
    "with 422 `conflict_side_dropped` (the response lists every such file, chunk and line range). "
    "Normally the fix is to merge both sides' changes into that chunk.\n"
    "Only when the side you kept ALREADY contains the other side's changes (each line the "
    "other side added over `base` is still there verbatim, or was changed in the same place) "
    "may you declare it on that file. The same holds when the kept side restructured the code "
    "(a function split or rewritten) so the other side's lines no longer fit in place: every "
    "line the other side added must then still be somewhere in the file you submit - moved "
    "into the new structure, or reworded there - and a line that has no counterpart anywhere "
    "in the file must be added back before you declare:\n\n"
    "{\"path\": \"...\", \"content\": \"...\", "
    "\"supersede\": {\"side\": \"ours|theirs\", \"reason\": \"<why the kept side contains the other side>\"}}\n\n"
    "The server checks the evidence and rejects a false declaration with 422 "
    "`conflict_supersede_invalid` (declared side not the one kept, a line of the other side "
    "removed outright, fewer lines kept than changed, or no rejected chunk in that file). "
    "A declared merge is never auto-approved: a person reads the replaced lines before approving. "
    "Do not invent lines to make a one-side resolution look merged.\n\n"
)


_SUPERSEDE_REVIEW_SENTENCE = (
    "A declared merge is never auto-approved: a person reads the replaced lines before approving. "
)
assert _SUPERSEDE_REVIEW_SENTENCE in _SUPERSEDE_MENTION_SECTION


def _build_conflict_mention(
    *,
    group_id: Optional[str],
    project_id: str,
    merge_id: int,
    scratch_dir: str,
    raw_token: str,
    api_base_url: str,
    write_requested_by_human: bool = False,
    allow_test_edits: bool = False,
    locale: str = "ko",
) -> Optional[str]:
    # an ordinary branch merge is listed and resolved through its project-scoped
    # routes; everything else in this mention (chunks, inline limit, reading contract,
    # supersede, write plan) is the same contract.
    _owner_group, owner_project = git_service.merge_session_owner_args(merge_id, group_id)
    conflicts = (
        git_service.list_conflicts(None, merge_id, project_id=owner_project)
        if owner_project else git_service.list_conflicts(group_id, merge_id)
    )
    files = conflicts.get("files") or []
    resolve_url = f"{api_base_url}{git_service.merge_route_prefix(merge_id, group_id)}/resolve-token"
    eol_only = set(conflicts.get("eol_only_paths") or [])
    open_files: list[tuple[dict, list[dict]]] = []
    resolved_files: list[dict] = []
    for file in files:
        # 2026-09-23 incident: each file used to also carry `raw_content: content` — the
        # whole file a second time — which alone produced a ~3.94M-char prompt.
        chunks = _split_conflict_chunks(file.get("content") or "")
        if chunks:
            open_files.append((file, chunks))
        else:
            resolved_files.append({
                "path": file.get("path"),
                "reason": "eol_only" if file.get("path") in eol_only else "resolved",
            })
    # chunk TEXT rides along only while the whole set is small. Past that the
    # mention carries where each chunk is and the worker reads it through the remote
    # source tools — 0594's real conflicts (24 chunks, ~53k chars of chunk JSON) would
    # otherwise make the first prompt scale with the conflict, not with the task.
    inline = sum(
        len(json.dumps(chunks, ensure_ascii=False, indent=2)) for _file, chunks in open_files
    ) <= CONFLICT_INLINE_CHUNKS_MAX_CHARS
    chunks_payload = [
        {
            "path": file.get("path"),
            "conflict_count": file.get("conflict_count"),
            "chunks": chunks if inline else [_conflict_chunk_location(i, c) for i, c in enumerate(chunks, 1)],
        }
        for file, chunks in open_files
    ]
    kind = conflicts.get("kind") or "merge"
    tr = conflicts.get("tr_conflict") or {}
    payload = {
        "group_id": group_id,
        "merge_id": merge_id,
        "kind": kind,
        **({"project_id": owner_project, "owner_type": "branch_merge",
            "source_branch": conflicts.get("source_branch"),
            "target_branch": conflicts.get("target_branch")} if owner_project else {}),
        "branch": conflicts.get("branch"),
        "base_branch": conflicts.get("base_branch"),
        "tr_conflict": conflicts.get("tr_conflict") or None,
        "refs": conflicts.get("refs") or None,
        **({"sides": {"ours": "this Flow's branch", "theirs": "the base branch"}}
           if kind == "group_update" else {}),
        "chunk_text": "inline" if inline else "omitted",
        "files": chunks_payload,
    }
    if conflicts.get("companion_candidates"):
        payload["companion_candidates"] = conflicts["companion_candidates"]
    if resolved_files:
        payload["resolved_files"] = resolved_files
    write_plan_section = (
        _build_write_plan_section(
            group_id=group_id, merge_id=merge_id, raw_token=raw_token,
            api_base_url=api_base_url, allow_test_edits=allow_test_edits,
            locale=locale,
        )
        if write_requested_by_human else ""
    )
    binding = (
        "The bearer token is bound to exactly this project's branch merge (merge_id) — it has no "
        "group. Other git/config/finalize endpoints are not authorized.\n\n"
        if owner_project else
        "The bearer token is bound to exactly this group_id and merge_id. Other git/config/finalize endpoints are not authorized.\n\n"
    )
    return (
        terminal_prompt.prepare("## Document information\n"
        "---\n"
        f"project: {project_id}\n"
        + (
            f"group: {group_id}\n" if not owner_project else
            "owner: branch_merge (project-scoped, no group)\n"
            f"source_branch: {conflicts.get('source_branch')}\n"
            f"target_branch: {conflicts.get('target_branch')}\n"
        )
        + "type: git_conflict\n"
        f"merge_id: {merge_id}\n\n"
        + _conflict_task_section(kind, tr)
        + "## Bound resolve endpoint\n"
        "---\n"
        f"POST {resolve_url}\n"
        f"Authorization: Bearer {raw_token}\n"
        "Content-Type: application/json\n\n"
        "{\n"
        "  \"files\": [\n"
        "    {\"path\": \"<project-source-root relative path>\", \"content\": \"<complete resolved file content>\"}\n"
        "  ],\n"
        "  \"complete\": true\n"
        "}\n\n"
        "Instead of `content`, a file may carry `chunks`: one object for every chunk of that "
        "file, with `chunk` (its number in the conflict session below) and `content` (the lines "
        "that replace its whole marker block). The server rebuilds the file from them and checks "
        "it exactly like `content`.\n\n"
        + binding
        + (
            # an update conflict has no reviewer: the accepted submission is the commit.
            _SUPERSEDE_MENTION_SECTION.replace(_SUPERSEDE_REVIEW_SENTENCE, "")
            if kind == "group_update" else _SUPERSEDE_MENTION_SECTION
        )
        + write_plan_section
        + _conflict_reading_section(
            api_base_url, inline=inline, has_open=bool(open_files),
            refs=payload["refs"], kind=kind,
        )
        + _conflict_remote_source_section(api_base_url, raw_token)
        + "## Conflict session\n"
        "---\n"
        "```json\n"
        f"{_conflict_session_json(payload)}\n"
        "```\n", kind='conflict', locale=locale)
    )


# the most chunk JSON the mention still inlines as text. A single small
# conflict (the everyday case) keeps its chunks in the prompt; 0594's 24 real chunks
# (~53k chars) do not.
CONFLICT_INLINE_CHUNKS_MAX_CHARS = 4_000


def _conflict_chunk_location(index: int, chunk: dict) -> dict:
    """Where a chunk is, without its text: marker lines plus each side's line count."""
    return {
        "chunk": index,
        "start_line": chunk["start_line"],
        "end_line": chunk["end_line"],
        "ours_lines": len(chunk["ours"]),
        "base_lines": len(chunk["base"]),
        "theirs_lines": len(chunk["theirs"]),
    }


def _conflict_session_json(value, level: int = 0) -> str:
    """``json.dumps(indent=2)`` except that an object holding only scalars stays on one
    line — a chunk location is one line, not eight."""
    pad = "  " * (level + 1)
    if isinstance(value, dict) and value:
        if not any(isinstance(v, (dict, list)) for v in value.values()):
            # Location rows repeat many times. Keep one readable row per chunk,
            # but omit redundant JSON spaces so transport guidance fits as well.
            return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
        items = ",\n".join(
            f"{pad}{json.dumps(k, ensure_ascii=False)}: {_conflict_session_json(v, level + 1)}"
            for k, v in value.items()
        )
        return "{\n" + items + "\n" + "  " * level + "}"
    if isinstance(value, list) and value:
        items = ",\n".join(f"{pad}{_conflict_session_json(v, level + 1)}" for v in value)
        return "[\n" + items + "\n" + "  " * level + "]"
    return json.dumps(value, ensure_ascii=False)


def _conflict_remote_source_section(api_base_url: str, raw_token: str) -> str:
    """The "Remote project source CRUD" section every other worker mention carries
    (NR0003 §3.4: the conflict mention never had it, so the read tools its task paragraph
    asks for had no address). English, like the rest of this mention; the tool list is
    tool_registry's judgment for resolve_conflict — the read tools only."""
    section = mention_service._remote_source_crud_section(
        api_base_url, raw_token, None, "en", action_scope="resolve_conflict",
    )
    return section + "\n\n" if section else ""


def _conflict_reading_section(
    api_base_url: str, *, inline: bool, has_open: bool, refs: Optional[dict],
    kind: str = "merge",
) -> str:
    """How to read the conflicts and hand the result back (0608 T0005, NR0003 §3.4/§8)."""
    if not has_open:
        return (
            "## Reading the conflicts\n"
            "---\n"
            "No file in this session has conflict markers left (see `resolved_files`). "
            "Finish with {\"files\": [], \"complete\": true} to the bound resolve endpoint.\n\n"
        )
    read_url = f"{api_base_url}/remote/read"
    lines = [
        "## Reading the conflicts",
        "---",
        "`files` lists every file that still has conflicts. For each chunk, `start_line`/"
        "`end_line` are the 1-based lines of its `<<<<<<<` and `>>>>>>>` markers in the "
        "conflicted file as it is now.",
        (
            "The chunk text is included below."
            if inline else
            "The chunk text is NOT included — read it with the remote source tools."
        ),
        f"- A chunk and its surroundings: POST {read_url} "
        "{\"path\": \"<path>\", \"start_line\": <max(1, start_line - 40)>, "
        "\"end_line\": <end_line + 40>} "
        "with the bearer token below. This reads the conflicted file itself, which is not "
        "your working directory's copy.",
    ]
    if refs:
        # an update conflict merges the base INTO the group branch: the sides are reversed.
        ours_name, theirs_name = (
            ("this Flow's branch", "the base branch") if kind == "group_update"
            else ("the base branch", "the group branch")
        )
        lines.append(
            f"- Whole versions of each side: add \"ref\": \"{refs.get('ours')}\" (ours, "
            f"{ours_name}) or \"ref\": \"{refs.get('theirs')}\" (theirs, {theirs_name})."
        )
    lines += [
        "- Remote write, patch and remove are not available to this run. The bound resolve "
        "endpoint is the only way to change a file, and it validates every chunk.",
        "- Build each resolved file with a script in your scratch directory "
        "(FLOWGATE_SCRATCH): fetch the conflicted file, replace each chunk, and let the script "
        "JSON-encode the request body. Do not type a large file into JSON by hand; sending "
        "`chunks` instead of `content` keeps the body to the resolved chunks. You may "
        "send files one at a time with \"complete\": false and set \"complete\": true on the last. "
        "Each accepted call answers with `remaining_conflicts`.",
        "- `resolved_files` need nothing from you. `eol_only` means both sides differed only "
        "in CRLF/LF and the file was already merged on normalised line endings.",
    ]
    return "\n".join(lines) + "\n\n"

def _load_current_revision_review(doc: dict) -> Optional[dict]:
    """Return the latest review only when it targets the document's current revision."""
    from flowgate.workspace.document.repository import document_reviews as db_reviews

    row = db_reviews.get_latest_by_doc(doc.get("doc_id", ""))
    if row is None:
        return None
    current_revision = int(doc.get("revision_no") or 0)
    if int(row.get("revision_no") or 0) != current_revision:
        return None
    raw_findings = row.get("findings")
    findings: list = []
    if isinstance(raw_findings, str):
        try:
            parsed = json.loads(raw_findings)
            if isinstance(parsed, list):
                findings = parsed
        except (TypeError, ValueError):
            findings = []
    elif isinstance(raw_findings, list):
        findings = raw_findings
    return {
        "revision_no": current_revision,
        "verdict": row.get("verdict"),
        "findings": findings,
        "comment": row.get("comment"),
        "reviewed_at": row.get("reviewed_at"),
    }

