"""Q&A T-API endpoints — document-bound query/answer (Q/A/V revamp).

Endpoints:
  POST /api/v1/q/{doc_id}/questions             — add query ([+query] / AI registration)
  POST /api/v1/q/{doc_id}/items/{item_id}/answers — register answer (human/AI)
  GET  /api/v1/q/{doc_id}                        — document Q&A tree
  GET  /api/v1/q                                 — 'open queries' aggregate (dashboard)

Q&A is sub-data of a document, so it all follows the parent document's permissions.
Auth:
  Read (get_current_user)  : login session JWT. Read=project.document.read.
  Write (register query/answer) : login session JWT (human) **or** inbox/edit worker token (AI).
     The AI worker has no login session and holds only an edit-scoped token, so when the token's
     doc_ref matches the path {doc_id}, registration is allowed under project.document.create for issued_to.
     Without this path the worker cannot leave ambiguities as a Q and ends up guessing.
"""
from __future__ import annotations

import functools
import logging
from typing import List, Optional, Tuple, Union

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, field_validator, model_validator

from flowgate.account.identity.auth.middleware import get_current_user, verify_token
from flowgate.account.identity.rbac.permission import has_permission
from flowgate.workspace.document.repository import documents as db_documents
from flowgate.ai.invoke import text_guard as ai_text_guard
from flowgate.flow.graph.ports import graph_source_hooks
from flowgate.ai.invoke import q_answer_invoke as q_answer_invoke_service
from flowgate.workspace.question import q as q_service
from flowgate.account.identity.tokens import service as token_service
from flowgate.interaction.help.url import help_url
from flowgate.shared.id_validators import (
    validate_doc_id,
    validate_group_id,
    validate_project_id,
)

router = APIRouter(prefix="/api/v1", tags=["QTapi"])


def _fail(status: int, message: str, error: Optional[dict] = None) -> JSONResponse:
    content: dict = {
        "ok": False,
        "http_status": status,
        "error_message": message,
        "help_url": help_url(),
    }
    if isinstance(message, dict):
        content.update(message)
        content["error_message"] = message.get("code", "question_precheck")
    if error is not None:
        content["error"] = error
    return JSONResponse(status_code=status, content=content)


def _in_write_session(handler):
    """flowgate.v02.0061 #18: one register-query/answer request is one attempt-token write session, as for the
    inbox (``inbox_routes._in_write_session``). The Graph attempt fencing judged in ``_resolve_writer`` keeps the Stop
    gate's shared hold until the handler returns, so the registration commits before a Stop's ``stopping`` or is
    refused after it. Other credentials take no hold."""
    @functools.wraps(handler)
    def wrapper(*args, **kwargs):
        with graph_source_hooks.write_session():
            return handler(*args, **kwargs)
    return wrapper


def _operator_facing_api_base(request: Request) -> str:
    """Build the same browser-facing API base used by the AI-invoke routes."""
    from flowgate.account.identity.tokens import routes as token_routes

    return token_routes._build_api_base(request)


def _compose_doc_id(project_id: str, module: str, group_seq: str, doc_code: str) -> str:
    """Slash path segments → canonical doc_id."""
    group_id = f"{project_id}.{module}.{group_seq}"
    doc_id = f"{group_id}.{doc_code}"
    validate_project_id(project_id)
    validate_group_id(group_id)
    validate_doc_id(doc_id)
    return doc_id


def _doc_project_or_403(
    doc_id: str, user_id: str, perm: str, reject_disposed: bool = False
) -> Union[str, JSONResponse]:
    """Resolve the parent document's project and enforce `perm`. Returns project_id or a 403/404.

    When ``reject_disposed`` is set (write paths: register query/answer), a document whose group
    has been disposed (DC) is rejected with 409 — TR0079.0003 rework (3rd pass). Read paths
    leave it False so the disposed group's Q&A stays viewable. Shares process_service.
    is_group_disposed with the document-router / inbox / workflow guards (single signal,
    fail-open for live groups).
    """
    doc = db_documents.get_by_id(doc_id)
    if doc is None:
        return _fail(404, f"Document {doc_id} does not exist")
    if reject_disposed:
        from flowgate.workspace.project.repository import groups as db_groups
        if db_groups.is_archived(doc.get("group_id")):
            return _fail(409, "Restore the archived Flow before making changes.", {"code": "flow_archived"})
        from flowgate.workspace.document.workflow import process as _process_service
        if _process_service.is_group_disposed(doc.get("group_id")):
            return _fail(409, "Modification not allowed: the group has been disposed.")
    project_id = doc.get("project_id")
    if project_id and not has_permission(user_id, project_id, perm):
        return _fail(403, f"Insufficient permissions for this operation ({perm} required)")
    return project_id or ""


