"""Token-authenticated worker adapter for appending one conversation turn."""
from __future__ import annotations

from typing import Optional

import anyio.to_thread
import sqlalchemy as sa
from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ValidationError

from flowgate.infra.db import tables
from flowgate.workspace.document.repository import documents as db_documents
from flowgate.workspace.conversation.turns import query as conversation_query_service
from flowgate.workspace.conversation.turns import turn as conversation_turn_service
from flowgate.account.identity.tokens import service as token_service
from flowgate.interaction.help.url import help_url
from flowgate.shared import commit_style

_i = tables.message_images.c
_l = tables.message_image_links.c

router = APIRouter(prefix="/api/v1/conversation", tags=["Conversation"])


class WorkerConversationTurnAppend(BaseModel):
    body: str
    idempotency_key: str
    based_on_seq: Optional[int] = None
    display_name: Optional[str] = None
    dry_run: bool = False
    # optional body fingerprint (proposal 4) + bypass door (proposal 3),
    # same field names as the inbox submit paths.
    body_sha256: Optional[str] = None
    body_chars: Optional[int] = None
    force_encoding_reason: Optional[str] = None
    # the commit message of an edit-mode chat that changed source.
    # FlowGate commits the flow's worktree with it when the chat run ends.
    # required (422 commit_message_required) when the token is an
    # edit-mode chat token and the worktree holds changes that run end would commit.
    commit_message: Optional[str] = None
    # Optional names (graph flows): ``title`` names this chat, ``flow_title`` the whole flow.
    title: Optional[str] = None
    flow_title: Optional[str] = None


def _fail(status: int, message: str, *, code=None, unknown_keys=None) -> JSONResponse:
    return JSONResponse(
        status_code=status,
        content={
            "ok": False,
            "http_status": status,
            "error_message": message,
            "help_url": help_url(),
            **({"code": code, "unknown_keys": unknown_keys or []} if code else {}),
        },
    )


_REQUIRED_PATHS_SHOWN = 20


def _commit_message_refusal(token: dict, received) -> Optional[JSONResponse]:
    """An edit-mode chat reply without a commit message (``received``: ``receive_message``) is refused
    while the worktree holds changes the run end would commit, one with a control character in it always.
    Nothing is registered and the token is not consumed, so the AI resends the same turn with commit_message."""
    from flowgate.interaction.chat.runtime import commit as chat_commit_service
    if chat_commit_service.message_problem(token, received):
        return JSONResponse(
            status_code=422,
            content={
                "ok": False,
                "http_status": 422,
                "error_code": chat_commit_service.MESSAGE_INVALID_CODE,
                "error_message": (
                    "commit_message contains a control character. Resend this turn with commit_message, "
                    "written in the style below. Nothing was registered.\n\n"
                    + commit_style.section(received.style, token.get("continuation_locale") or "ko")
                ),
                "help_url": help_url(),
            },
        )
    paths = chat_commit_service.message_required_paths(token, received)
    if not paths:
        return None
    style = received.style
    return JSONResponse(
        status_code=422,
        content={
            "ok": False,
            "http_status": 422,
            "error_code": chat_commit_service.MESSAGE_REQUIRED_CODE,
            "error_message": (
                f"commit_message is required: the flow worktree holds {len(paths)} uncommitted "
                "change(s) that FlowGate commits when this chat ends. Resend this turn with "
                + ("commit_message (English, one line, type(scope): summary). Nothing was registered."
                   if not style else
                   "commit_message, written in the style below. Nothing was registered.\n\n"
                   + commit_style.section(style, token.get("continuation_locale") or "ko"))
            ),
            "pending_count": len(paths),
            "pending_paths": paths[:_REQUIRED_PATHS_SHOWN],
            "help_url": help_url(),
        },
    )


def _bearer(request: Request) -> Optional[str]:
    value = request.headers.get("Authorization", "")
    return value[7:] if value.startswith("Bearer ") and len(value) > 7 else None


def _token_refusal(exc: Exception) -> JSONResponse:
    status = exc.status_code if hasattr(exc, "status_code") else 401
    return _fail(status, str(exc.detail if hasattr(exc, "detail") else exc))


