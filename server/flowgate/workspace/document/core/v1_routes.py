"""Single-document retrieval endpoints.

GET /api/v1/document/{id}
GET /api/v1/document/{id}/path
GET /api/v1/document/{project}/branches/{branch}/{module}/{group}/{doc}  ← T247 path-style
"""
from __future__ import annotations

import json
import re as _re
from typing import Any, Optional

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel

from flowgate.infra.db.resilience import unavailable
from flowgate.workspace.conversation.repository import conversation_turns as conversation_turn_store
from flowgate.workspace.document.repository import documents as db_docs
from flowgate.workspace.document.repository import document_reviews as db_reviews
from flowgate.infra.storage.paths import resolve_storage_path
from flowgate.ai.source.auth_outbound import verify_bearer, can_read_project, is_chat_token
from flowgate.account.identity.rbac.permission import has_permission
from flowgate.workspace.question.q import get_answers_for_document
from flowgate.ai.invoke import response_slim as ai_response_slim
from flowgate.workspace.conversation.turns import markdown as conversation_markdown_service
from flowgate.workspace.document.core.lookup import outline as outline_svc
from flowgate.workspace.conversation.turns.turn import ConversationTurnError
from flowgate.interaction.help.url import help_url
from flowgate.shared.id_validators import (
    validate_project_id,
    validate_group_id,
    validate_doc_id,
)
from flowgate.workspace.document.core.type_code import DOC_ID_TAIL_RE, doc_code_seq_text
from flowgate.delivery.gate.flow_uploads import FlowUploadRoute, of_flow
import LogAssist.log as logger

router = APIRouter(prefix="/api/v1", tags=["OutboundDocument"], route_class=FlowUploadRoute)


def _parse_rejection_history(raw: Any) -> list:
    """DB rejection_history JSON string -> API list, with AI provider evidence attached.

    Every item gains ``rejection_provider``/``response_provider``
    (both nullable) via pipeline_service.enrich_rejection_history_provenance, the same
    one function the console-facing documents.py router calls, so the two read
    surfaces cannot report different providers for the same rejection.
    """
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return []
    if not isinstance(parsed, list):
        return []
    from flowgate.flow.workflow.pipeline.service import enrich_rejection_history_provenance
    # (T-1): each item also tells its actors (the AI, the issuer as requested_by only).
    return [db_reviews.rejection_actors(item) for item in enrich_rejection_history_provenance(parsed)]


def _fail(status: int, message: str) -> JSONResponse:
    return JSONResponse(
        status_code=status,
        content={"ok": False, "http_status": status,
                 "error_message": message, "help_url": help_url()},
    )


def _shape_review(row: dict) -> dict:
    raw_findings = row.get("findings")
    findings: list = []
    if isinstance(raw_findings, str):
        try:
            parsed = json.loads(raw_findings)
            if isinstance(parsed, list):
                findings = parsed
        except (json.JSONDecodeError, TypeError):
            findings = []
    elif isinstance(raw_findings, list):
        findings = raw_findings
    return {
        "id": row.get("id"),
        "revision_no": row.get("revision_no"),
        "reviewer_id": row.get("reviewer_id"),
        # one shared builder for both read surfaces, so the key set and
        # the true/false/null normalization of fallback_used cannot drift apart.
        "review_provider": db_reviews.review_provider_payload(row),
        "actor": db_reviews.review_actor(row),          # (T-1)
        "review_intent": row.get("review_intent"),
        "superseded_review_id": row.get("superseded_review_id"),
        "verdict": row.get("verdict"),
        "finding_count": len(findings),
        "findings": findings,
        "comment": row.get("comment"),
        "reviewed_at": row.get("reviewed_at"),
        "created_at": row.get("created_at"),
    }


def _load_reviews(doc_id: str) -> tuple[Optional[dict], list[dict]]:
    try:
        rows = db_reviews.list_by_doc(doc_id)
    except Exception:
        return None, []
    history = [_shape_review(row) for row in rows]
    return (history[0] if history else None), history


def _load_test_runs(doc_id: str) -> tuple[Optional[dict], list[dict]]:
    try:
        from flowgate.delivery.verify.runs import service as test_run_service

        return test_run_service.load_test_run_embed(doc_id)
    except Exception:
        return None, []


def _file_content(doc: dict) -> Optional[str]:
    """Read the durable artifact used by non-live and legacy conversations."""
    from flowgate.infra.storage.body import file_body_read_state

    return file_body_read_state(doc)[1]


def _content_state(doc: dict, content) -> str:
    if "_snapshot_content_state" in doc:
        return doc["_snapshot_content_state"]
    from flowgate.infra.storage.body import body_path_state

    return "readable" if content is not None else body_path_state(doc)[1]


def _download_available(doc: dict) -> bool:
    """Return whether the row has a currently readable durable Markdown artifact."""
    file_path = doc.get("file_path")
    if not file_path:
        return False
    try:
        resolved = resolve_storage_path(file_path, doc.get("project_id"), branch=doc.get("branch", "main") or "main")
        return resolved is not None and resolved.is_file()
    except (OSError, ValueError, AttributeError):
        return False


def _document_filename(doc_id: str) -> str:
    if DOC_ID_TAIL_RE.search(doc_id) is None:
        raise ValueError(f"doc_id format is invalid: {doc_id!r}")
    return f"{doc_id}.md"


def _uses_live_conversation_content(doc: dict) -> bool:
    """Whether a CH's database turns, rather than its snapshot, are canonical now."""
    if doc.get("type_code") != "CH":
        return False
    try:
        return conversation_turn_store.migration_state(doc["doc_id"]) == "migrated"
    except Exception as exc:  # database trouble must not make ordinary document GET fail
        logger.warning(f"[document/{doc.get('doc_id')}] failed to resolve CH state: {exc}")
        return False


def _resolve_live_content(doc: dict) -> Optional[str]:
    """Resolve the body visible now, falling back to the durable file artifact."""
    if _uses_live_conversation_content(doc):
        try:
            return conversation_markdown_service.render_markdown(doc["doc_id"])["content"]
        except ConversationTurnError as exc:
            logger.warning(
                f"[document/{doc.get('doc_id')}] live CH render failed; using file snapshot: {exc}"
            )
            try:
                return _file_content(doc)
            except OSError as file_exc:
                logger.warning(
                    f"[document/{doc.get('doc_id')}] failed to read CH file fallback: {file_exc}"
                )
                return None
    return _file_content(doc)


