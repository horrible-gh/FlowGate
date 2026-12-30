"""Token issuance endpoint.

POST /api/v1/token/issue
Auth: login session cookie (get_current_user dependency)
"""
from __future__ import annotations

import logging
from typing import Optional

import sqlalchemy as sa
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
from flowgate.ai.prompt import invoke_mention as invoke_mention_service
from flowgate.infra.db import tables
from flowgate.infra.process import route_logging
from flowgate.account.identity.tokens import service as token_service
from flowgate.flow.workflow.decision.service import (
    normalize_continuation_auto_approve_item_seqs,
    normalize_continuation_instruction_mode,
    validate_continuation_auto_approve_item_seqs,
)
from flowgate.shared import ai_run_ports
from flowgate.shared.id_validators import (
    validate_project_id,
    validate_group_id,
    validate_doc_id,
)
from config import settings

# The conflict / write-plan mention builders live in ``conflict_mention`` and the merge-review
# conversation mention in ``review_mention``. Every name this module used to define there is
# re-exported here, so ``flowgate.account.identity.tokens.routes`` keeps its API. The higher-layer
# modules both halves use (``git_service``, ``mention_service``, ``terminal_prompt``) are imported
# once, in ``conflict_mention``, and taken from there.
from flowgate.account.identity.tokens.conflict_mention import (  # noqa: F401
    CONFLICT_INLINE_CHUNKS_MAX_CHARS, _CHUNK_BASE_RE, _CHUNK_SEP_RE, _SUPERSEDE_MENTION_SECTION,
    _SUPERSEDE_REVIEW_SENTENCE, _WRITE_PLAN_COPY, _build_conflict_mention, _build_write_plan_section,
    _conflict_chunk_location, _conflict_reading_section, _conflict_remote_source_section,
    _conflict_session_json, _conflict_task_section, _split_conflict_chunks,
    git_service, mention_service, terminal_prompt,
)
from flowgate.account.identity.tokens.review_mention import (  # noqa: F401
    _REVIEW_CONVERSATION_MAX_FILES, _REVIEW_CONVERSATION_MAX_TURN_CHARS, _REVIEW_CONVERSATION_MAX_TURNS,
    _build_review_conversation_mention, _load_current_revision_review,
)

router = APIRouter(prefix="/api/v1", tags=["TokenIssue"])

_g = tables.groups.c

# this module had NO logger at all, so the incident's
# /token/issue call — which the client used to reach as a silent fallback after an advance
# refusal — left no trace whatsoever and could not be told apart from "never called". Arrival
# and final status are recorded now, under the same correlation id the advance route uses.
_log = route_logging.get_logger(__name__)


class TokenIssueInternalError(RuntimeError):
    """An unexpected /token/issue failure, re-raised with no message of its own.

    The ``except Exception`` branch below used to re-raise the original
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
    """/token/issue's post-mint handoff gate for a CH token.

    Every CH token (read_only / edit / edit_once) is revoked when the mention that
    would hand it to a worker never materializes -- ``one_shot_claimed`` is NOT
    consulted to decide whether cleanup runs. A one-shot (edit_once) claim that DID win the
    claim CAS additionally has to commit here before the token may leave this
    function: commit() is what turns CLAIMED into CONSUMED and makes the claim
    un-revocable by a later stale-recovery sweep.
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
        from flowgate.infra.db.connection import get_store, now_iso

        try:
            with get_store().transaction():
                outcome = db_source_access.commit(
                    user_id, result["project"], result["group_id"], token_id, now_iso())
                if outcome == "COMMITTED":
                    ai_run_ports.chat_edge_edit_once_committed(token_id)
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
            # A user PATCH or a stale-recovery sweep cleared the marker first;
            # handoff never proceeds for this token regardless of cause.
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
        ai_run_ports.chat_edge_handed_over(token_id)
    return mention


class TokenIssueRequest(BaseModel):
    project: str
    module: Optional[str] = None
    group: str
    # "new" | "edit" | "chat" | "resolve_conflict" | null → auto-determined.
    # "chat" mints the dedicated append-only conversation grant.
    action_scope: Optional[str] = None
    doc_ref: Optional[str] = None
    selected_docs: Optional[list] = None  # Selected document list (for mention reference doc inclusion)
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
    # The mode the chat screen showed when the mention was copied; only narrows the stored mode
    # (token_service.narrow_chat_mode). Omitted: the stored mode. Chat only.
    client_source_access_mode: Optional[str] = None