def _reject_conversation_doc(doc_id: str) -> Optional[JSONResponse]:
    """Reject query registration against a CH (conversation) document — B0001 / NR0004 (group 0261).

    Gate on the TARGET DOCUMENT, not on the credential, because a "chat token" does not exist
    on this side: the invoke path folds "chat" into the edit grant before issuing
    (ai_invoke_routes._TOKEN_SCOPE), and the manual [copy mention] path asks /token/issue for
    action_scope='edit' outright, so nothing on the token records that it was minted for a
    conversation. What both chat paths do share is the document they are bound to.

    CH has no Q surface at all — DocInfoPanel is switched off for CH (MainPanel.
    canShowDocInfoPanel, TR0044.0010 rev8), so a query registered here is stored and then
    rendered nowhere. That is true regardless of who registered it, which is why this rejects
    a human [+query] as well; that path is unreachable in the UI for exactly the same reason.

    Callers must run this BEFORE resolve_question_anchor() so the check sees the document the
    writer aimed at rather than a re-aimed anchor.
    """
    doc = db_documents.get_by_id(doc_id)
    if doc is None:
        return None  # not ours to report — _doc_project_or_403 raises the 404 downstream
    if doc.get("type_code") != "CH":
        return None
    return _fail(
        400,
        "This is a conversation (CH) document and has no Q container. You are talking to a "
        "person right now — ask your question directly in your reply turn instead of "
        "registering a query.",
    )


def _extract_bearer(request: Request) -> Optional[str]:
    auth = request.headers.get("Authorization", "")
    if auth.startswith("Bearer "):
        return auth[len("Bearer "):]
    return None


def _resolve_writer(
    request: Request, doc_id: str, operation: Optional[str] = None
) -> Union[Tuple[str, Optional[str], Optional[str]], JSONResponse]:
    """Dual auth for register-query/answer endpoints.

    An AI worker holds an inbox/edit token (issued by [Request AI answer] or the inbox flow),
    *not* a login session — so verifying only the OAuth2 session JWT returned 401 and forced
    the worker to guess instead of registering a Q (0022/TR0009 rev0 rejection). We therefore accept
    either credential:
      1) inbox/edit worker token → token_service.verify, doc_ref must bind to {doc_id};
         the writer is the token's issued_to and the kind is forced to 'ai'.
      2) login session JWT (human [+query]) → get_current_user; kind stays as requested.
    Parent-document project.document.create is enforced downstream by _doc_project_or_403 against
    the resolved writer (issued_to for tokens, user_id for sessions).

    Returns (writer_user_id, forced_kind, ai_run_id) where forced_kind='ai' for worker
    tokens and None for sessions, or a JSONResponse on auth failure (caller must return
    it immediately). 0582 T0005 §D: the token's bound ``ai_run_id`` used to be dropped
    right here — the one place that verified it — leaving every AI question/answer with
    no way to say which model raised or answered it. It rides along now so the caller can
    resolve the run's actual provider without re-verifying the token.

    flowgate.v02.0061 #18: with ``operation`` (register query/answer), a Graph attempt token is fenced like an inbox
    registration (``graph_source_hooks.require_writable``) — a stopping run or an invalidated attempt answers 409
    ``graph_attempt_inactive`` and leaves a run event, before anything is stored. An unmapped token or a session
    is not affected; the caller runs inside ``_in_write_session``.
    """
    raw = _extract_bearer(request)
    if raw is None:
        return _fail(401, "Authorization header is required")

    # 1) inbox/edit worker token (what an AI worker actually holds)
    try:
        token_rec = token_service.verify(raw)
    except HTTPException:
        token_rec = None
    if token_rec is not None:
        # Context binding: an edit token may only register against its own document.
        if token_rec.get("doc_ref") not in (None, "", doc_id):
            return _fail(403, "Context binding mismatch. Use the correct token.")
        if operation:
            try:
                graph_source_hooks.require_writable(token_rec, operation)
            except graph_source_hooks.GraphSourceError as exc:
                return _fail(409, exc.message, error={"code": exc.code, "details": exc.details})
        try:
            # The verified record, for the encoding gate below (its probe is per token).
            request.state.fg_worker_token = token_rec
        except Exception:
            pass
        return token_rec["issued_to"], "ai", token_rec.get("ai_run_id")

    # 2) login session JWT (human via [+query])
    try:
        user = get_current_user(verify_token(raw))
    except HTTPException as exc:
        return _fail(exc.status_code, exc.detail)
    return user["user_id"], None, None