_LEGACY_PROJECT_RE = _re.compile(r"^[a-z0-9_\-\u3131-\u318E\uAC00-\uD7A3]+$")
_LEGACY_GROUP_SEQ_RE = _re.compile(r"^\d{4}$")
_LEGACY_DOC_CODE_RE = _re.compile(r"^[A-Z]+\d{4}$")
_LEGACY_GROUP_ID_RE = _re.compile(r"^[a-z0-9_\-\u3131-\u318E\uAC00-\uD7A3]+-__ALL__-\d{4}$")
_LEGACY_DOC_ID_RE = _re.compile(r"^[a-z0-9_\-\u3131-\u318E\uAC00-\uD7A3]+-__ALL__-\d{4}-[A-Z]+\d{4}$")


def _validate_outbound_project_id(project: str) -> None:
    try:
        validate_project_id(project)
    except ValueError:
        if not _LEGACY_PROJECT_RE.fullmatch(project):
            raise ValueError(f"project_id format is invalid: {project!r}")


def _validate_outbound_doc_id(doc_id: str) -> None:
    if _LEGACY_DOC_ID_RE.fullmatch(doc_id):
        return
    validate_doc_id(doc_id)


def _compose_group_doc_ids(project: str, module: str, group: str, doc: str) -> tuple[str, str]:
    _validate_outbound_project_id(project)

    if _LEGACY_GROUP_ID_RE.fullmatch(group):
        group_id = group
    else:
        if not _LEGACY_GROUP_SEQ_RE.fullmatch(group):
            raise ValueError(f"group_id format is invalid: {group!r}")
        group_id = f"{project}-{module}-{group}"

    if _LEGACY_DOC_ID_RE.fullmatch(doc):
        doc_id = doc
        if not doc_id.startswith(f"{group_id}-"):
            raise ValueError(f"doc_id format is invalid: {doc!r}")
    else:
        if not _LEGACY_DOC_CODE_RE.fullmatch(doc):
            raise ValueError(f"doc_id format is invalid: {doc!r}")
        doc_id = f"{group_id}-{doc}"

    return group_id, doc_id


# Branch-segment drift is handled by storage.paths.resolve_storage_path().


@router.get("/document")
def get_document_rpc(doc_id: str = Query(...), request: Request = None):
    return get_document(request, doc_id)


@router.get("/document/path")
def get_document_path_rpc(doc_id: str = Query(...), request: Request = None):
    return get_document_path(request, doc_id)


_ATTACHMENT_KIND_FORBIDDEN = frozenset({"none"})


def _validate_document_scope(auth: dict, document: dict, doc_id: str) -> Optional[JSONResponse]:
    if not can_read_project(auth, document.get("project_id")):
        return _fail(403, "You do not have permission to read this project")
    if auth.get("_is_user_jwt") or auth.get("doc_ref") == doc_id:
        return None
    group_id = auth.get("group_id")
    if group_id and group_id == document.get("group_id"):
        return None
    return _fail(403, "This token is not scoped to this document.")


def _validate_document_read_scope(auth: dict, document: dict, doc_id: str) -> Optional[JSONResponse]:
    """Read-only routes: a chat token reads any document its caller may read."""
    if is_chat_token(auth):
        if not can_read_project(auth, document.get("project_id")):
            return _fail(403, "You do not have permission to read this project")
        return None
    return _validate_document_scope(auth, document, doc_id)


def _attachment_read_kind(auth: dict):
    """Single-source reuse: the same kind judgment the source tools use.

    A token whose effective source-access kind is ``none`` gets no attachment API either
    (list/read/copy alike) -- attachments are additional access ON TOP OF source access,
    never a side door around it.
    """
    from flowgate.ai.source.tools import registry as tool_registry

    kind, _reason = tool_registry.kind_for_token(auth)
    if kind in _ATTACHMENT_KIND_FORBIDDEN:
        return kind, _fail(403, "This token has no source access; attachment access is unavailable.")
    return kind, None


def _attachment_briefs(doc_id: str) -> list:
    """Attachment metadata for document GET discovery -- never the
    content. Raises ``AttachmentError`` on a registry/storage failure instead of
    swallowing it into ``[]``: an empty list means a confirmed
    absence of attachments, so a service failure must surface as an error the caller can
    tell apart from that, not silently collapse into the same envelope."""
    from flowgate.workspace.document import attachments

    try:
        data = attachments.list_attachments(doc_id)
    except attachments.AttachmentError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise attachments.unexpected(
            exc, operation="worker:document_get:attachments", doc_id=doc_id
        ) from exc
    return [
        {
            "filename": row.get("filename"),
            "size": row.get("size"),
            "content_type": row.get("content_type"),
            "uploaded_at": row.get("uploaded_at"),
        }
        for row in data.get("attachments") or []
    ]


@router.get("/flow/{flow_id}/attachments")
def get_flow_attachments(request: Request, flow_id: str):
    """Metadata only. Workers reuse existing document read/copy URLs for selected files."""
    auth = verify_bearer(request)
    if isinstance(auth, JSONResponse):
        return auth
    if not auth.get("group_id") or auth.get("group_id") != flow_id:
        return _fail(403, "This token is not scoped to this Flow.")
    _kind, err = _attachment_read_kind(auth)
    if err is not None:
        return err
    from flowgate.workspace.document.attachments.flow import rows
    from urllib.parse import quote
    data = rows(flow_id)
    return {"ok": True, "flow_id": flow_id, "attachments": [
        {"key": row["key"], "doc_id": row["doc_id"], "filename": row["filename"], "display_name": row["display_name"],
         "size": row["size"], "content_type": row["content_type"], "content_sha256": row["content_sha256"],
         "read_url": f"/api/v1/document/{quote(row['doc_id'], safe='')}/attachments/{quote(row['filename'], safe='')}/read",
         "copy_url": f"/api/v1/document/{quote(row['doc_id'], safe='')}/attachments/{quote(row['filename'], safe='')}/copy"}
        for row in data], "count": len(data)}


