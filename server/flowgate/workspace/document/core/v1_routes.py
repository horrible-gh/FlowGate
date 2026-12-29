"""Single-document retrieval endpoints.

GET /api/v1/document/{id}
GET /api/v1/document/{id}/path
GET /api/v1/document/{project}/branches/{branch}/{module}/{group}/{doc}  ← T247 path-style
"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from flowgate.infra.db.resilience import unavailable
from flowgate.workspace.document.repository import documents as db_docs
from flowgate.account.identity.rbac.permission import has_permission
from flowgate.workspace.question.q import get_answers_for_document
# Moved names are re-exported here: callers import them from this module.
from flowgate.workspace.document.core.v1_routes_shared import (  # noqa: F401
    _ATTACHMENT_KIND_FORBIDDEN, _LEGACY_DOC_CODE_RE, _LEGACY_DOC_ID_RE, _LEGACY_GROUP_ID_RE,
    _LEGACY_GROUP_SEQ_RE, _LEGACY_PROJECT_RE, _attachment_briefs, _attachment_read_kind,
    _compose_group_doc_ids, _content_state, _document_filename, _download_available, _fail, _fail_with,
    _file_content, _load_reviews, _load_test_runs, _parse_rejection_history, _resolve_live_content,
    _shape_review, _uses_live_conversation_content, _validate_document_read_scope, _validate_document_scope,
    _validate_outbound_doc_id, _validate_outbound_project_id, can_read_project, chat_edge_refusal, is_chat_token,
    verify_bearer,
)
from flowgate.workspace.document.core.v1_routes_reads import (  # noqa: F401
    _RELATIONS_REFERENCED_BY_MAX, _WORKFLOW_UNDECIDED, _candidate_slots, _doc_brief, _doc_seq,
    _document_card, _document_text, _load_for_query, _relations_workflow, _resolve_display_id,
    _workflow_item_brief, download_document, get_document, get_document_meta, get_document_outline,
    get_document_relations, get_document_section,
)
from flowgate.workspace.document.core.v1_routes_reads import router as _reads_router
from flowgate.delivery.gate.flow_uploads import FlowUploadRoute, of_flow
from flowgate.shared import ai_run_ports
import LogAssist.log as logger

router = APIRouter(prefix="/api/v1", tags=["OutboundDocument"], route_class=FlowUploadRoute)


# Branch-segment drift is handled by storage.paths.resolve_storage_path().


@router.get("/document")
def get_document_rpc(doc_id: str = Query(...), request: Request = None):
    return get_document(request, doc_id)


@router.get("/document/path")
def get_document_path_rpc(doc_id: str = Query(...), request: Request = None):
    return get_document_path(request, doc_id)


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
    refused = chat_edge_refusal(auth)
    if refused is not None:
        return refused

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

    ai_run_ports.chat_edge_source_changed(auth)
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



# The reads in v1_routes_reads come after every route above, as they did when they lived here.
router.include_router(_reads_router)
