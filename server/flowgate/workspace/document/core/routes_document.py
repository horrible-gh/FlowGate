"""Single-document routes: read, content, save, regenerate, root type, workflow, update, delete, transition and document types.

Moved out of ``routes.py`` unchanged; ``routes.py`` re-exports every name.
"""
from __future__ import annotations

import json as _json
from typing import Optional
from fastapi import Body, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import JSONResponse
from flowgate.account.identity.auth.middleware import get_current_user
from flowgate.workspace.document import attachments
from flowgate.workspace.document.core import service as document_service
from flowgate.workspace.document.core import document_types
from flowgate.workspace.document.core.routes_common import _graph_contact
from flowgate.workspace.document.core.roots import live as live_root
from flowgate.workspace.document.core.roots.conversion_errors import ConversionRefused
from flowgate.workspace.document.core.constants import (
    WORK_PLAN_TYPE,
)
from flowgate.workspace.conversation.turns import markdown as conversation_markdown_service
from flowgate.workspace.conversation.turns import query as conversation_query_service
from flowgate.infra.storage import paths as storage_paths
from flowgate.shared import locale as request_locale
from flowgate.account.identity.rbac.access import require_target_permission as require_permission

from flowgate.workspace.document.core.routes_common import (
    CONVERSATION_TYPE_CODES, WORKFLOW_ROOT_TYPES, _reject_if_group_disposed, _reject_if_group_ai_running,
    _reject_if_revert_pending, router, _BodyUnavailable, _document_file_path, _log,
)
from flowgate.workspace.document.core.routes_models import (
    DocumentUpdate, DocumentContentUpdate, RootTypeConvert, RegenerateRequest, TransitionRequest,
    DocumentTypeCreate, WorkflowUpdate,
)
from flowgate.workspace.document.core.routes_workflow_parse import _parse_doc_workflow
from flowgate.workspace.document.core.routes_document_support import (
    _attachment_permission_refusal, _load_ai_reviews, _load_group_test_run, _load_test_runs,
    _scope_fallback_body, _conversation_compat_block, stage_body_save, _run_body_save_guard, _save_target,
    _save_write_checks, _recovery_refused_response,
)


@router.post("/attachments", status_code=201)
async def upload_attachment_rpc(
    request: Request,
    doc_id: str = Form(...),
    file: UploadFile = File(...),
    current_user: dict = Depends(get_current_user),
):
    """Attach a file to a document (RPC style — form field doc_id).

    Compatibility wrapper for the existing header upload modal.

    * The RPC wraps its single file in a list and calls the same upload service as
      the REST route, avoiding route-to-route coupling.
    * The response `path` is storage-relative, never an absolute filesystem path. The response body keeps its flat single-object shape so the modal's
      existing success handling is untouched, and the `Deprecation` / `Link` headers point
      new callers at the canonical URL.
    """
    refusal = await _attachment_permission_refusal(doc_id, current_user, "project.document.update")
    if refusal is not None:
        return refusal
    try:
        data = await attachments.upload_attachments(
            doc_id, [file], current_user, request.headers.get("content-length")
        )
    except attachments.AttachmentError as exc:
        return exc.response()
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        return attachments.unexpected(exc, operation="route:upload_rpc", doc_id=doc_id).response()

    items = data.get("attachments") or []
    return JSONResponse(
        status_code=201,
        content={"data": items[0] if items else {}},
        headers={
            "Deprecation": "true",
            "Link": f'</api/v1/documents/{doc_id}/attachments>; rel="successor-version"',
        },
    )