@router.get("/document/{doc_id}/attachments")
def get_document_attachments(request: Request, doc_id: str):
    """Worker-token attachment list -- bridges the existing attachment
    service to the worker surface; Console keeps its own /documents/... route untouched."""
    auth = verify_bearer(request)
    if isinstance(auth, JSONResponse):
        return auth

    try:
        _validate_outbound_doc_id(doc_id)
    except ValueError as exc:
        return _fail(422, str(exc))
    document = db_docs.get_by_id(doc_id)
    if document is None:
        return _fail(404, f"Document {doc_id} does not exist")
    scope_err = _validate_document_read_scope(auth, document, doc_id)
    if scope_err is not None:
        return scope_err

    _kind, err = _attachment_read_kind(auth)
    if err is not None:
        return err

    from flowgate.workspace.document import attachments

    try:
        data = attachments.list_attachments(doc_id)
    except attachments.AttachmentError as exc:
        return exc.response()
    except Exception as exc:  # noqa: BLE001
        return attachments.unexpected(
            exc, operation="worker:attachments:list", doc_id=doc_id
        ).response()

    return JSONResponse(content={
        "ok": True,
        "doc_id": doc_id,
        "attachments": [
            {
                "filename": row.get("filename"),
                "size": row.get("size"),
                "content_type": row.get("content_type"),
                "uploaded_at": row.get("uploaded_at"),
            }
            for row in data.get("attachments") or []
        ],
        "count": data.get("count", 0),
        "flow_attachments_url": f"/api/v1/flow/{document['group_id']}/attachments" if auth.get("group_id") == document.get("group_id") and document.get("group_id") else None,
    })


@router.get("/document/{doc_id}/attachments/{name}/read")
def get_document_attachment_read(
    request: Request,
    doc_id: str,
    name: str,
    mode: str = Query("auto"),
    encoding: str = Query("utf-8"),
):
    """Worker-token attachment content read. ``read`` and ``read_write``
    kinds may call this; ``none`` may not."""
    auth = verify_bearer(request)
    if isinstance(auth, JSONResponse):
        return auth

    try:
        _validate_outbound_doc_id(doc_id)
    except ValueError as exc:
        return _fail(422, str(exc))
    document = db_docs.get_by_id(doc_id)
    if document is None:
        return _fail(404, f"Document {doc_id} does not exist")
    scope_err = _validate_document_read_scope(auth, document, doc_id)
    if scope_err is not None:
        return scope_err

    _kind, err = _attachment_read_kind(auth)
    if err is not None:
        return err

    from flowgate.workspace.document import attachments

    try:
        data = attachments.read_attachment(doc_id, name, mode, encoding)
    except attachments.AttachmentError as exc:
        return exc.response()
    except Exception as exc:  # noqa: BLE001
        return attachments.unexpected(
            exc, operation="worker:attachments:read", doc_id=doc_id
        ).response()

    return JSONResponse(content={"ok": True, "doc_id": doc_id, **data})


class _AttachmentCopyBody(BaseModel):
    """Worker copy carries only ``target_path``. Unlike the console
    contract there is no ``group_id`` field: the destination is always the caller's own
    group worktree, never a value the request can steer."""

    target_path: Optional[str] = None


@router.post("/document/{doc_id}/attachments/{name}/copy")
def post_document_attachment_copy(
    request: Request, doc_id: str, name: str, body: _AttachmentCopyBody
):
    """Worker-token attachment copy-to-source. Requires read_write source
    access -- copy is a source tree mutation, not a read."""
    auth = verify_bearer(request)
    if isinstance(auth, JSONResponse):
        return auth

    try:
        _validate_outbound_doc_id(doc_id)
    except ValueError as exc:
        return _fail(422, str(exc))
    document = db_docs.get_by_id(doc_id)
    if document is None:
        return _fail(404, f"Document {doc_id} does not exist")
    scope_err = _validate_document_scope(auth, document, doc_id)
    if scope_err is not None:
        return scope_err

    from flowgate.ai.source.tools import registry as tool_registry

    kind, _reason = tool_registry.kind_for_token(auth)
    if kind != "read_write":
        return _fail(403, "Copying an attachment into source requires read_write source access.")

    group_id = auth.get("group_id")
    if not group_id:
        # C5's caller: a doc_ref-scoped token (no group_id) would otherwise pass ``None``
        # through to copy_to_source, which resolve_copy_root treats as "target the base
        # checkout" (that fallback exists for the Console's own group_id:null contract,
        # documents.py:2983 -- never for a worker). Refuse rather than let an
        # exact-doc-match token with no group binding land a write in the base checkout.
        return _fail(403, "Copying an attachment into source requires a group-bound token.")

    from flowgate.workspace.document import attachments

    try:
        data = attachments.copy_to_source(
            doc_id, name, body.target_path, group_id, auth
        )
    except attachments.AttachmentError as exc:
        return exc.response()
    except Exception as exc:  # noqa: BLE001
        return attachments.unexpected(
            exc, operation="worker:attachments:copy", doc_id=doc_id
        ).response()

    return JSONResponse(status_code=201, content={"ok": True, "doc_id": doc_id, **data})


def _flow_of_run_token(request: Request) -> Optional[dict]:
    from flowgate.workspace.document.attachments.requests import service as attachment_requests
    from flowgate.workspace.project.repository import groups

    raw = request.headers.get("Authorization", "")
    try:
        requester = attachment_requests.requester_from_raw_token(raw[7:].strip() if raw.startswith("Bearer ") else "")
    except attachment_requests.RequestError:
        return None
    return groups.get_by_id(requester.flow_id)