def _encoding_gate(
    request: Request, fields: dict, probe_fields: tuple = (),
) -> Tuple[Optional[JSONResponse], dict]:
    """flowgate.v02test.0051: the shared worker-text encoding verdict (``ai_text_guard``) for this request.

    Returns ``(rejection, cleaned_fields)``. Only a worker token is checked — ``_resolve_writer`` left its
    verified record on the request; a login session posts UTF-8 from the browser. A rejection is a 422
    sent before anything is stored or searched, with the cause and the way to resend.
    """
    token_rec = getattr(getattr(request, "state", None), "fg_worker_token", None)
    if not token_rec:
        return None, dict(fields)
    locale = token_rec.get("continuation_locale") or request.headers.get("x-locale") or "ko"
    violation, cleaned = ai_text_guard.check(token_rec, fields, probe_fields, locale)
    if violation is None:
        return None, cleaned
    return _fail(422, violation["message"], error={k: violation[k] for k in ("code", "field", "signal")}), cleaned


def _gate_answer_body(request: Request, body: "RegisterAnswerRequest") -> Optional[JSONResponse]:
    rejected, cleaned = _encoding_gate(request, {"body": body.body}, ("body",))
    if rejected is None:
        body.body = cleaned["body"]
    return rejected


@router.get("/q/{doc_id}/search")
def search_answers(request: Request, doc_id: str, q: str = Query(min_length=1, max_length=200),
                   limit: int = Query(default=10, ge=1, le=50),
                   before_id: Optional[int] = Query(default=None, ge=1),
                   cursor: Optional[str] = Query(default=None, max_length=512)):
    # The worker is bound to this document; the searched project comes from it,
    # never from a caller-supplied project id. Read permission is checked even for workers.
    identity = _resolve_writer(request, doc_id)
    if isinstance(identity, JSONResponse):
        return identity
    project = _doc_project_or_403(doc_id, identity[0], "project.document.read")
    if isinstance(project, JSONResponse):
        return project
    # A damaged query finds nothing and reads as "no precedent": refuse it instead.
    rejected, _ = _encoding_gate(request, {"q": q})
    if rejected is not None:
        return rejected
    from flowgate.workspace.question import search as question_search
    try:
        # A board list: one short row per answer. The bodies are read one at a time below.
        page = question_search.listing(question_search.search(project, q, limit, before_id, cursor))
    except ValueError as exc:
        return _fail(422, str(exc))
    page["detail"] = {"method": "GET", "url": f"/flowgate/api/v1/q/{doc_id}/search/{{answer_id}}"}
    return page


@router.get("/q/{doc_id}/search/{answer_id}")
def search_answer_detail(request: Request, doc_id: str, answer_id: int):
    # Same binding and read permission as the list; the row must belong to the bound document's project.
    identity = _resolve_writer(request, doc_id)
    if isinstance(identity, JSONResponse):
        return identity
    project = _doc_project_or_403(doc_id, identity[0], "project.document.read")
    if isinstance(project, JSONResponse):
        return project
    from flowgate.workspace.question import search as question_search
    row = question_search.detail(project, answer_id)
    if row is None:
        return _fail(404, "answer_not_found")
    return {"ok": True, "item": row}


# ── Request schemas ──────────────────────────────────────────────────────────

class QuestionOptionIn(BaseModel):
    """flowgate.v02gui.0015 T3: an option with what it requires before the asking card goes on when an answer selects
    it (``q_service.OPTION_REQUIREMENTS``: ``new_attempt``). Never an id: ids stay server-assigned."""
    model_config = {"extra": "forbid"}

    label: str
    requires: Optional[str] = None