def _authenticate(doc_id: str, raw_token: str) -> tuple[Optional[dict], Optional[JSONResponse]]:
    """Resolve a chat-scoped worker token bound to this exact conversation.

    ``inspect_for_replay`` intentionally does NOT reject an already-consumed token:
    reads never consume one at all, and on the append path the
    idempotency lookup has to run before the single-use rule so a legitimate retry
    replays instead of 401ing.
    """
    try:
        token = token_service.inspect_for_replay(raw_token)
    except Exception as exc:
        return None, _token_refusal(exc)

    if token.get("action_scope") != "chat" or token.get("doc_ref") != doc_id:
        return None, _fail(403, "Context binding mismatch. Use the correct token.")
    doc = db_documents.get_by_id(doc_id)
    if doc is None:
        return None, _fail(404, f"Document not found: {doc_id}")
    if token.get("project") != doc.get("project_id") or token.get("group_id") != doc.get("group_id"):
        return None, _fail(403, "Context binding mismatch. Use the correct token.")
    return token, None


def _may_read_project(token: dict, project_id: Optional[str]) -> bool:
    """Whether the user who called the chat may read the project now."""
    from flowgate.ai.source.auth_outbound import can_read_project
    return can_read_project(token, project_id)


def _authenticate_read(doc_id: str, raw_token: str) -> tuple[Optional[dict], Optional[dict], Optional[JSONResponse]]:
    """Reads: a chat token reads its own conversation, or any other conversation whose
    project the user who called the chat may read. Returns the token and the document.

    Every read, the token's own conversation included, is judged on the current
    permission of the user who called the chat (``issued_to``): an inactive user or a
    user who lost read permission on the project reads nothing.
    """
    try:
        token = token_service.inspect_for_replay(raw_token)
    except Exception as exc:
        return None, None, _token_refusal(exc)

    if token.get("action_scope") != "chat":
        return None, None, _fail(403, "Context binding mismatch. Use the correct token.")
    if token.get("doc_ref") == doc_id:
        token, failure = _authenticate(doc_id, raw_token)
        if failure is not None:
            return None, None, failure
    doc = db_documents.get_by_id(doc_id)
    if doc is None:
        return None, None, _fail(404, f"Document not found: {doc_id}")
    if not _may_read_project(token, doc.get("project_id")):
        return None, None, _fail(403, "You do not have permission to read this project")
    return token, doc, None


def _list_authenticated(
    doc_id: str, raw_token: str, after_seq: Optional[int], before_seq: Optional[int],
    limit: Optional[int], include_head: bool, through_seq: Optional[int] = None,
) -> JSONResponse:
    token, _doc, failure = _authenticate_read(doc_id, raw_token)
    if failure is not None:
        return failure
    try:
        result = conversation_query_service.list_turns(
            doc_id=doc_id,
            actor={"kind": "worker", "token": token},
            after_seq=after_seq,
            before_seq=before_seq,
            limit=limit,
            include_head=include_head,
            **({"through_seq": through_seq} if through_seq is not None else {}),
        )
    except conversation_turn_service.ConversationTurnError as exc:
        return _fail(exc.status_code, exc.message, code=exc.code, unknown_keys=exc.unknown_keys)
    # Reading does not consume the token — a worker must be able to page through a
    # long conversation before it has anything to say.
    return JSONResponse(status_code=200, content=result)