@router.post("/attachment-requests", status_code=201)
@of_flow(_flow_of_run_token)
async def post_attachment_upload_request(request: Request):
    """AI attachment upload request -- the HTTP transport for CLI
    providers and remote Agents. multipart/form-data: ``file`` (the bytes the AI produced in
    its own environment) and optional ``meta`` (JSON: ``filename``, ``note``, and for a chat
    ``target: {"node_key"}``). Answers at once with the stored request; the person's decision
    comes later and never blocks the run. Any live chat or card run token whose source-access
    kind is read or read_write may ask (reading mode included) -- nothing is registered until a
    person approves.
    """
    import json as _json

    from flowgate.workspace.document.attachments.requests import service as attachment_requests

    raw = request.headers.get("Authorization", "")
    raw = raw[7:].strip() if raw.startswith("Bearer ") else ""
    try:
        import anyio.to_thread

        requester = await anyio.to_thread.run_sync(attachment_requests.requester_from_raw_token, raw)
        try:
            form = await request.form()
        except Exception:
            raise attachment_requests.RequestError(
                422, "attachment_request_invalid", "send multipart/form-data with a file part")
        upload = form.get("file")
        if upload is None or isinstance(upload, str) or not hasattr(upload, "read"):
            raise attachment_requests.RequestError(422, "attachment_request_invalid", "the file part is required")
        files = [v for v in form.getlist("file") if not isinstance(v, str)]
        if len(files) != 1:
            raise attachment_requests.RequestError(
                422, "attachment_request_invalid", "send exactly one file per request")
        meta_raw = form.get("meta")
        meta = None
        if meta_raw not in (None, ""):
            if not isinstance(meta_raw, str):
                raise attachment_requests.RequestError(422, "attachment_request_invalid", "meta must be JSON text")
            try:
                meta = _json.loads(meta_raw)
            except ValueError:
                raise attachment_requests.RequestError(422, "attachment_request_invalid", "meta is not valid JSON")
        row = await attachment_requests.acreate_from_upload(requester, meta, upload)
    except attachment_requests.RequestError as exc:
        return JSONResponse(status_code=exc.status, content=exc.body())
    except Exception as exc:  # noqa: BLE001
        logger.error(f"attachment upload request failed: {type(exc).__name__}: {exc}")
        return JSONResponse(status_code=500, content={"ok": False, "error": {
            "code": "attachment_request_failed", "message": "the request could not be stored"}})
    return JSONResponse(status_code=201, content=attachment_requests.ai_result(row))


# T247/T564 — path-style endpoint (including branch). Registered before the 1-segment {doc_id} endpoint.
@router.get("/document/{project}/branches/{branch}/{module}/{group}/{doc}")
def get_document_by_path(
    request: Request, project: str, branch: str, module: str, group: str, doc: str
):
    """Path-style document retrieval (T247/T564): /{project}/branches/{branch}/{module}/{group}/{doc}."""
    auth = verify_bearer(request)
    if isinstance(auth, JSONResponse):
        return auth

    if module != "__ALL__":
        return _fail(400, f"module currently only supports __ALL__ (input: {module})")

    try:
        _, doc_canonical = _compose_group_doc_ids(project, module, group, doc)
    except ValueError as exc:
        return _fail(422, str(exc))

    document = db_docs.get_by_id(doc_canonical)
    if document is None:
        return _fail(404, f"document not found: {doc_canonical}")
    doc_id = document["doc_id"]
    scope_error = _validate_document_read_scope(auth, document, doc_id)
    if scope_error is not None:
        return scope_error

    file_path = document.get("file_path")
    try:
        from flowgate.flow.graph.ports import card_document_ports
        document, content, content_state = card_document_ports.card_edit("read", document)
    except (OSError, UnicodeError, RuntimeError) as exc:
        if unavailable(exc):
            raise
        return _fail(500, "An error occurred while reading the document content")

    resp: dict = {
        "ok": True,
        "doc_id": doc_id,
        "type": document.get("type_code"),
        "title": document.get("title"),
        "status": document.get("status"),
        "revision_no": document.get("revision_no", 0),
        "owner_id": document.get("owner_id"),
        "triggered_by": document.get("triggered_by"),
        "group_id": document.get("group_id"),
        "project": document.get("project_id"),
        "branch": document.get("branch", branch) or branch or "main",
        "module": document.get("module"),
        "stored_path": document.get("file_path"),
        "content": content,
        "download_available": _download_available(document),
        "doc_review_status": document.get("doc_review_status"),
        "rejection_reason": document.get("rejection_reason"),
        "rejection_history": _parse_rejection_history(document.get("rejection_history")),
        "created_at": document.get("created_at"),
        "updated_at": document.get("updated_at"),
    }
    # Q&A is sub-data of every document. Attach the answers key only to
    # documents that have a container (query) — Q doc-type gating removed (Q type retired).
    qa_pairs = get_answers_for_document(doc_id)
    if qa_pairs:
        resp["answers"] = qa_pairs
    resp["ai_review"], resp["ai_review_history"] = _load_reviews(doc_id)
    resp["test_run"], resp["test_run_history"] = _load_test_runs(doc_id)
    return JSONResponse(content=resp)


# T565/R2: backward-compatible endpoint — supports pre-T564 URL (branch='main' fixed)
@router.get("/document/{project}/{module}/{group}/{doc}")
def get_document_by_path_legacy(
    request: Request, project: str, module: str, group: str, doc: str
):
    """T565/R2: Backward compatibility for old path-style URLs (branch='main' fixed)."""
    return get_document_by_path(request, project, "main", module, group, doc)


@router.get("/document/{doc_id}/path")
def get_document_path(request: Request, doc_id: str):
    """Document file path lookup."""
    auth = verify_bearer(request)
    if isinstance(auth, JSONResponse):
        return auth

    try:
        _validate_outbound_doc_id(doc_id)
    except ValueError as exc:
        return _fail(422, str(exc))

    doc = db_docs.get_by_id(doc_id)
    if doc is None:
        return _fail(404, f"Document {doc_id} does not exist")

    scope_error = _validate_document_read_scope(auth, doc, doc_id)
    if scope_error is not None:
        return scope_error
    return JSONResponse(content={
        "ok": True,
        "doc_id": doc_id,
        "stored_path": doc.get("file_path"),
        "branch": doc.get("branch", "main"),
    })


@router.get("/document/{doc_id}/reviews")
def get_document_reviews(request: Request, doc_id: str):
    """Retrieve structured AI review history for a document."""
    auth = verify_bearer(request)
    if isinstance(auth, JSONResponse):
        return auth

    try:
        _validate_outbound_doc_id(doc_id)
    except ValueError as exc:
        return _fail(422, str(exc))
    doc = db_docs.get_by_id(doc_id)
    if doc is None:
        return _fail(404, f"Document {doc_id} does not exist")
    scope_error = _validate_document_read_scope(auth, doc, doc_id)
    if scope_error is not None:
        return scope_error

    latest, history = _load_reviews(doc_id)
    return JSONResponse(content={
        "ok": True,
        "doc_id": doc_id,
        "ai_review": latest,
        "ai_review_history": history,
    })