class QuestionItemIn(BaseModel):
    reuse_rejection_reason: Optional[str] = None
    rejected_answer_id: Optional[int] = None
    title: Optional[str] = None
    body: str
    # Plain label strings — ids are always server-assigned, so the
    # request surface never takes one. q_service re-validates: it is the final gate for
    # callers that reach the service without passing through this route.
    # or ``{"label", "requires"}`` (``QuestionOptionIn``).
    options: List[Union[str, QuestionOptionIn]] = []

    @field_validator("body")
    @classmethod
    def body_not_empty(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("body must not be empty")
        return v

    @field_validator("options")
    @classmethod
    def options_within_limits(cls, v: list) -> list:
        if len(v) > q_service.MAX_OPTIONS:
            raise ValueError(f"options must contain at most {q_service.MAX_OPTIONS} items")
        return v


class AddQuestionsRequest(BaseModel):
    questions: List[QuestionItemIn]
    asker_kind: str = "human"

    @field_validator("questions")
    @classmethod
    def questions_not_empty(cls, v: list) -> list:
        if not v:
            raise ValueError("questions must contain at least one item")
        return v

    @field_validator("asker_kind")
    @classmethod
    def valid_asker_kind(cls, v: str) -> str:
        if v not in ("human", "ai"):
            raise ValueError("asker_kind must be 'human' or 'ai'")
        return v


class AiAnswerRequest(BaseModel):
    """[Request AI answer] body — optional. Omitted/empty ⇒ the project's provider chain."""
    provider_id: Optional[str] = None


class EscalateRequest(BaseModel):
    """[사용자 판단 이관] body (0661 T0004 F5) — the responder's reason a human must decide. F57 ⓪ rule 3: the
    question policy's item that makes it a person's (``policy_item``, kept on the item's hand-off message) is required:
    the route refuses a hand-off without it (422 ``policy_item_required``) and the item stays the AI's. Optional here only
    so that refusal is the route's own, after the encoding check."""
    reason: str
    policy_item: Optional[str] = None

    @field_validator("reason")
    @classmethod
    def reason_not_empty(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("reason must not be empty")
        return v


class RegisterAnswerRequest(BaseModel):
    body: str = ""
    author_kind: str = "human"
    selected_option_ids: List[str] = []

    @model_validator(mode="after")
    def body_or_selection_present(self) -> "RegisterAnswerRequest":
        """A blank body is only allowed when an option was picked (L0008 §2.1).

        The field-level non-blank rule this replaces predates options. Picking an option
        without typing anything is now a valid answer — q_service fills body with the
        chosen label before storing, so answers.body is still never blank.
        """
        if (not self.body or not self.body.strip()) and not self.selected_option_ids:
            raise ValueError("body must not be empty")
        return self

    @field_validator("author_kind")
    @classmethod
    def valid_author_kind(cls, v: str) -> str:
        if v not in ("human", "ai"):
            raise ValueError("author_kind must be 'human' or 'ai'")
        return v


# ── shared handlers ───────────────────────────────────────────────────────────

def _resolve_ai_provenance(ai_run_id: Optional[str]) -> dict:
    """The token's run/provider snapshot, unrestricted by action_scope (0582 T0005 §D).

    An AI worker registers a question or answer incidentally while doing whatever its
    token was actually admitted for (new/edit/review/... — there is no dedicated
    "question" action_scope), so this does not filter by scope the way the review path
    does. {} (every field null) when the token carries no run — a legacy token or the
    [Copy Mention] hand-off, which starts no run by design.

    flowgate.v02.0064 T-B5 (L0005 2.18, P0006 §5.3): the in-memory run record is looked up
    first and, when it yields nothing, the finished run's persisted ``ai_invoke_runs`` row —
    the same memory-then-DB order as ``inbox_routes._resolve_origin_provider_name``. The
    persisted row carries no requested provider, so requested_provider_id / fallback_used
    stay null there.
    """
    from flowgate.ai.invoke.engine.provenance import (
        resolve_persisted_run_provenance,
        resolve_run_provenance,
    )
    snapshot = resolve_run_provenance(ai_run_id, doc_id=None, allowed_action_scopes=None)
    if ai_run_id and not snapshot:
        snapshot = resolve_persisted_run_provenance(ai_run_id)
    if ai_run_id and not snapshot:
        # the run id came from the VERIFIED token, not from the body, so it
        # is evidence in its own right even when the provider half cannot be read (the
        # run finalized already, or this process never saw it). Keeping it lets the
        # asker/answer row be matched to its run — the self-answer guard and the
        # responder settle both key on exactly that id. The provider stays NULL
        # ("unconfirmed"), never guessed.
        return {"ai_run_id": ai_run_id}
    return snapshot


def _in_document_write(handler):
    """Order the Designer's Q&A writes with archive/restore, including human sessions."""
    @functools.wraps(handler)
    def wrapped(doc_id, *args, **kwargs):
        from flowgate.flow.graph.canvas.flow_guard import run_in_document_guard
        from flowgate.flow.graph.engine.graph_service import require_writable
        from flowgate.flow.graph.engine.errors import GraphApiError

        def write():
            doc = db_documents.get_by_id(doc_id)
            if doc and doc.get("group_id"):
                require_writable(doc["group_id"])
            return handler(doc_id, *args, **kwargs)
        try:
            return run_in_document_guard(doc_id, write)
        except GraphApiError as exc:
            return _fail(exc.status, exc.message or exc.code, {"code": exc.code})
    return wrapped


@_in_document_write
def _add_questions_response(
    doc_id: str, body: AddQuestionsRequest, user_id: str, ai_run_id: Optional[str] = None,
    policy_answers: Optional[dict] = None,
) -> JSONResponse:
    project_id = _doc_project_or_403(doc_id, user_id, "project.document.create", reject_disposed=True)
    if isinstance(project_id, JSONResponse):
        return project_id
    try:
        result = q_service.add_questions(
            doc_id=doc_id,
            questions=[q.model_dump() for q in body.questions],
            asker_kind=body.asker_kind,
            # For human queries the user is the container owner; for AI queries the service uses 'u-system'
            created_by=user_id if body.asker_kind == "human" else None,
            project_id=project_id or None,
            notify_audience=user_id if body.asker_kind == "ai" else None,
            asker_provenance=_resolve_ai_provenance(ai_run_id) if body.asker_kind == "ai" else None,
            policy_answers=policy_answers if body.asker_kind == "ai" else None,
        )
    except HTTPException as exc:
        return _fail(exc.status_code, exc.detail)
    return JSONResponse(content={"ok": True, **result})


def _policy_precheck(request: Request, doc_id: str, body: AddQuestionsRequest) -> dict:
    """F57 (requirement 4.2 item 2): {question index: AI-decided answer} for an AI worker's questions its user's QA
    policy leaves to the AI (``policy_precheck.decide``); {} for a person's questions and on any doubt.

    It runs before the write session and the document guard, so its AI call never holds the Stop gate, the Flow's
    guard or a transaction. Only read-only judgements are made here; the registration below judges everything again
    (authentication, fencing, encoding, permission) and applies an answer only to a question it would register.
    """
    try:
        raw = _extract_bearer(request)
        if raw is None:
            return {}
        try:
            token_rec = token_service.verify(raw)
        except HTTPException:
            return {}
        if not token_rec or token_rec.get("doc_ref") not in (None, "", doc_id):
            return {}
        ai_run_id = token_rec.get("ai_run_id")
        if q_service.is_question_responder_run(ai_run_id) or _reject_conversation_doc(doc_id) is not None:
            return {}
        if any(ai_text_guard.corruption_signal(q.title) or ai_text_guard.corruption_signal(q.body)
               for q in body.questions):
            return {}                   # the encoding gate refuses it below; no call is spent on it
        anchor = q_service.resolve_question_anchor(doc_id)
        if isinstance(_doc_project_or_403(anchor, token_rec["issued_to"], "project.document.create",
                                          reject_disposed=True), JSONResponse):
            return {}
        from flowgate.workspace.question import policy_precheck
        return policy_precheck.decide(anchor, [q.model_dump() for q in body.questions],
                                      issued_to=token_rec["issued_to"], ai_run_id=ai_run_id,
                                      provenance=_resolve_ai_provenance(ai_run_id))
    except Exception:  # noqa: BLE001 -- the check never blocks a registration
        logging.getLogger(__name__).warning("question policy precheck failed doc=%s", doc_id, exc_info=True)
        return {}


@_in_document_write
def _register_answer_response(
    doc_id: str, item_id: int, body: RegisterAnswerRequest, user_id: str,
    request: Request,
    ai_run_id: Optional[str] = None,
) -> JSONResponse:
    project_id = _doc_project_or_403(doc_id, user_id, "project.document.create", reject_disposed=True)
    if isinstance(project_id, JSONResponse):
        return project_id
    try:
        result = q_service.register_answer(
            doc_id=doc_id,
            item_id=item_id,
            body=body.body,
            author_kind=body.author_kind,
            author_id=user_id if body.author_kind == "human" else None,
            selected_option_ids=body.selected_option_ids,
            notify_audience=user_id,
            author_provenance=_resolve_ai_provenance(ai_run_id) if body.author_kind == "ai" else None,
            auto_resume_api_base_url=_operator_facing_api_base(request),
            auto_resume_locale=request.headers.get("x-locale") or "ko",
            # the token's verified run — the asker run may not close its
            # own question (q_service.register_answer raises 403).
            writer_ai_run_id=ai_run_id if body.author_kind == "ai" else None,
        )
    except HTTPException as exc:
        return _fail(exc.status_code, exc.detail)
    return JSONResponse(content={"ok": True, **result})


def _force_session_author_human(body: RegisterAnswerRequest, forced_kind: Optional[str]) -> None:
    """A worker token forces 'ai'; a login session can only ever be 'human' (0661 T0004 F6).

    Before this a session could send author_kind='ai' and have it stored verbatim with
    NULL provenance — an answer that LOOKED like an AI's with no run behind it. The
    session is the person; the value is corrected rather than rejected so no existing
    client that happened to send the field breaks.
    """
    if forced_kind is not None:
        body.author_kind = forced_kind
    elif body.author_kind != "human":
        body.author_kind = "human"


def _detail_response(doc_id: str, user_id: str) -> JSONResponse:
    project_id = _doc_project_or_403(doc_id, user_id, "project.document.read")
    if isinstance(project_id, JSONResponse):
        return project_id
    return JSONResponse(content={"ok": True, "qa": q_service.get_qa_detail(doc_id)})


# ── POST /q/{doc_id}/questions — add query ──────────────────────────────────────

@router.post("/q/{doc_id}/questions")
def post_add_questions(
    doc_id: str,
    body: AddQuestionsRequest,
    request: Request,
):
    """Add N queries to a document; an AI worker's questions pass the QA policy check first (``_policy_precheck``,
    before the write session) and the registration itself runs in ``_post_add_questions``."""
    policy_answers = _policy_precheck(request, doc_id, body)
    return _post_add_questions(doc_id, body, request, policy_answers)


@_in_write_session
def _post_add_questions(
    doc_id: str,
    body: AddQuestionsRequest,
    request: Request,
    policy_answers: Optional[dict] = None,
):
    """Add N queries to a document (lazily creates the container if missing).

    asker_kind='human' ([+query], login session) or 'ai' (AI worker registers ambiguities
    as document queries, §4). The AI worker has no login session, so it calls with an
    inbox/edit token, in which case asker_kind is forced to 'ai'.

    A CH (conversation) document takes no queries at all (B0001 / NR0004) — see
    _reject_conversation_doc.
    """
    auth = _resolve_writer(request, doc_id, "q_question")
    if isinstance(auth, JSONResponse):
        return auth
    user_id, forced_kind, ai_run_id = auth
    ch_rejected = _reject_conversation_doc(doc_id)
    if ch_rejected is not None:
        return ch_rejected
    if forced_kind is not None and q_service.is_question_responder_run(ai_run_id):
        # safety boundary 5: an answer-only responder registering a question
        # of its own would park nothing (it is a single run) yet leave a fresh open Q that
        # keeps the original chain parked and could draw another responder — a Q→Q loop.
        # The responder has exactly two outputs: an answer, or the escalate signal.
        return _fail(
            403,
            "A question-responder run may not register new questions. Answer the question "
            "it was dispatched for, or hand it to a user through .../escalate when a human "
            "decision is genuinely required.",
        )
    if forced_kind is not None:
        fields: dict = {}
        for index, question in enumerate(body.questions):
            prefix = f"questions[{index}]."
            fields[prefix + "title"] = question.title
            fields[prefix + "body"] = question.body
            fields[prefix + "reuse_rejection_reason"] = question.reuse_rejection_reason
            for at, option in enumerate(question.options):
                fields[f"{prefix}options[{at}]"] = option if isinstance(option, str) else option.label
        rejected, cleaned = _encoding_gate(
            request, fields, tuple(f"questions[{index}].body" for index in range(len(body.questions))))
        if rejected is not None:
            return rejected
        for index, question in enumerate(body.questions):
            question.body = cleaned[f"questions[{index}].body"]
            if not question.body.strip():
                return _fail(422, "body must not be empty")
        body.asker_kind = forced_kind
        # (the earlier change): the worker token is bound to the workflow spine
        # (the sequence-owning R/B), so a clarifying question would otherwise land on
        # that far-upstream anchor where the console user never looks. Re-aim it at the
        # current work-context document (in-progress report doc, else its predecessor
        # instruction doc). Human [+query] (forced_kind is None) registers where it clicks.
        doc_id = q_service.resolve_question_anchor(doc_id)
    return _add_questions_response(doc_id, body, user_id, ai_run_id=ai_run_id,
                                   policy_answers=policy_answers if forced_kind is not None else None)


# ── POST /q/{doc_id}/items/{item_id}/answers — register answer ────────────────────────

@router.post("/q/{project_id}/{module}/{group_seq}/{doc_code}/items/{item_id}/answers")
@_in_write_session
def post_register_answer_by_path(
    project_id: str,
    module: str,
    group_seq: str,
    doc_code: str,
    item_id: int,
    body: RegisterAnswerRequest,
    request: Request,
):
    """Register answer via slash-path doc ID."""
    try:
        doc_id = _compose_doc_id(project_id, module, group_seq, doc_code)
    except ValueError as exc:
        return _fail(422, str(exc))
    auth = _resolve_writer(request, doc_id, "q_answer")
    if isinstance(auth, JSONResponse):
        return auth
    user_id, forced_kind, ai_run_id = auth
    _force_session_author_human(body, forced_kind)
    rejected = _gate_answer_body(request, body)
    if rejected is not None:
        return rejected
    return _register_answer_response(doc_id, item_id, body, user_id, request, ai_run_id=ai_run_id)


@router.post("/q/{doc_id}/items/{item_id}/answers")
@_in_write_session
def post_register_answer(
    doc_id: str,
    item_id: int,
    body: RegisterAnswerRequest,
    request: Request,
):
    """Register an answer to a query item (human=author_kind 'human', AI='ai').

    AI answers are called with the edit token issued by [Request AI answer], and author_kind is forced to 'ai'.
    """
    auth = _resolve_writer(request, doc_id, "q_answer")
    if isinstance(auth, JSONResponse):
        return auth
    user_id, forced_kind, ai_run_id = auth
    _force_session_author_human(body, forced_kind)
    rejected = _gate_answer_body(request, body)
    if rejected is not None:
        return rejected
    return _register_answer_response(doc_id, item_id, body, user_id, request, ai_run_id=ai_run_id)


# ── POST /q/{doc_id}/items/{item_id}/escalate — responder hands the question to a user ──

@router.post("/q/{doc_id}/items/{item_id}/escalate")
def post_escalate_to_user(
    doc_id: str,
    item_id: int,
    body: EscalateRequest,
    request: Request,
):
    """The dispatched AI responder reports that a HUMAN must decide this question
    (flowgate.default.0661 T0004 F5).

    Deliberately NOT an answer: no answer row is written, the item stays open, the
    container stays pending and the parked chain stays parked until a person answers.
    Only the responder run that was dispatched for this item may call it (its token
    carries the run id; q_service checks it against `question_items.responder_run_id`),
    so neither a session, a copied mention nor the work AI's own token can push a
    question onto the user this way.
    """
    auth = _resolve_writer(request, doc_id)
    if isinstance(auth, JSONResponse):
        return auth
    user_id, forced_kind, ai_run_id = auth
    if forced_kind is None or not ai_run_id:
        return _fail(
            403, "Only the AI responder run dispatched for this question may hand it to a user.",
        )
    project_id = _doc_project_or_403(doc_id, user_id, "project.document.create", reject_disposed=True)
    if isinstance(project_id, JSONResponse):
        return project_id
    texts = {"reason": body.reason, **({"policy_item": body.policy_item} if body.policy_item else {})}
    rejected, cleaned = _encoding_gate(request, texts, ("reason",))
    if rejected is not None:
        return rejected
    if not cleaned["reason"].strip():
        return _fail(422, "reason must not be empty")
    policy_item = " ".join((cleaned.get("policy_item") or "").split())
    if not policy_item:
        # F57 ⓪ rule 3 (0057 0001-R 4.3.1, Q-3): a person's turn only under the question policy, and the Q keeps
        # which item — a hand-off naming none is refused before the item is touched (it stays the AI's turn)
        return _fail(422, "policy_item must name the question policy item that makes this a person's decision",
                     {"code": "policy_item_required", "field": "policy_item"})
    try:
        result = q_service.escalate_to_user(
            doc_id, item_id, cleaned["reason"],
            writer_ai_run_id=ai_run_id, actor_user_id=user_id, notify_audience=user_id,
            policy_item=policy_item,
        )
    except HTTPException as exc:
        return _fail(exc.status_code, exc.detail)
    return JSONResponse(content={"ok": True, **result})


# ── Answer hand-off — give one query item to an AI worker ────────────────────────────
# hand the query to an AI worker and let the answer land back on
# the same item as author_kind='ai' via POST /answers; no separate A document.
#
# Two routes, the same pair the legacy Q-document flow offers via qa_routes `dispatch_mode`:
#   /answers/ai-mention → mint the token, return the mention for the user's own worker.
#   /answers/ai-request → run it in-app through the shared ai_invoke engine.
#
# ai-request used to stop at token_service.issue and return the raw token to a
# browser that had nowhere to show it — no worker was launched and no UI surfaced the token,
# so the click returned 200 and did nothing. Its response now carries the run handle
# only; the token is injected into the run server-side. ai-mention is the copy path that was
# missing altogether, which left a user with no provider configured no way to get an answer
# except to write it themselves.

def _resolve_dispatch_target(doc_id: str, item_id: int, user_id: str):
    """Shared guard for both hand-off routes: the document exists, its group is live, the
    caller may dispatch, and the item really belongs to this document.

    Returns (doc, item, None) to proceed, else (None, None, error_response). Both routes
    mint a worker token bound to the document, so neither may skip any of these.
    """
    doc = db_documents.get_by_id(doc_id)
    if doc is None:
        return None, None, _fail(404, f"Document {doc_id} does not exist")
    from flowgate.workspace.project.repository import groups as db_groups
    if db_groups.is_archived(doc.get("group_id")):
        return None, None, _fail(409, "Restore the archived Flow before making changes.", {"code": "flow_archived"})
    # (3rd pass): do not hand out a token for a disposed group — that
    # would let an AI worker answer into the discarded group's Q&A.
    from flowgate.workspace.document.workflow import process as _process_service
    if _process_service.is_group_disposed(doc.get("group_id")):
        return None, None, _fail(409, "Modification not allowed: the group has been disposed.")
    project_id = doc.get("project_id")
    if project_id and not has_permission(user_id, project_id, "project.document.create"):
        return None, None, _fail(
            403, "Insufficient permissions for this operation (project.document.create required)")
    try:
        item = q_answer_invoke_service.resolve_item(doc_id, item_id)
    except HTTPException as exc:
        return None, None, _fail(exc.status_code, exc.detail)
    return {**doc, "doc_id": doc_id}, item, None


@router.post("/q/{doc_id}/items/{item_id}/answers/ai-mention")
def post_answer_ai_mention(
    doc_id: str,
    item_id: int,
    request: Request,
    current_user: dict = Depends(get_current_user),
):
    """[copy mention] — mint the item-bound token and return the worker mention verbatim.

    The raw token is the point of this response: the user pastes it into their own AI
    session, exactly as /token/issue serves every other copy-mention site. This is the only
    answer path that works when the project has no AI provider configured.
    """
    user_id: str = current_user["user_id"]
    doc, item, denied = _resolve_dispatch_target(doc_id, item_id, user_id)
    if denied is not None:
        return denied

    # Local import mirrors ai_invoke_routes: token_routes pulls in the whole workflow
    # stack, so it is imported at call time rather than at module import.
    from flowgate.account.identity.tokens import routes as _token_routes

    try:
        issued = q_answer_invoke_service.issue_answer_token(
            doc=doc,
            item=item,
            issued_to=user_id,
            api_base_url=_token_routes._build_api_base(request),
        )
    except Exception as exc:  # noqa: BLE001
        return _fail(500, f"Failed to issue the answer mention token: {exc}")
    return JSONResponse(content={
        "ok": True,
        "doc_id": doc_id,
        "item_id": item_id,
        "raw_token": issued.get("raw_token"),
        "token_id": issued.get("token_id"),
        "expires_at": issued.get("expires_at"),
        "scratch_dir": issued.get("scratch_dir"),
        "mention": issued.get("mention"),
    })


@router.post("/q/{doc_id}/items/{item_id}/answers/ai-request")
def post_request_ai_answer(
    doc_id: str,
    item_id: int,
    request: Request,
    body: Optional[AiAnswerRequest] = None,
    current_user: dict = Depends(get_current_user),
):
    user_id: str = current_user["user_id"]
    doc, item, denied = _resolve_dispatch_target(doc_id, item_id, user_id)
    if denied is not None:
        return denied

    # Local import mirrors ai_invoke_routes: token_routes pulls in the whole workflow
    # stack, so it is imported at call time rather than at module import.
    from flowgate.account.identity.tokens import routes as _token_routes

    try:
        run = q_answer_invoke_service.dispatch_answer_run(
            doc=doc,
            item=item,
            issued_to=user_id,
            api_base_url=_token_routes._build_api_base(request),
            provider_id=(body.provider_id if body else None),
        )
    except HTTPException as exc:
        # Admission failures (no_enabled_provider / run_in_progress / provider_unavailable)
        # arrive as the ai-invoke error envelope — pass it through unflattened so the UI
        # can branch on `code`, exactly as it does for /ai-invoke/start.
        detail = exc.detail if isinstance(exc.detail, dict) else {
            "code": "ai_dispatch_failed", "message": str(exc.detail)}
        return JSONResponse(status_code=exc.status_code, content={
            "ok": False,
            "http_status": exc.status_code,
            "error_message": detail.get("message") or "Failed to start the AI answer run.",
            "help_url": help_url(),
            "doc_id": doc_id,
            "item_id": item_id,
            **detail,
        })
    return JSONResponse(content={
        "ok": True,
        "doc_id": doc_id,
        "item_id": item_id,
        "run_id": run.get("run_id"),
        "status": run.get("status"),
        "provider": run.get("provider"),
    })


# ── GET /q — 'open queries' aggregate (dashboard, the design) ────────────────────────────

@router.get("/q")
def get_open_queries(
    project_id: Optional[str] = Query(None, description="Project ID (omit = all projects)"),
    current_user: dict = Depends(get_current_user),
):
    """List of queries awaiting an answer (parent document ID + Q number + title)."""
    user_id: str = current_user["user_id"]
    if project_id and not has_permission(user_id, project_id, "project.document.read"):
        return _fail(403, "Insufficient permissions for this operation (project.document.read required)")
    items = q_service.list_open_items(project_id=project_id)
    return JSONResponse(content={"ok": True, "items": items})


# ── GET /q/{doc_id} — document Q&A tree ────────────────────────────────────────

@router.get("/q/{project_id}/{module}/{group_seq}/{doc_code}")
def get_qa_detail_by_path(
    project_id: str,
    module: str,
    group_seq: str,
    doc_code: str,
    current_user: dict = Depends(get_current_user),
):
    """Fetch QA detail via slash-path doc ID."""
    try:
        doc_id = _compose_doc_id(project_id, module, group_seq, doc_code)
    except ValueError as exc:
        return _fail(422, str(exc))
    return _detail_response(doc_id, current_user["user_id"])


@router.get("/q/{doc_id}")
def get_qa_detail(
    doc_id: str,
    current_user: dict = Depends(get_current_user),
):
    """Document's Q&A tree (empty items if no container exists)."""
    return _detail_response(doc_id, current_user["user_id"])