@router.get("/{doc_id}")
@require_permission("project.document.read")
def get_document(
    doc_id: str,
    include: Optional[str] = Query(None),
    current_user: dict = Depends(get_current_user),
) -> dict:
    """Fetch a single document.

    For root conversion, ``converted_from`` / ``converted_to`` / ``converted_predecessors`` / ``live_root_doc_id``
    are added, and with ``include=root_conversion`` the R↔B conversion judgement for the other root type (a pure
    read). Without the query the judgement is not computed.
    """
    doc = document_service.get_document(doc_id)
    if doc is None:
        raise HTTPException(status_code=404, detail=f"Document not found: {doc_id}")
    out = _parse_doc_workflow(doc)
    from flowgate.workspace.document.core.roots import conversion as _root_conversion

    out.update(_root_conversion.document_conversion_items(doc))
    if "root_conversion" in {part.strip() for part in (include or "").split(",")}:
        try:
            out["root_conversion"] = _root_conversion.preview_root_conversion(doc)
        except Exception:  # noqa: BLE001 — no guessed judgement: the screen falls back to the server's answer
            _log.warning("root conversion preview failed: %s", doc_id, exc_info=True)
            out["root_conversion"] = None
    try:
        out["download_available"] = bool(doc.get("file_path")) and _document_file_path(doc).is_file()
    except (HTTPException, OSError, ValueError):
        out["download_available"] = False
    # AI review results (document_reviews child records), variant C: latest review plus full history.
    out["ai_review"], out["ai_review_history"] = _load_ai_reviews(doc_id)
    out["test_run"], out["test_run_history"] = _load_test_runs(doc_id)
    # Group-scoped, NOT document-scoped: every document of the group gets the same answer,
    # so the action bar of a sibling tab can lock itself while a run is in flight elsewhere.
    out["group_test_run"] = _load_group_test_run(doc)
    # the test controls need the TS contract before any result exists (a
    # specification TS is never run by the server, so its [run] button must not appear), and
    # the TSR action bar needs the server-computed gate (a report that did not pass the gate
    # cannot be approved). Both are display-only extras: a failure omits them.
    try:
        type_code = str(doc.get("type_code") or "").upper()
        if type_code in ("TS", "TSR"):
            from flowgate.delivery.verify.runs import service as _test_run_service

            if type_code == "TS":
                out["test_contract_version"] = _test_run_service.ts_contract_version(doc)
            else:
                out["test_gate"] = _test_run_service.tsr_gate_state(doc, memo=True)
    except Exception:  # noqa: BLE001 — display-only extras must not break document lookup
        pass
    # TR work-scope check result. It lives in meta, but is unfolded here so the
    # screen never parses the meta string itself. With no stored verdict, if
    # the type is checked and the body has a changed-files section, an unevaluated verdict
    # carrying only the declared list read from the body is shipped instead — to remove the
    # symptom where the sidebar's work-scope card vanished entirely on a document submitted
    # before its type became checked (say). With neither, the key is omitted as before.
    try:
        from flowgate.delivery.report.commit import scope as _tr_scope

        verdict = _tr_scope.verdict_from_meta(doc.get("meta"))
        if verdict is None:
            verdict = _tr_scope.unevaluated_verdict(
                doc.get("type_code"), _scope_fallback_body(doc), doc.get("meta")
            )
        if verdict is not None:
            out["tr_scope"] = verdict
    except Exception:  # noqa: BLE001 — display-only extras must not break document lookup
        pass
    return out


@router.get("/{doc_id}/content")
@require_permission("project.document.read")
def get_document_content(
    doc_id: str,
    current_user: dict = Depends(get_current_user),
) -> dict:
    """Return the content of the Markdown file linked to the document.

    A CH document degrades to a compatibility mode: once
    migrated, ``content`` is the deterministic render of its current turns (not the
    file, which stops changing the moment migration completes), and the response
    carries a ``conversation`` summary block plus ``projection: true`` so a screen or
    an old bookmark can tell this string is not an editable file body. A LEGACY
    (migration ``failed``) conversation keeps returning its file verbatim, same as
    before, with ``projection: false``. Every other document type's shape is
    unchanged — this endpoint serves all of them.
    """
    doc = document_service.get_document(doc_id)
    if doc is None:
        raise HTTPException(status_code=404, detail=f"Document not found: {doc_id}")

    if (doc.get("type_code") or "").upper() in CONVERSATION_TYPE_CODES:
        state = conversation_query_service._ensure_readable_rows(doc_id)
        if state == "failed":
            file_path = _document_file_path(doc)
            content = file_path.read_text(encoding="utf-8") if file_path.is_file() else ""
            return {
                "content": content,
                "projection": False,
                "conversation": _conversation_compat_block(doc_id, False),
            }
        rendered = conversation_markdown_service.render_markdown(doc_id)
        return {
            "content": rendered["content"],
            "projection": True,
            "conversation": _conversation_compat_block(doc_id, True),
        }

    from flowgate.infra.storage.body import file_body_read_state

    state, content = file_body_read_state(doc)
    if state != "readable":
        return _BodyUnavailable(state).response()
    return {"content": content}