# ── Four partial-read endpoints ─────────────────
#
# Until now, opening a document dragged the entire body along. The four endpoints below are
# ways to fetch only the part you need, and they are **all additive**: no field is removed
# from, and no meaning changed in, the existing `GET /document/{doc_id}` response.
#
# Not one line of computation lives here. Outlines, sections and coordinates are all done by
# document_outline_service, and this file only repackages the result into the shape the plan
# fixed — so one named number never differs per screen ('s purpose).


def _fail_with(status: int, message: str, extra: Optional[dict] = None) -> JSONResponse:
    """Attach the extra required fields on a failure response (candidates, revision, ...)."""
    content: dict = {
        "ok": False,
        "http_status": status,
        "error_message": message,
        "help_url": help_url(),
    }
    if extra:
        content.update(extra)
    return JSONResponse(status_code=status, content=content)


def _document_text(doc: dict):
    """Build the text partial reads work on, from the same canonical body the document GET returns."""
    content = _resolve_live_content(doc)
    if content is None:
        return None
    return outline_svc.DocumentText.from_raw(content)


def _load_for_query(request: Request, doc_id: str, revision_no: Optional[int]):
    """Shared validation for all four reads; check order matters.

    1 token → 2 doc_id format → 3 document exists → 6 revision_no match. Reading the body (7)
    comes after, but a 409 must carry ``content_sha256``, so the file is
    read up front. If unreadable only the fingerprint is null and the order is preserved.

    **Check 6 (409) coming before check 8 (404)** is the heart of this order. Answering "no
    such section" for a stale locator makes the worker think a heading was deleted and hunt in the wrong place.
    """
    auth = verify_bearer(request)
    if isinstance(auth, JSONResponse):
        return auth, None, None
    # The three reads below slim their answer for an AI token only.
    ai_response_slim.remember_auth(request, auth)

    try:
        _validate_outbound_doc_id(doc_id)
    except ValueError as exc:
        return _fail(422, str(exc)), None, None

    doc = db_docs.get_by_id(doc_id)
    if doc is None:
        return _fail(404, f"Document {doc_id} does not exist"), None, None
    scope_error = _validate_document_read_scope(auth, doc, doc_id)
    if scope_error is not None:
        return scope_error, None, None

    try:
        from flowgate.flow.graph.ports import card_document_ports
        doc, content, content_state = card_document_ports.card_edit("read", doc)
        text = outline_svc.DocumentText.from_raw(content) if content is not None else None
    except (OSError, UnicodeError, RuntimeError) as exc:
        if unavailable(exc):
            raise
        return _fail_with(500, "An error occurred while reading the document content"), None, None
    current = int(doc.get("revision_no", 0) or 0)
    if revision_no is not None and int(revision_no) != current:
        return _fail_with(
            409,
            f"revision changed: requested r{int(revision_no)}, current r{current}",
            {
                "doc_id": doc_id,
                "requested_revision_no": int(revision_no),
                "current_revision_no": current,
                "content_sha256": text.content_sha256 if text is not None else None,
            },
        ), None, None
    return None, doc, text


@router.get("/document/{doc_id}/outline")
def get_document_outline(
    request: Request,
    doc_id: str,
    max_level: int = Query(outline_svc.MAX_HEADING_LEVEL),
    revision_no: Optional[int] = Query(None),
):
    """Outline lookup. Not one character of the body is included.

    A document with no headings gets 200 and an empty ``items``. A 404 would make the worker
    think the document itself is missing — common, since requirement (R) documents are usually short prose.
    """
    err, doc, text = _load_for_query(request, doc_id, revision_no)
    if err is not None:
        return err
    if text is None:
        return _fail_with(404, f"document body is not readable: {doc_id}",
                          {"content_state": _content_state(doc, None)})

    # max_level is only a display depth, so an out-of-range value is clamped rather than
    # rejected. Bouncing one outline read with a 422 buys nothing in unattended work.
    level = max(1, min(int(max_level), outline_svc.MAX_HEADING_LEVEL))
    items, truncated = outline_svc.outline_items(text, level)
    return JSONResponse(content=ai_response_slim.for_ai(request, {
        "ok": True,
        "doc_id": doc_id,
        "revision_no": int(doc.get("revision_no", 0) or 0),
        "content_sha256": text.content_sha256,
        "title": doc.get("title"),
        "type": doc.get("type_code"),
        "document_lines": text.document_lines,
        "document_chars": text.document_chars,
        "body_line_start": text.body_line_start,
        "section_total": text.section_total,
        "content_state": "readable",
        "max_level": level,
        "truncated": truncated,
        "items": items,
        # The card this document belongs to (card_ref, card_name, slot, node_key); null for none (CH etc.).
        "card": _document_card(doc),
    }, keep=ai_response_slim.OUTLINE_KEEP + ("card",), whole=ai_response_slim.OUTLINE_WHOLE))