def _append_authenticated(
    doc_id: str, body: WorkerConversationTurnAppend, raw_token: str
) -> JSONResponse:
    token, failure = _authenticate(doc_id, raw_token)
    if failure is not None:
        return failure
    if body.idempotency_key.strip() != token.get("token_id"):
        return _fail(422, "idempotency_key must equal the token id.")

    actor = {"kind": "worker", "token": token}
    # task 4: the encoding/fingerprint violation messages route through the
    # worker's own continuation_locale (same field mention_service already reads),
    # unchanged default "ko" when absent — mirrors the pattern remote_tool_service uses.
    from flowgate.interaction.chat.runtime import commit as chat_commit_service
    from flowgate.workspace.project.templates import provision as template_provision
    locale = template_provision.normalize_locale(token.get("continuation_locale"))
    if body.dry_run:
        # validate-only path, checked before the single-use/replay branch so a
        # dry-run never depends on (or inspects) whether the token was already consumed.
        # a dry run gives the same commit_message verdict.
        refusal = _commit_message_refusal(token, chat_commit_service.receive_message(token, body.commit_message))
        if refusal is not None:
            return refusal
        try:
            result = conversation_turn_service.dry_run_append(
                doc_id=doc_id,
                actor=actor,
                body_raw=body.body,
                idempotency_key=body.idempotency_key,
                token_rec=token,
                body_sha256=body.body_sha256,
                body_chars=body.body_chars,
                force_encoding_reason=body.force_encoding_reason,
                locale=locale,
            )
        except conversation_turn_service.ConversationTurnError as exc:
            return _fail(exc.status_code, exc.message, code=exc.code, unknown_keys=exc.unknown_keys)
        return JSONResponse(status_code=200, content=result)

    try:
        if token.get("consumed_at"):
            replay = conversation_turn_service.replay_turn(
                doc_id=doc_id,
                actor=actor,
                body_raw=body.body,
                idempotency_key=body.idempotency_key,
                display_name_hint=body.display_name,
            )
            if replay is None:
                return _fail(401, "Token has already been used")
            replay["message"] = f"Turn {replay['turn']['seq']} already recorded. You may end the session."
            return JSONResponse(status_code=200, content=replay)

        # Read once: the setting may change while the turn is stored.
        received = chat_commit_service.receive_message(token, body.commit_message)
        refusal = _commit_message_refusal(token, received)
        if refusal is not None:
            return refusal
        result = conversation_turn_service.append_turn(
            doc_id=doc_id,
            actor=actor,
            body_raw=body.body,
            idempotency_key=body.idempotency_key,
            based_on_seq=body.based_on_seq,
            naming_title=body.title,
            naming_flow_title=body.flow_title,
            display_name_hint=body.display_name,
            body_sha256=body.body_sha256,
            body_chars=body.body_chars,
            force_encoding_reason=body.force_encoding_reason,
            locale=locale,
        )
        chat_commit_service.record_message(token, received)
        result["message"] = (
            f"Turn {result['turn']['seq']} already recorded. You may end the session."
            if result["replayed"]
            else f"Turn {result['turn']['seq']} appended. You may end the session."
        )
        return JSONResponse(status_code=200 if result["replayed"] else 201, content=result)
    except conversation_turn_service.ConversationTurnError as exc:
        return _fail(exc.status_code, exc.message, code=exc.code, unknown_keys=exc.unknown_keys)


@router.get("/{doc_id}/images/{image_id}/content")
def worker_conversation_image(doc_id: str, image_id: str, request: Request):
    """Read linked images using this conversation's worker token, without consuming it."""
    from fastapi.responses import FileResponse
    from flowgate.workspace.conversation.media import image as images
    raw_token = _bearer(request)
    if raw_token is None:
        return _fail(401, "Authorization header is required")
    token, doc, failure = _authenticate_read(doc_id, raw_token)
    if failure is not None:
        return failure
    # Do not expose temporary uploads, images from another conversation or Flow,
    # or images belonging to another project even if an id is guessed.
    row = images.get_store()._fetch_one(
        sa.select(tables.message_images).join(tables.message_image_links, _l.image_id == _i.image_id)
        .where(_l.conversation_id == doc_id, _i.image_id == image_id, _i.flow_id == doc.get("group_id"),
               _i.project_id == doc.get("project_id"), _i.state == 'linked'))
    if not row:
        return _fail(404, "Message image not found")
    try:
        path = images.file_path(row)
        if not path.is_file():
            return _fail(404, "Message image not found")
        return FileResponse(path, media_type=row["media_type"], headers={
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, no-store",
        })
    except images.MessageImageError as exc:
        return JSONResponse(status_code=exc.status, content=exc.body())