@router.patch("/{doc_id}/content")
@require_permission("project.document.update")
def update_document_content(
    doc_id: str,
    body: DocumentContentUpdate,
    current_user: dict = Depends(get_current_user),
    request: Request = None,
) -> dict:
    """Save a person's edits to the Markdown file linked to the document.

    This route and its RPC alias edit an existing document; they are not submission
    boundaries. Submission-completeness checks remain in inbox new/edit.
    A root succeeded by an R↔B conversion is read-only history: the flat 409 ``root_superseded`` names its live root.
    """
    doc = document_service.get_document(doc_id)
    if doc is None:
        raise HTTPException(status_code=404, detail=f"Document not found: {doc_id}")
    try:
        _save_write_checks(doc)
    except ConversionRefused as refused:
        return refused.response()

    def save():
        fresh = document_service.get_document(doc_id)
        if fresh is None:
            raise HTTPException(status_code=404, detail=f"Document not found: {doc_id}")
        _save_write_checks(fresh)
        target = _save_target(fresh)
        existed = target.is_file()
        relative = storage_paths.to_storage_relative(target, fresh.get("project_id"))
        data = body.content.encode("utf-8")
        from flowgate.infra.storage.files import overwrite_file, write_new_file

        def write_file() -> None:
            if existed:
                overwrite_file(target, data)
            else:
                write_new_file(target, data)

        updated = stage_body_save(fresh, relative=relative, size=len(data), actor_user_id=current_user["user_id"],
                                  source="console_save", write_file=write_file, after_guard=contacts)
        return {"data": updated, "content": body.content}

    contacts: list = []
    try:
        saved = _run_body_save_guard(doc, save)
    except (_BodyUnavailable, ConversionRefused) as exc:
        return exc.response()
    for contact in contacts:                       # the save's committed contacts, its Flow guard left
        contact()
    return saved


@router.post("/{doc_id}/regenerate")
@require_permission("project.document.update")
def regenerate_document_file(
    doc_id: str,
    current_user: dict = Depends(get_current_user),
    body: Optional[RegenerateRequest] = Body(None),
):
    """Recover the body of a document whose file cannot be read.

    This is a *recovery* operation, not a content edit, so it deliberately does NOT
    apply the editable/final-approval gate — a missing file must be
    recoverable regardless of workflow state. An existing file
    is never clobbered: a readable body answers 409 ``file_exists``, and a file another row
    uses answers 409 ``target_in_use``.

    0064 T-B1d: the method is the body diagnosis's (``body_recovery.diagnose_doc``): relink the
    other root number's file or the standard location's file, the newest revision backup, the
    card document's empty draft, else the metadata stub. Inside the document's guard the checks,
    the body state and the diagnosis are taken again; ``expected_method`` (optional) that no longer
    matches refuses with ``diagnosis_changed``. ``restored_from``, ``body_lost`` and ``content`` keep
    their meaning; ``method``, ``body_loss`` and the file paths are added.
    """
    from flowgate.workspace.document.core import body_recovery

    expected = body.expected_method if isinstance(body, RegenerateRequest) else None
    if expected is not None and expected not in body_recovery.METHODS:
        raise HTTPException(status_code=422, detail=body_recovery.UNKNOWN_METHOD)
    try:
        return body_recovery.recover_one(doc_id, expected, current_user["user_id"])
    except body_recovery.RecoveryRefused as refused:
        return _recovery_refused_response(refused)