class TokenIssueResponse(BaseModel):
    ok: bool
    raw_token: str
    token_id: str
    expires_at: str
    scratch_dir: str
    action_scope: str                    # resolved action_scope
    doc_ref: Optional[str] = None        # normalized doc_ref
    group_id: Optional[str] = None       # group_id in canonical form
    mention: Optional[str] = None        # Worker mention (when sequence head exists)


@router.post("/token/issue", response_model=TokenIssueResponse)
def issue_token(
    body: TokenIssueRequest,
    request: Request,
    current_user: dict = Depends(get_current_user),
):
    """Token issuance endpoint — see :func:`_issue_token` for the steps.

    This wrapper exists only to record that the request reached this endpoint and how it
    ended. Refusals (`HTTPException`) are re-raised untouched — their
    `.detail` is a deliberate, already-safe client message, so the wire contract for those is
    exactly what it was; only the operational record changed. An unexpected failure is not:
    it still ends as a raised exception (never swallowed into a response), but the wrapper swaps in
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
        # The Git error handler needs the original status, code, and message.
        # Wrapping a controlled 404 or 409 here would turn it into a 500.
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
    """Token issuance endpoint.

    1. Session check (get_current_user)
    2. action_scope validation (if explicit) / auto-determination (if null)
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

    # Step 1-b: project_id / group / doc_ref canonical form validation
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

    # Canonical doc_ref validation already ran before group resolution.

    # Step 6: auto-determine action_scope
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
    # path.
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

    # Step 8: build worker mention (when doc_ref + sequence head exist)
    # Continuous work: a continuation token swaps the mention's Q-guard for the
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
            one_shot_claimed=bool(result.get("one_shot_claimed") or result.get("edit_once_carried")),
            locale=req_locale,
            client_source_access_mode=result.get("client_source_access_mode"),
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

    if mention:
        mention = terminal_prompt.finalize(mention, locale=req_locale)
        if wire_scope == "chat":
            # last of all: nothing settles the text again after it
            mention = ai_run_ports.chat_edge_prompt(mention, result, req_locale)

    return TokenIssueResponse(
        ok=True,
        raw_token=result["raw_token"],
        token_id=result["token_id"],
        expires_at=result["expires_at"],
        scratch_dir=result["scratch_dir"],
        action_scope=resolved_action_scope,
        doc_ref=body.doc_ref,
        group_id=result.get("group_id"),
        mention=mention,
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
        sa.select(tables.groups).where(_g.project_id == project_id, _g.title == title, _g.deleted_at.is_(None)))


# ── Action scope helpers ─────────────────────────────────────────────────────────────

def _determine_action_scope(doc_ref_raw: Optional[str]) -> str:
    """Return 'edit' if doc_ref exists in the documents table, else 'new'."""
    if not doc_ref_raw:
        return "new"
    doc = db_documents.get_by_id(doc_ref_raw)
    return "edit" if doc is not None else "new"


# ── Worker mention helpers ──────────────────────────────────────────────────────

from flowgate.workspace.document.core.type_code import DOC_ID_TAIL_RE as _DOC_CODE_RE


def _derive_status(result_doc_id, result_review: str | None) -> str:
    """Derive workflow slot status from result_doc_id + doc_review_status."""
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
    able to reach the operator origin at all: if this
    base carries no explicit port, reusing it for the CLI can produce
    ``http://127.0.0.1/flowgate/api/v1``, which can fall outside the reverse proxy's
    configured host route and return an empty 200 to worker requests. The agent-facing canonical base is derived from this value in exactly one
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
    # explicit [Apply changes] write turn, which gets an EXTRA mention section (the
    # bound write-plan submission endpoint) that an ordinary resolve/[Reject]/
    # propose-only run does not.
    write_requested_by_human: bool = False,
    allow_test_edits: bool = False,
    # Only meaningful with action_scope="resolve_conflict" -
    # whether this run is a merge-review CONVERSATION turn (a question typed at the approval
    # screen) rather than a resolver run. It gets a different prompt entirely.
    review_conversation: bool = False,
) -> Optional[str]:
    """Build the worker mention for an issued token.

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
    # #1 / Section 3 'Reference documents' should carry the two most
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

    # Recent group documents — up to 5.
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