def _text_authenticated(doc_id: str, text_id: str, raw_token: str, read) -> JSONResponse:
    """What ``read`` answers for a text file of a message of this conversation; the token is not consumed.

    Only the conversation's own token opens it: unlike turns and images, a file of another
    conversation is refused even when the caller may read that project. The CLI addresses
    below and the API tools both come through here.
    """
    from flowgate.workspace.conversation.media import text as texts
    token, failure = _authenticate(doc_id, raw_token)
    if failure is not None:
        return failure
    doc = db_documents.get_by_id(doc_id)
    if not _may_read_project(token, doc.get("project_id")):
        return _fail(403, "You do not have permission to read this project")
    try:
        return JSONResponse(status_code=200, content=read(texts.linked_row(doc, text_id)))
    except texts.MessageTextError as exc:
        return JSONResponse(status_code=exc.status, content=exc.body())


def _text_read_authenticated(doc_id: str, text_id: str, raw_token: str, **asked) -> JSONResponse:
    from flowgate.workspace.conversation.media import text_read
    return _text_authenticated(doc_id, text_id, raw_token, lambda row: text_read.read(row, **asked))


def _text_search_authenticated(
    doc_id: str, text_id: str, raw_token: str, query: str, cursor: Optional[int] = None
) -> JSONResponse:
    from flowgate.workspace.conversation.media import text_read
    return _text_authenticated(doc_id, text_id, raw_token, lambda row: text_read.search(row, query, cursor))


@router.get("/{doc_id}/texts/{text_id}/content")
def worker_conversation_text(
    doc_id: str, text_id: str, request: Request,
    start_line: Optional[int] = Query(default=None),
    end_line: Optional[int] = Query(default=None),
    offset: Optional[int] = Query(default=None),
    limit: Optional[int] = Query(default=None),
):
    """Read lines (1-based, inclusive) or characters (0-based offset) of a pasted text file."""
    raw_token = _bearer(request)
    if raw_token is None:
        return _fail(401, "Authorization header is required")
    return _text_read_authenticated(doc_id, text_id, raw_token, start_line=start_line, end_line=end_line,
                                    offset=offset, limit=limit)


@router.get("/{doc_id}/texts/{text_id}/search")
def search_worker_conversation_text(
    doc_id: str, text_id: str, request: Request,
    q: str = Query(default=""),
    cursor: Optional[int] = Query(default=None),
):
    """Find a string in a pasted text file."""
    raw_token = _bearer(request)
    if raw_token is None:
        return _fail(401, "Authorization header is required")
    return _text_search_authenticated(doc_id, text_id, raw_token, q, cursor)


@router.get("/{doc_id}/turns")
async def list_worker_conversation_turns(
    doc_id: str,
    request: Request,
    after_seq: Optional[int] = Query(default=None),
    before_seq: Optional[int] = Query(default=None),
    limit: Optional[int] = Query(default=None),
    include_head: Optional[int] = Query(default=None),
    through_seq: Optional[int] = Query(default=None),
):
    """Hand a worker the range it has not read yet.

    The server advances this worker's cursor to the last turn actually included in the
    response, so the next call continues rather than repeating — the worker is never
    asked to compute where it left off.
    """
    raw_token = _bearer(request)
    if raw_token is None:
        return _fail(401, "Authorization header is required")
    # Every DB touch below is synchronous, so it runs off the event loop.
    return await anyio.to_thread.run_sync(
        _list_authenticated, doc_id, raw_token, after_seq, before_seq, limit,
        bool(include_head), through_seq,
    )


@router.post("/{doc_id}/turn", status_code=201)
async def append_worker_conversation_turn(doc_id: str, request: Request):
    raw_token = _bearer(request)
    if raw_token is None:
        return _fail(401, "Authorization header is required")
    try:
        payload = await request.json()
    except Exception:
        return _fail(400, "Request body is not valid JSON")
    try:
        body = WorkerConversationTurnAppend.model_validate(payload)
    except ValidationError as exc:
        first = exc.errors()[0]
        field = ".".join(str(part) for part in first.get("loc", ()))
        message = f"{field}: {first.get('msg', 'invalid request')}" if field else first.get("msg", "invalid request")
        return _fail(422, message)
    return await anyio.to_thread.run_sync(_append_authenticated, doc_id, body, raw_token)