@router.patch("/{doc_id}/root-type")
@require_permission("project.document.update")
def convert_root_type(
    doc_id: str,
    body: RootTypeConvert,
    request: Request,
    current_user: dict = Depends(get_current_user),
) -> dict:
    """Convert a workflow root document between R (requirement) and B (bug).

    The type code is part of the document identity
    (doc_id, filename, inbound references), so a plain field update cannot flip it.
    This is allowed on a root before the v0.1 workflow decision is taken and on the root of a
    Flow a Graph owns, and rewrites the identity atomically. Rejections: 404 (missing), 422 (not a
    root / invalid target), 409 (decision already taken, target id collision or work going on).

    The conversion runs through the engine
    router's v0.1 contact. The root of a Graph Flow always converts by succession: its root binding
    and current run follow the new document, no revision or draft is rewritten, and work going on in the Flow
    refuses it (409 ``flow_ai_running`` / ``flow_test_running`` / ``flow_merging`` / ``flow_question_open``). Another
    root document of such a Flow is not its start card's and is refused (409 ``root_not_start_card``).
    A Flow claimed by both engines is refused with the v0.1 flat 409 (``flow_ownership_conflict``)
    before anything is rewritten. An unassigned Flow converts inside the Flow guard, unless its root has an
    unanswered question (409 ``flow_question_open``); a document without a group converts exactly as before.
    In that guard a Designer card line holding the root follows the new id.
    ``root_conversion.execute_root_conversion`` is the
    one entry point. Inside the guard it judges again, stages the new body file next to the original,
    moves the attachment rows and files, the card lines and the draft cards, and removes the old files
    only after the commit. The response adds ``conversion``; new refusals answer with a flat 409.
    The ``x-canvas-client-id`` header (invalid values are ignored, never refused) becomes the
    Canvas event's ``origin_client_id`` so the requesting tab reads its Canvas once for the answer and the event.
    """
    from flowgate.workspace.document.core.roots import conversion as root_conversion

    doc = document_service.get_document(doc_id)
    if doc is None:
        raise HTTPException(status_code=404, detail=f"Document not found: {doc_id}")
    _reject_if_group_disposed(doc)
    _reject_if_group_ai_running(doc)
    actor = current_user["user_id"]
    client_id = request.headers.get("x-canvas-client-id") if request is not None else None
    try:
        result = _graph_contact.guarded_root_conversion(
            doc, lambda: root_conversion.execute_root_conversion(doc_id, body.new_type, actor), actor,
            origin_client_id=client_id)
    except root_conversion.ConversionRefused as refused:
        return refused.response()
    if isinstance(result, JSONResponse):
        return result
    return result



@router.patch("/{doc_id}/workflow")
@require_permission("project.document.update")
def update_document_workflow(
    doc_id: str,
    body: WorkflowUpdate,
    current_user: dict = Depends(get_current_user),
) -> dict:
    """Save finalized workflow steps for R/B workflow-root documents."""
    doc = document_service.get_document(doc_id)
    if doc is None:
        raise HTTPException(status_code=404, detail=f"Document not found: {doc_id}")
    _reject_if_group_disposed(doc)
    _reject_if_group_ai_running(doc)
    _reject_if_revert_pending(doc)
    if doc.get("type_code") not in WORKFLOW_ROOT_TYPES:
        raise HTTPException(status_code=400, detail="Only R/B workflow roots can have workflows configured.")

    steps_json = _json.dumps(body.workflow_steps) if body.workflow_steps is not None else None
    updated = document_service.update_document(
        doc_id,
        {"workflow_steps": steps_json},
        actor_user_id=current_user["user_id"],
    )
    return _parse_doc_workflow(updated)