@router.get("/document/{doc_id}/section")
def get_document_section(
    request: Request,
    doc_id: str,
    section: Optional[str] = Query(None),
    section_id: Optional[str] = Query(None),
    lines: Optional[str] = Query(None),
    chars: Optional[str] = Query(None),
    include_children: bool = Query(True),
    max_chars: Optional[int] = Query(None),
    revision_no: Optional[int] = Query(None),
):
    """Section read.

    Send **exactly one** of ``section``/``section_id``/``lines``/``chars``. Whether found by
    name or by line number the same locator comes back, so outline → section read → search
    results all chain together.

    Past the cap it returns whole lines only, **never cutting mid-line**, along with a
    ``next_locator`` to continue from. That is why ``chars`` can be less than ``max_chars``.
    """
    err, doc, text = _load_for_query(request, doc_id, revision_no)
    if err is not None:
        return err
    if text is None:
        return _fail_with(404, f"document body is not readable: {doc_id}",
                          {"content_state": _content_state(doc, None)})

    rev = int(doc.get("revision_no", 0) or 0)
    try:
        limit = outline_svc.clamp_max_chars(max_chars)
        resolved = outline_svc.resolve_locator(
            text, doc_id, rev,
            section=section, section_id=section_id, lines=lines, chars=chars,
            include_children=include_children,
        )
    except outline_svc.LocatorError as exc:
        return _fail_with(exc.status, exc.message, exc.extra)

    last_line, truncated = outline_svc.cut_to_limit(
        text, resolved.line_start, resolved.line_end, limit
    )
    enclosing = resolved.item or outline_svc.enclosing_section(text.items, resolved.line_start)
    locator = outline_svc.build_locator(
        text, doc_id, rev, resolved.line_start, last_line, enclosing
    )
    next_locator = None
    if truncated:
        # Continuation keeps pointing at the same section and only advances the start line; the end stays the section's end.
        next_locator = outline_svc.build_locator(
            text, doc_id, rev, last_line + 1, resolved.line_end, enclosing,
            char_start=text.char_start_of(last_line + 1),
            char_end=text.char_end_of(resolved.line_end),
        )

    return JSONResponse(content=ai_response_slim.for_ai(request, {
        "ok": True,
        "doc_id": doc_id,
        "revision_no": rev,
        "content_sha256": text.content_sha256,
        "content_state": "readable",
        "resolved_by": resolved.resolved_by,
        "ambiguous": resolved.ambiguous,
        "candidates": resolved.candidates,
        "include_children": include_children,
        "locator": locator,
        # text includes the heading line itself, so pasting what you receive reproduces the original.
        "heading": text.heading_line_text(enclosing),
        "text": text.slice_lines(resolved.line_start, last_line),
        "chars": locator["char_end"] - locator["char_start"],
        "lines": last_line - resolved.line_start + 1,
        "body_line_start": text.body_line_start,
        "document_lines": text.document_lines,
        "document_chars": text.document_chars,
        "truncated": truncated,
        "next_locator": next_locator,
    }, keep=ai_response_slim.SECTION_KEEP, whole=ai_response_slim.SECTION_WHOLE))


@router.get("/document/{doc_id}/meta")
def get_document_meta(
    request: Request,
    doc_id: str,
    revision_no: Optional[int] = Query(None),
):
    """Everything except the body.

    The existing ``GET /document/{doc_id}`` response minus ``content``, plus ``answers_count``
    and ``body``. **The ``content`` key is absent entirely** — leaving it ``null`` would be
    indistinguishable from a document whose body is empty.

    A missing or unreadable file still gets 200: the document card (title, status, review
    state, revision) must be drawable independently of the body.
    """
    err, doc, text = _load_for_query(request, doc_id, revision_no)
    if err is not None:
        return err

    if text is None:
        body = {
            "present": False, "chars": 0, "lines": 0, "body_line_start": 1,
            "section_total": 0, "content_sha256": None, "outline_url": None,
        }
    else:
        path = request.url.path
        outline_url = (path[: -len("/meta")] + "/outline") if path.endswith("/meta") else None
        body = {
            "present": True,
            "chars": text.document_chars,
            "lines": text.document_lines,
            "body_line_start": text.body_line_start,
            "section_total": text.section_total,
            "content_sha256": text.content_sha256,
            "outline_url": outline_url,
        }

    resp: dict = {
        "ok": True,
        "doc_id": doc_id,
        "type": doc.get("type_code"),
        "title": doc.get("title"),
        "status": doc.get("status"),
        "revision_no": int(doc.get("revision_no", 0) or 0),
        "owner_id": doc.get("owner_id"),
        "triggered_by": doc.get("triggered_by"),
        "group_id": doc.get("group_id"),
        "project": doc.get("project_id"),
        "module": doc.get("module"),
        "branch": doc.get("branch", "main"),
        "stored_path": doc.get("file_path"),
        "doc_review_status": doc.get("doc_review_status"),
        "rejection_reason": doc.get("rejection_reason"),
        "rejection_history": _parse_rejection_history(doc.get("rejection_history")),
        "created_at": doc.get("created_at"),
        "updated_at": doc.get("updated_at"),
    }
    resp["ai_review"], resp["ai_review_history"] = _load_reviews(doc_id)
    resp["test_run"], resp["test_run_history"] = _load_test_runs(doc_id)
    # Use the existing lookup if you need answer contents; the point here is to omit bodies, so only counts.
    from flowgate.workspace.project.repository import groups as db_groups
    group = db_groups.get_by_id(doc.get("group_id")) if doc.get("group_id") else None
    resp["group_title"] = (group.get("title") if group and
                           group.get("project_id") == doc.get("project_id") else None)
    resp["answers_count"] = len(get_answers_for_document(doc_id) or [])
    # The card this document belongs to (card_ref, card_name, slot, node_key); null for none (CH etc.).
    resp["card"] = _document_card(doc)
    body["state"] = _content_state(doc, text)
    resp["body"] = body
    resp["content_state"] = body["state"]
    return JSONResponse(content=ai_response_slim.for_ai(request, resp, keep=("group_title", "card")))


def _document_card(doc: dict) -> Optional[dict]:
    """The ``card`` block of a document read: which card holds it, so an AI names it ``F77-12(card title)`` rather
    than by its doc_id. None for a document no card holds; a single call, the list route does the whole group."""
    from flowgate.flow.card.identity import document_cards
    return document_cards.document_card(doc.get("doc_id"), doc.get("group_id"))


_RELATIONS_REFERENCED_BY_MAX = 50


def _doc_brief(doc_id: Optional[str]) -> Optional[dict]:
    """One document row for a relations response; only the id survives if the target was deleted."""
    if not doc_id:
        return None
    row = db_docs.get_by_id(doc_id)
    if row is None:
        return {"doc_id": doc_id, "type": None, "title": None, "status": None}
    return {
        "doc_id": row.get("doc_id"),
        "type": row.get("type_code"),
        "title": row.get("title"),
        "status": row.get("status"),
    }


def _doc_seq(row: dict) -> int:
    """Position within the bundle; when the ``seq`` column is empty it is read off the doc_id tail."""
    seq = row.get("seq")
    if isinstance(seq, int):
        return seq
    try:
        return int(str(seq))
    except (TypeError, ValueError):
        pass
    numeric = doc_code_seq_text((row.get("doc_id") or "").rsplit(".", 1)[-1])
    return int(numeric) if numeric is not None else 0


def _workflow_item_brief(item: Optional[dict]) -> Optional[dict]:
    if item is None:
        return None
    return {
        "item_seq": item.get("item_seq"),
        "type": item.get("type"),
        "label": item.get("label"),
        "status": item.get("status"),
        "result_doc_id": item.get("result_doc_id"),
    }


_WORKFLOW_UNDECIDED = {
    "root_doc_id": None, "doc_class": None, "decided": False, "item_seq": None,
    "type": None, "label": None, "status": None, "prev_item": None, "next_item": None,
    "orphan": False, "candidate_slots": [],
}


def _candidate_slots(items: list) -> list:
    """Reduce sequence items to the item_seq/type/empty triple the client needs
    to decide whether an orphaned document has anywhere to recover into.
    """
    return [
        {
            "item_seq": item.get("item_seq"),
            "type": item.get("type"),
            "empty": not bool(item.get("result_doc_id")),
        }
        for item in items
    ]


def _relations_workflow(doc_id: str, group_id: Optional[str] = None) -> dict:
    """Which workflow slot this is; with no decision it returns a set of all-null values."""
    from flowgate.flow.workflow.repository import workflow_sequences as db_wfseq

    try:
        sequence = db_wfseq.get_sequence_for_member_doc(doc_id)
    except Exception:  # noqa: BLE001 — a relations lookup must not die over the workflow
        sequence = None
    try:
        orphan = db_wfseq.is_orphaned_workflow_member(doc_id)
    except Exception:  # noqa: BLE001
        orphan = False
    if not sequence and orphan:
        # An orphaned document is never any slot's result_doc_id, so
        # get_sequence_for_member_doc above can never resolve it — this is the fallback
        # to the group's R/B root that lets an orphan still discover its candidate slots.
        try:
            sequence = db_wfseq.find_sequence_by_group_root(group_id)
        except Exception:  # noqa: BLE001
            sequence = None
    if not sequence:
        undecided = dict(_WORKFLOW_UNDECIDED)
        undecided["orphan"] = orphan
        undecided["candidate_slots"] = []
        return undecided
    try:
        items = db_wfseq.get_sequence_items(sequence["id"]) or []
    except Exception:  # noqa: BLE001
        items = []

    candidate_slots = _candidate_slots(items)
    root_doc_id = sequence.get("doc_id")
    mine_idx = None
    for idx, item in enumerate(items):
        if item.get("result_doc_id") == doc_id:
            mine_idx = idx
            break
    if mine_idx is None:
        # This document is not yet registered as any slot's output (the R that owns the workflow, say).
        return {
            "root_doc_id": root_doc_id,
            "doc_class": items[0].get("doc_class") if items else None,
            "decided": True,
            "item_seq": None, "type": None, "label": None, "status": None,
            "prev_item": None, "next_item": None, "orphan": orphan,
            "candidate_slots": candidate_slots,
        }
    mine = items[mine_idx]
    return {
        "root_doc_id": root_doc_id,
        "doc_class": mine.get("doc_class"),
        "decided": True,
        "item_seq": mine.get("item_seq"),
        "type": mine.get("type"),
        "label": mine.get("label"),
        "status": mine.get("status"),
        "prev_item": _workflow_item_brief(items[mine_idx - 1] if mine_idx > 0 else None),
        "next_item": _workflow_item_brief(
            items[mine_idx + 1] if mine_idx + 1 < len(items) else None
        ),
        "orphan": False,
        "candidate_slots": candidate_slots,
    }


@router.get("/document/{doc_id}/relations")
def get_document_relations(
    request: Request,
    doc_id: str,
    revision_no: Optional[int] = Query(None),
):
    """Relations lookup. **The body is never read.**

    Gathers what this document came from (``triggered_by``), what it points at (``target``),
    what points back at it (``referenced_by``), its neighbours in the same bundle, and which
    workflow slot it is. No new table, no new column — it only reads values that already exist.
    """
    auth = verify_bearer(request)
    if isinstance(auth, JSONResponse):
        return auth
    try:
        _validate_outbound_doc_id(doc_id)
    except ValueError as exc:
        return _fail(422, str(exc))
    doc = db_docs.get_by_id(doc_id)
    if doc is None:
        return _fail(404, f"Document {doc_id} does not exist")

    scope_error = _validate_document_read_scope(auth, doc, doc_id)
    if scope_error is not None:
        return scope_error
    current = int(doc.get("revision_no", 0) or 0)
    if revision_no is not None and int(revision_no) != current:
        return _fail_with(
            409,
            f"revision changed: requested r{int(revision_no)}, current r{current}",
            {"doc_id": doc_id, "requested_revision_no": int(revision_no),
             "current_revision_no": current, "content_sha256": None},
        )

    from flowgate.workspace.document.repository import document_revisions as db_revisions
    from flowgate.workspace.project.repository import groups as db_groups

    group_id = doc.get("group_id")
    group_row = db_groups.get_by_id(group_id) if group_id else None
    siblings = db_docs.get_documents_by_group_id(group_id) if group_id else []
    siblings.sort(key=lambda r: (_doc_seq(r), r.get("created_at") or "", r.get("doc_id") or ""))
    position = next(
        (i for i, r in enumerate(siblings) if r.get("doc_id") == doc_id), None
    )
    prev_doc = _doc_brief(siblings[position - 1]["doc_id"]) if position else None
    next_doc = (
        _doc_brief(siblings[position + 1]["doc_id"])
        if position is not None and position + 1 < len(siblings) else None
    )

    referrers = db_docs.get_documents_by_target_id(doc_id) if doc_id else []
    referenced_by = [
        {"doc_id": r.get("doc_id"), "type": r.get("type_code"),
         "title": r.get("title"), "status": r.get("status")}
        for r in referrers[:_RELATIONS_REFERENCED_BY_MAX]
    ]

    try:
        revisions = db_revisions.list_by_doc(doc_id) or []
    except Exception:  # noqa: BLE001
        revisions = []

    resp: dict = {
        "ok": True,
        "doc_id": doc_id,
        "revision_no": current,
        "group": {
            "group_id": group_id,
            "title": (group_row or {}).get("title"),
            "seq": _doc_seq(doc),
            "document_total": len(siblings),
            "prev_doc": prev_doc,
            "next_doc": next_doc,
        },
        "triggered_by": _doc_brief(doc.get("triggered_by")),
        "target": _doc_brief(doc.get("target_id")),
        "referenced_by": referenced_by,
        "superseded_by": _doc_brief(doc.get("superseded_by")),
        "workflow": _relations_workflow(doc_id, group_id),
        # Revision history only. The body of each revision is not served here.
        "revisions": [
            {
                "revision_no": r.get("revision_no"),
                "created_at": r.get("created_at"),
                "edit_reason": r.get("edit_reason"),
                "linked_doc_id": r.get("linked_doc_id"),
                "backup_path": r.get("backup_path"),
            }
            for r in revisions
        ],
        "answers_count": len(get_answers_for_document(doc_id) or []),
        "ai_review_count": len(_load_reviews(doc_id)[1]),
        "test_run_count": len(_load_test_runs(doc_id)[1]),
    }
    if len(referrers) > _RELATIONS_REFERENCED_BY_MAX:
        resp["referenced_by_truncated"] = True
    return JSONResponse(content=resp)