@router.patch("/{doc_id}")
@require_permission("project.document.update")
def update_document(
    doc_id: str,
    body: DocumentUpdate,
    current_user: dict = Depends(get_current_user),
) -> dict:
    """Update document fields (excluding status changes).

    A root succeeded by an R↔B conversion keeps its fields too: ``meta`` holds the mark every other write is
    refused by. A root is judged and written in one document guard, so a conversion never commits in between.
    """
    doc = document_service.get_document(doc_id)
    if doc is None:
        raise HTTPException(status_code=404, detail=f"Document not found: {doc_id}")
    from flowgate.delivery.report.tr2 import retirement
    if retirement.is_retired_report(doc):
        # An existing TR2 is read-only (this route and its RPC alias).
        raise retirement.http_exception("document_update")
    _reject_if_group_disposed(doc)
    _reject_if_group_ai_running(doc)
    updates = {k: v for k, v in body.model_dump().items() if v is not None}
    if not updates:
        raise HTTPException(status_code=422, detail="No fields to update.")

    def save():
        refusal = live_root.converted_root_refusal(document_service.get_document(doc_id))
        if refusal is not None:
            raise ConversionRefused(refusal["error"], body=refusal)
        return document_service.update_document(doc_id, updates, actor_user_id=current_user["user_id"])

    if not live_root.is_root_type(doc):
        return save()
    try:
        return _run_body_save_guard(doc, save)
    except ConversionRefused as refused:
        return refused.response()


@router.delete("/{doc_id}", status_code=204, response_model=None)
@require_permission("project.document.delete")
def delete_document(
    doc_id: str,
    current_user: dict = Depends(get_current_user),
) -> None:
    """Delete a document."""
    doc = document_service.get_document(doc_id)
    if doc is None:
        raise HTTPException(status_code=404, detail=f"Document not found: {doc_id}")
    from flowgate.delivery.report.tr2 import retirement
    if retirement.is_retired_report(doc):
        # An existing TR2 is kept read-only (the service refuses it as well).
        raise retirement.http_exception("document_delete")
    _reject_if_group_disposed(doc)
    _reject_if_group_ai_running(doc)
    if str(doc.get("type_code") or "").upper() == WORK_PLAN_TYPE:
        from flowgate.flow.workplan.plan import attachment as wp_attach

        try:
            wp_attach.cleanup_unreferenced(doc, None, strict=True)
        except wp_attach.AttachmentError as exc:
            raise HTTPException(
                status_code=exc.status_code,
                detail={
                    "code": exc.code,
                    "message": exc.message,
                    **exc.details,
                },
            ) from exc
    document_service.delete_document(doc_id, actor_user_id=current_user["user_id"])


@router.post("/{doc_id}/transitions")
@require_permission("project.document.update")
def transition_document(
    doc_id: str,
    body: TransitionRequest,
    current_user: dict = Depends(get_current_user),
) -> dict:
    """Perform document state transition (CAS pattern)."""
    doc = document_service.get_document(doc_id)
    if doc is None:
        raise HTTPException(status_code=404, detail=f"Document not found: {doc_id}")
    from flowgate.delivery.report.tr2 import retirement
    if retirement.is_retired_report(doc):
        # An existing TR2 is read-only (this route and its RPC alias).
        raise retirement.http_exception("document_transition")
    _reject_if_group_disposed(doc)
    _reject_if_group_ai_running(doc)
    return document_service.transition_state(
        doc_id=doc_id,
        to_state=body.to_state,
        actor_user_id=current_user["user_id"],
        reason=body.reason,
    )


# ── Document type endpoints ──────────────────────────────────────────────────────

@router.get("/types/list")
@require_permission("project.document.read")
def list_document_types(
    project_id: Optional[str] = Query(None),
    series: Optional[str] = Query(None),
    current_user: dict = Depends(get_current_user),
) -> list[dict]:
    """List document types."""
    return document_types.list_types(project_id=project_id, series=series, locale=request_locale.current_locale())


@router.post("/types", status_code=201)
@require_permission("project.document_type.manage")
def create_document_type(
    body: DocumentTypeCreate,
    current_user: dict = Depends(get_current_user),
) -> dict:
    """Add a custom document type for a specific project."""
    return document_types.extend_type(body.model_dump())


@router.delete("/types/{type_id}", status_code=204, response_model=None)
@require_permission("project.document_type.manage")
def delete_document_type(
    type_id: int,
    current_user: dict = Depends(get_current_user),
) -> None:
    """Delete a document type (system types cannot be deleted)."""
    document_types.delete_type(type_id)