@router.get("/document/{doc_id}/download")
def download_document(request: Request, doc_id: str):
    """Download the current canonical Markdown using document-read authorization."""
    auth = verify_bearer(request)
    if isinstance(auth, JSONResponse):
        return auth
    try:
        _validate_outbound_doc_id(doc_id)
        filename = _document_filename(doc_id)
    except ValueError as exc:
        return _fail(422, str(exc))
    doc = db_docs.get_by_id(doc_id)
    if doc is None:
        return _fail(404, f"Document {doc_id} does not exist")
    scope_error = _validate_document_read_scope(auth, doc, doc_id)
    if scope_error is not None:
        return scope_error
    if not _download_available(doc):
        return _fail(404, "This document has no readable Markdown artifact")
    try:
        from flowgate.flow.graph.ports import card_document_ports
        doc, content, content_state = card_document_ports.card_edit("read", doc)
    except (OSError, UnicodeError, RuntimeError) as exc:
        if unavailable(exc):
            raise
        return _fail(500, "An error occurred while reading the document content")
    if content is None:
        return _fail(500, "An error occurred while reading the document content")
    return Response(
        content=content.encode("utf-8"),
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/document/{doc_id}")
def get_document(request: Request, doc_id: str):
    """Retrieve document content and metadata.

    A card display id (``flowgate.v02test.F77-12``, ``F77-12``) opens the card's representative document (its work
    instruction, else its requirement / bug document); a Flow id (``F77``) its root. The answer then carries
    ``requested_id`` and the stored ``doc_id``; a stored doc_id is read exactly as before."""
    auth = verify_bearer(request)
    if isinstance(auth, JSONResponse):
        return auth

    requested = doc_id
    alias = _resolve_display_id(auth, doc_id)
    if alias is not None:
        if not alias:
            return _fail(404, f"No card or Flow with a document matches {requested}")
        doc_id = alias["doc_id"]

    try:
        _validate_outbound_doc_id(doc_id)
    except ValueError as exc:
        return _fail(422, str(exc))

    doc = db_docs.get_by_id(doc_id)
    if doc is None:
        return _fail(404, f"Document {requested} does not exist")

    from flowgate.ai.source.auth_outbound import _jwt_user

    scope_error = _validate_document_read_scope(auth, doc, doc_id)
    if scope_error is not None:
        return scope_error

    file_path = doc.get("file_path")
    try:
        from flowgate.flow.graph.ports import card_document_ports
        doc, content, content_state = card_document_ports.card_edit("read", doc)
    except (OSError, UnicodeError, RuntimeError) as exc:
        if unavailable(exc):
            raise
        return _fail(500, "An error occurred while reading the document content")

    resp: dict = {
        "ok": True,
        "doc_id": doc_id,
        "type": doc.get("type_code"),
        "title": doc.get("title"),
        "status": doc.get("status"),
        "revision_no": doc.get("revision_no", 0),
        "owner_id": doc.get("owner_id"),
        "triggered_by": doc.get("triggered_by"),
        "group_id": doc.get("group_id"),
        "project": doc.get("project_id"),
        "module": doc.get("module"),
        "branch": doc.get("branch", "main"),
        "stored_path": doc.get("file_path"),
        "content": content,
        "content_state": content_state,
        "download_available": _download_available(doc),
        "doc_review_status": doc.get("doc_review_status"),
        "rejection_reason": doc.get("rejection_reason"),
        "rejection_history": _parse_rejection_history(doc.get("rejection_history")),
        "created_at": doc.get("created_at"),
        "updated_at": doc.get("updated_at"),
    }
    if auth.get("_is_user_jwt") or _validate_document_read_scope(auth, doc, doc_id) is None:
        from flowgate.workspace.document import attachments

        try:
            resp["attachments"] = _attachment_briefs(doc_id)
        except attachments.AttachmentError as exc:
            return exc.response()
    else:
        resp["attachments"] = []
    user = _jwt_user(auth)
    if user is not None:
        from flowgate.account.identity.rbac import capabilities

        resp["capabilities"] = capabilities.project(user, doc, doc)
    qa_pairs = get_answers_for_document(doc_id)
    if qa_pairs:
        resp["answers"] = qa_pairs
    resp["ai_review"], resp["ai_review_history"] = _load_reviews(doc_id)
    resp["test_run"], resp["test_run_history"] = _load_test_runs(doc_id)
    from flowgate.flow.card.identity import card_numbers
    card = card_numbers.card_of_document(doc_id, doc.get("group_id"))
    resp["card_ref"] = card["card_ref"] if card else None
    if requested != doc_id:
        resp["requested_id"] = requested
    return JSONResponse(content=resp)


def _resolve_display_id(auth, text: str) -> Optional[dict]:
    """The one Flow / card a display id names among the projects this caller reads (with a document); ``{}`` for
    a display id naming none (or several); None when ``text`` is no display id (a stored doc_id never is one)."""
    from flowgate.flow.card.identity import card_ids
    from flowgate.flow.card.identity import card_numbers
    if card_ids.parse(text, allow_bare=False, allow_local=False) is None:
        return None
    from flowgate.ai.source.auth_outbound import readable_projects
    found = [ref for ref in card_numbers.resolve(text, allowed_projects=readable_projects(auth), allow_bare=False)
             if ref.get("doc_id")]
    return found[0] if len(found) == 1 else {}
