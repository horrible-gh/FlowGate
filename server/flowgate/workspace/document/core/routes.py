"""Document REST API router (aligned with D009 r3 / D017 r1).

Endpoints:
  POST   /documents                       Create document
  GET    /documents                       List documents
  GET    /documents/{doc_id}              Get single document
  PATCH  /documents/{doc_id}              Update document fields
  DELETE /documents/{doc_id}              Delete document
  POST   /documents/{doc_id}/transitions  State transition
  POST   /documents/related               Create related document (T180)

RBAC: assumes rbac.decorators.require_permission.
      When not implemented, stub as no-op decorator (noted in TR).
"""
from __future__ import annotations
from flowgate.workspace.document.core.routes_common import document_write_ports

import json as _json
import logging as _logging
import re as _re
from pathlib import Path
from typing import Any, Literal, Optional

from fastapi import APIRouter, Body, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from flowgate.infra import db
from flowgate.account.identity.auth.middleware import get_current_user
from flowgate.workspace.conversation.repository import conversation_turns as conv_turn_store
from flowgate.workspace.conversation.repository import mention_copies as db_mention_copies
from flowgate.workspace.document import attachments
from flowgate.workspace.document.core import service as document_service
from flowgate.workspace.document.core import document_types
from flowgate.workspace.project.templates import service as template_service
from flowgate.workspace.document.core import url_import as url_import_service
from flowgate.workspace.document.core.roots import live as _live_root
from flowgate.workspace.document.core.type_code import doc_code_seq_text
from flowgate.workspace.document.core.routes_common import _graph_contact
from flowgate.workspace.document.core.constants import (
    AUTO_COMPLETE_TYPES,
    INSTRUCTION_AUTO_TYPES,
    WORK_PLAN_TYPE,
    is_server_assembled_type,
)
from flowgate.workspace.project.numbering import service as numbering_service
from flowgate.workspace.conversation.turns import markdown as conversation_markdown_service
from flowgate.workspace.conversation.turns import query as conversation_query_service
from flowgate.workspace.conversation.turns import turn as conversation_turn_service
from flowgate.infra.storage import paths as storage_paths
from flowgate.shared import locale as request_locale
from flowgate.infra.storage.paths import get_storage_root

_log = _logging.getLogger(__name__)

# Checks each call against the target's stored project (rbac.access.can).
from flowgate.account.identity.rbac.access import require_target_permission as require_permission

from flowgate.workspace.document.core.routes_common import (
    CONVERSATION_TYPE_CODES, WORKFLOW_ROOT_TYPES, _reject_if_group_archived, _reject_if_group_disposed,
    _reject_if_group_ai_running, _reject_if_revert_pending, _get_project_branch, router,
    _PARENT_CLOSE_TYPE_CODES, _GROUP_DOC_SCAN_LIMIT, _try_close_parent_on_child_created, _is_relative_to,
    _BodyUnavailable, _document_file_path, _short_doc_code, _regenerate_target_path, _latest_revision_body,
    _broadcast_document_refresh,
)

from flowgate.workspace.document.core.routes_models import (
    DocumentCreate, DocumentUpdate, DocumentContentUpdate, DocumentUrlImportRequest, RootTypeConvert,
    RegenerateRequest, BodyRecoverySelection, BodyRecoveryRequest, TransitionRequest, DocumentTypeCreate,
    RelatedDocCreate, NextEmptyQuestionIn, NextEmptyDocumentCreate, NextApprovedDocumentCreate,
    WorkflowUpdate, DocumentContentUpdateRpc, WorkflowUpdateRpc, DocumentUpdateRpc, DocumentDeleteRpc,
    TransitionRequestRpc, MentionCopyRecordRpc, _GroupDocRef, _ReopenBody, _RestoreBody,
)

from flowgate.workspace.document.core.routes_workflow_parse import _parse_doc_workflow

from flowgate.workspace.document.core.routes_create_support import (
    _RELATED_ALLOWED_TYPES, _slugify_title, _short_group_code, _next_workflow_type,
    _build_next_empty_content, _AUTO_APPROVED_TITLE, _AUTO_APPROVED_BODY, _auto_approved_title,
    _auto_approved_body, _canonical_doc_module, _tr2_error_response,
    _create_next_empty_document_for_auto_draft,
)

from flowgate.workspace.document.core.routes_next_approved import (
    NextApprovedError, WORK_PLAN_INSTRUCTION_CONTENT_SOURCE, WORK_PLAN_STEP_NOTE_CONTENT_SOURCE,
    WORK_PLAN_LEGACY_CONTENT_SOURCE, _work_plan_instruction_document, _work_plan_instruction_body,
    _work_plan_step_note, _work_plan_step_note_body, _work_plan_instruction_descriptor,
    _build_work_plan_instruction_content, _materialized_document_matches, _CONTENT_SOURCE_LINE_RE,
    _document_content_source, materialize_work_plan_instruction, create_next_approved_core,
    _WORK_PLAN_INSTRUCTION_EXTRA_HEADING, _LEADING_FRONTMATTER_RE, _shared_instruction_body,
    _shared_instruction_document,
)

from flowgate.workspace.document.core.routes_document_support import (
    _attachment_permission_refusal, _shape_review, _load_ai_reviews, _load_group_test_run, _load_test_runs,
    _scope_fallback_body, _conversation_compat_block, stage_body_save, _stage_body_save,
    _run_body_save_guard, _save_target, _save_write_checks, _recovery_refused_response, _refuse_test_card_ts,
)


# ── Document endpoints ──────────────────────────────────────────────────────────

@router.post("", status_code=201)
@require_permission("project.document.create")
def create_document(
    body: DocumentCreate,
    current_user: dict = Depends(get_current_user),
) -> dict:
    """Create a document."""
    import logging as _logging
    data = body.model_dump()
    if str(data.get("type_code") or "").upper() == WORK_PLAN_TYPE:
        raise HTTPException(status_code=410, detail={"code": "work_plan_retired"})
    from flowgate.delivery.report.tr2 import retirement
    if retirement.is_retired_type(data.get("type_code")):
        # A new T2 instruction (or TR2 proposal) would open a TR2 apply proposal.
        raise retirement.http_exception("document_create")
    _reject_if_group_archived(data)
    _reject_if_group_ai_running(data)
    if str(data.get("type_code") or "").upper() == "TR2":
        raise HTTPException(
            status_code=409,
            detail="Create TR2 through the canonical proposal submission.",
        )
    if not data.get("owner_id"):
        data["owner_id"] = current_user["user_id"]

    # Auto-create a .md file when no file_path is given but group_id is available
    if not data.get("file_path") and data.get("group_id"):
        doc_code = f"{data['type_code']}{data['seq']:03d}"
        slug = _slugify_title(data["title"])
        doc_file_path = storage_paths.document_path(
            project_id=data["project_id"],
            group_code=data["group_id"],
            doc_code=doc_code,
            filename=f"{slug}.md",
            subgroup_code=data.get("sub_group_id") or None,
            module=data.get("module", "none"),
            branch=_get_project_branch(data["project_id"]),
        )
        md_content = (
            f"---\n"
            f"title: {data['title']}\n"
            f"type: {data['type_code']}\n"
            f"doc_id: {data['doc_id']}\n"
            f"---\n\n"
        )
        try:
            doc_file_path.parent.mkdir(parents=True, exist_ok=True)
            document_write_ports.write_gate("paths", [doc_file_path], lambda: doc_file_path.write_text(md_content, encoding="utf-8"))
            data["file_path"] = storage_paths.to_storage_relative(
                doc_file_path, data["project_id"]
            )
        except Exception:
            _logging.getLogger(__name__).warning(
                "Failed to create document file: %s", doc_file_path, exc_info=True
            )

    doc = document_service.create_document(data, actor_user_id=current_user["user_id"])
    # T823: transition non-root docs to pending_review immediately.
    if data.get("type_code", "").upper() not in WORKFLOW_ROOT_TYPES:
        from flowgate.flow.workflow.pipeline.service import transition_document_review
        transition_document_review(
            doc_id=data["doc_id"],
            action="submit",
            actor_user_id=current_user["user_id"],
            user_permissions={"document.update"},
        )
        from flowgate.workspace.document.repository import documents as _db_docs
        refreshed = _db_docs.get_by_id(data["doc_id"])
        if refreshed is not None:
            doc = refreshed
    return doc


# Each route module is imported where its routes used to be defined in this file, so `router`
# keeps its registration order (a `/{doc_id}` route must not shadow a fixed path).
from flowgate.workspace.document.core.routes_create import (  # noqa: E402
    create_related_document, create_next_empty_document,
)


@router.get("/next-empty/preflight")
@require_permission("project.document.create")
def preflight_next_empty_document(
    prev_doc_id: str = Query(...),
    type_code: str = Query(...),
    current_user: dict = Depends(get_current_user),
) -> dict:
    """Would ``POST /next-empty`` for this type be refused for a reason a retry cannot fix?

    A git-off project with no ``src/<project_name>/branches/<branch>`` can never
    get a TR2, however often the user presses Create. The create dialog asks here when it
    opens, so the operator guidance shows up front instead of after a failed attempt.
    Read-only: a git-on group whose worktree is not ready yet answers ``ok`` because the
    create path provisions it itself; nothing is ensured or reserved here.
    """
    if (type_code or "").strip().upper() != "TR2":
        return {"ok": True}
    prev_doc = document_service.get_document(prev_doc_id)
    if prev_doc is None:
        raise HTTPException(status_code=404, detail=f"Previous document not found: {prev_doc_id}")
    from flowgate.delivery.report.tr2 import service as _tr2_pre
    from flowgate.delivery.report.tr2.errors import error_payload
    try:
        _tr2_pre.resolve_source_root(prev_doc.get("project_id"), prev_doc.get("group_id"))
    except _tr2_pre.Tr2ValidationError as exc:
        if exc.code == "tr2_git_unavailable":
            return {"ok": True, "provisioning": True}
        return {"ok": False, "error": error_payload(exc.code, details=exc.details)}
    return {"ok": True}


from flowgate.workspace.document.core.routes_workflow import (  # noqa: E402
    create_next_approved_document, open_final_approval, reopen_workflow, get_workflow_return_point,
    _content_fingerprint, _group_workflow_root_doc, _return_point_payload,
)


@router.post("/workflow/{doc_id}/return-point/cancel-commits")
@require_permission("project.document.update")
def retry_cancel_tr_commits(
    doc_id: str,
    current_user: dict = Depends(get_current_user),
) -> dict:
    """Re-run ONLY the TR commit cancel for this document's group.

    What the Retry button on the rewind result screen calls. The rewind itself is
    long committed, so this touches no document — it re-walks the return point's still
    un-approved steps and tries their commits again. Guarded by ``document.update``
    like reopen (this is the tail of a rewind, not a new approval), and behind the same
    disposed/AI-running gates so a retry cannot slip into a group those close.
    """
    from flowgate.workspace.document.repository import documents as _db_docs
    from flowgate.delivery.report.commit import commit as _tr_commit

    doc = _db_docs.get_by_id(doc_id)
    if doc is None:
        raise HTTPException(status_code=404, detail=f"Document not found: {doc_id}")
    _reject_if_group_disposed(doc)
    _reject_if_group_ai_running(doc)
    project_id = doc.get("project_id")
    group_id = doc.get("group_id")
    if not project_id or not group_id:
        raise HTTPException(status_code=400, detail="Document has no project/group")
    try:
        result = _tr_commit.cancel_retry(group_id)
    except Exception:
        # Same rule as the rewind: an unexpected failure here reports "nothing was
        # attempted", it does not turn a read-and-retry button into a 500.
        _log.warning("tr commit cancel retry failed for %s", group_id, exc_info=True)
        result = _tr_commit.empty_cancel_result()
    from flowgate.delivery.report.tr2.service import notify_group_history_changed
    notify_group_history_changed(group_id)
    return {"ok": True, "tr_commit_cancel": result}


@router.post("/workflow/{doc_id}/return-point/reapply-commits")
@require_permission("project.document.update")
def retry_reapply_tr_commits(
    doc_id: str,
    current_user: dict = Depends(get_current_user),
) -> dict:
    """Re-run ONLY the source restore for this document's group.

    The mirror of :func:`retry_cancel_tr_commits`, and deliberately its twin down to the
    guards: the same ``document.update`` permission, the same disposed / AI-running gates,
    and the same rule that an unexpected failure reports "nothing was attempted" instead of
    turning a retry button into a 500. Touches no document — the forward restore that
    re-approved them is long committed; this only puts the source back.
    """
    from flowgate.workspace.document.repository import documents as _db_docs
    from flowgate.delivery.report.commit import commit as _tr_commit

    doc = _db_docs.get_by_id(doc_id)
    if doc is None:
        raise HTTPException(status_code=404, detail=f"Document not found: {doc_id}")
    _reject_if_group_disposed(doc)
    _reject_if_group_ai_running(doc)
    _reject_if_revert_pending(doc)
    project_id = doc.get("project_id")
    group_id = doc.get("group_id")
    if not project_id or not group_id:
        raise HTTPException(status_code=400, detail="Document has no project/group")
    try:
        result = _tr_commit.reapply_retry(group_id)
    except Exception:
        _log.warning("tr commit reapply retry failed for %s", group_id, exc_info=True)
        result = _tr_commit.empty_restore_result()
    from flowgate.delivery.report.tr2.service import notify_group_history_changed
    notify_group_history_changed(group_id)
    return {"ok": True, "tr_commit_restore": result}


from flowgate.workspace.document.core.routes_restore import (  # noqa: E402
    EVT_TR_COMMIT_REAPPLY, _attach_tr_commit_restore, restore_workflow,
)


@router.get("")
@require_permission("project.document.read")
def list_documents(
    project_id: str = Query(...),
    module: Optional[str] = Query(None),
    group_id: Optional[str] = Query(None),
    type_code: Optional[str] = Query(None),
    status: Optional[str] = Query(None),
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    current_user: dict = Depends(get_current_user),
) -> list[dict]:
    """Fetch the list of documents."""
    return document_service.list_documents(
        project_id=project_id,
        module=module,
        group_id=group_id,
        type_code=type_code,
        status=status,
        limit=limit,
        offset=offset,
    )


@router.get("/detail")
@require_permission("project.document.read")
def get_document_rpc(
    doc_id: str = Query(...),
    current_user: dict = Depends(get_current_user),
) -> dict:
    """Fetch a single document (RPC style — query param)."""
    return get_document(doc_id, include=None, current_user=current_user)


@router.get("/content")
@require_permission("project.document.read")
def get_document_content_rpc(
    doc_id: str = Query(...),
    current_user: dict = Depends(get_current_user),
) -> dict:
    """Fetch document content (RPC style — query param)."""
    return get_document_content(doc_id, current_user)


@router.get("/body-diagnosis")
@require_permission("project.document.read")
def diagnose_document_bodies(
    group_id: Optional[str] = Query(None),
    project_id: Optional[str] = Query(None),
    current_user: dict = Depends(get_current_user),
) -> dict:
    """Read-only body diagnosis of a Flow or a project.

    Every unreadable document with its reason, the recommended recovery method and what recovering it may
    lose. Nothing is written: no row, no file, no ``id_counter``. A static path, so it is registered before
    ``/{doc_id}``.
    """
    from flowgate.workspace.document.core import body_recovery
    from flowgate.account.identity.rbac import access

    # The decorator above cannot see a project for an unknown group, so the scope
    # is resolved here with the same normalised IDs the diagnosis reads, and the
    # diagnosis runs only once that stored project passes the member check.
    group_id = access.normalize_id(group_id) or None
    project_id = access.normalize_id(project_id) or None
    if (group_id is None) != (project_id is None) and not access.is_admin(current_user):
        scope_project = access.project_of_group(group_id) if group_id is not None else project_id
        if scope_project is None:
            raise HTTPException(status_code=404, detail=f"Flow not found: {group_id}")
        access.require(current_user, scope_project, "project.document.read")
    return body_recovery.diagnose_scope(group_id=group_id, project_id=project_id)


@router.post("/body-recovery")
@require_permission("project.document.update")
def recover_document_bodies(
    body: BodyRecoveryRequest,
    current_user: dict = Depends(get_current_user),
):
    """Recover the selected documents one transaction each.

    Each document is judged exactly as ``regenerate`` judges it; a refusal or a failure is that document's
    result and the next one goes on. A well-formed request always answers 200.
    """
    from flowgate.workspace.document.core import body_recovery

    if not 1 <= len(body.selections) <= body_recovery.BULK_RECOVERY_MAX:
        return JSONResponse(status_code=422, content={
            "detail": body_recovery.SELECTION_COUNT_INVALID, "error": "selection_count_invalid"})
    if any(s.expected_method is not None and s.expected_method not in body_recovery.METHODS
           for s in body.selections):
        raise HTTPException(status_code=422, detail=body_recovery.UNKNOWN_METHOD)
    return body_recovery.recover_bulk([(s.doc_id, s.expected_method) for s in body.selections],
                                      current_user["user_id"])


@router.post("/mention-copy")
@require_permission("project.document.read")
def record_mention_copy(
    body: MentionCopyRecordRpc,
    current_user: dict = Depends(get_current_user),
) -> dict:
    """Record that the current user copied this document's mention block.

    Persists per-(user, doc) state so the header badge survives reloads/tabs/devices. A fresh
    copy overwrites the previous (UPSERT) — only the last copied mention is shown. Read-scope
    permission is sufficient: this records the caller's own state, not a document mutation.
    """
    row = db_mention_copies.upsert(current_user["user_id"], body.doc_id, body.mention_kind)
    return {"ok": True, "mention_kind": row["mention_kind"], "copied_at": row["copied_at"]}


@router.get("/mention-copy")
@require_permission("project.document.read")
def get_mention_copy(
    doc_id: str = Query(...),
    current_user: dict = Depends(get_current_user),
) -> dict:
    """Return the current user's last copied-mention state for a document (badge hydration).

    `copied: false` means the user has not copied this document's mention — the header renders
    no badge (absence means not copied).
    """
    row = db_mention_copies.get(current_user["user_id"], doc_id)
    if not row:
        return {"ok": True, "copied": False}
    return {
        "ok": True,
        "copied": True,
        "mention_kind": row["mention_kind"],
        "copied_at": row["copied_at"],
    }


@router.post("/import-url")
@require_permission("project.document.update")
def import_document_url(
    body: DocumentUrlImportRequest,
    current_user: dict = Depends(get_current_user),
) -> dict:
    doc = document_service.get_document(body.doc_id)
    if doc is None:
        raise HTTPException(status_code=404, detail=f"Document not found: {body.doc_id}")
    _reject_if_group_disposed(doc)
    _reject_if_group_ai_running(doc)
    _reject_if_revert_pending(doc)
    refusal = _live_root.converted_root_refusal(doc)
    if refusal is not None:
        return JSONResponse(status_code=409, content=refusal)
    final_approved = document_service.is_final_approved(doc)
    if not document_service.is_document_editable(doc, final_approved=final_approved):
        if final_approved:
            detail = "Modification not allowed after final approval."
        else:
            detail = f"Modification not allowed for status: {doc.get('status')}"
        raise HTTPException(status_code=422, detail=detail)
    try:
        data = url_import_service.fetch_text(body.url)
    except url_import_service.UrlImportError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail={"code": exc.code, "message": exc.message(request_locale.current_locale())},
        ) from exc
    return {"data": data}


@router.patch("/content")
@require_permission("project.document.update")
def update_document_content_rpc(
    body: DocumentContentUpdateRpc,
    current_user: dict = Depends(get_current_user),
    request: Request = None,
) -> dict:
    """Save document content (RPC style — body)."""
    return update_document_content(
        body.doc_id,
        DocumentContentUpdate(content=body.content),
        current_user,
        request,
    )


class TestBriefSaveBody(BaseModel):
    text: str = Field(max_length=20000)
    expected_content: str


@router.get("/{doc_id}/test-brief")
@require_permission("project.document.read")
def get_test_brief(doc_id: str, current_user: dict = Depends(get_current_user)) -> dict:
    from flowgate.delivery.verify.runs import service as test_run_service
    from flowgate.delivery.verify.runs import spec as test_spec_service
    doc = document_service.get_document(doc_id)
    if doc is None:
        raise HTTPException(status_code=404, detail="Document not found")
    if str(doc.get("type_code") or "").upper() != "TS":
        raise HTTPException(status_code=422, detail={"error": "not_ts"})
    content = test_run_service._read_doc_content_or_empty(doc)
    return {"text": test_spec_service.brief_parts(content)[1], "content": content}


@router.put("/{doc_id}/test-brief")
@require_permission("project.document.update")
def save_test_brief(doc_id: str, body: TestBriefSaveBody,
                    current_user: dict = Depends(get_current_user), request: Request = None) -> dict:
    from flowgate.delivery.verify.runs import spec as test_spec_service
    doc = document_service.get_document(doc_id)
    if doc is None:
        raise HTTPException(status_code=404, detail="Document not found")
    _refuse_test_card_ts(doc)   # a test card's TS: the scenario API's places, before the card document gate
    from flowgate.flow.graph.ports.card_document_ports import write_gate
    write_gate("none", doc)
    current = get_test_brief(doc_id, current_user)
    if current["content"] != body.expected_content:
        raise HTTPException(status_code=409, detail={"error": "content_conflict"})
    content = test_spec_service.replace_brief(current["content"], body.text)
    saved = update_document_content(doc_id, DocumentContentUpdate(content=content), current_user, request)
    if isinstance(saved, JSONResponse):
        return saved
    return {**saved, "text": test_spec_service.brief_parts(content)[1], "content": content}


class TestSpecSaveBody(BaseModel):
    """Structured TS editor payload. ``cases`` items use the canonical keys of
    test_spec_service.SPEC_FIELDS plus case_id/title."""

    cases: list[dict] = Field(default_factory=list)
    title: Optional[str] = None
    intro: Optional[str] = None
    locale: Optional[str] = None


@router.get("/{doc_id}/test-document")
@require_permission("project.document.read")
def get_test_document(
    doc_id: str,
    current_user: dict = Depends(get_current_user),
) -> dict:
    """Structured TS specification / TSR test report for the document body.

    ``contract_version`` 1 (or a TSR assembled from a legacy run) tells the client to keep
    rendering the Markdown body; 2 carries the parsed cases / the report record.
    """
    doc = document_service.get_document(doc_id)
    if doc is None:
        raise HTTPException(status_code=404, detail=f"Document not found: {doc_id}")
    from flowgate.delivery.verify.runs import service as _test_run_service
    from flowgate.delivery.verify.runs import spec as _test_spec_service

    out = _test_run_service.describe_test_document(doc)
    if out.get("kind") == "TS" and out.get("contract_version") == _test_spec_service.CONTRACT_LEGACY:
        # An empty/new TS may START as a specification; a TS that already carries legacy
        # executable cases is never re-interpreted.
        try:
            _test_run_service.parse_test_cases(_test_run_service._read_doc_content_or_empty(doc))
            out["can_start_spec"] = False
        except _test_run_service.TestCaseParseError:
            out["can_start_spec"] = True
    return {"ok": True, **out}


@router.put("/{doc_id}/test-spec")
@require_permission("project.document.update")
def save_test_spec(
    doc_id: str,
    body: TestSpecSaveBody,
    current_user: dict = Depends(get_current_user),
    request: Request = None,
) -> dict:
    """Save the structured TS editor through the ordinary content save.

    The canonical document body stays Markdown: the cases are rendered into the
    specification grammar, the existing frontmatter is kept with ``test_contract_version:
    2`` asserted, and the result is written by ``update_document_content`` — so revision,
    review, audit and export keep working on the same file as before. Invalid cases are
    refused with every validation error at once (422), nothing is written.
    """
    doc = document_service.get_document(doc_id)
    if doc is None:
        raise HTTPException(status_code=404, detail=f"Document not found: {doc_id}")
    # a test card's cases are registered through the scenario API, never written into the TS body: refused with the
    # scenario API's places after the route's permission and before the card document gate (which would answer a
    # bare ``card_document_edit_required`` for a card's document)
    _refuse_test_card_ts(doc)
    from flowgate.flow.graph.ports.card_document_ports import write_gate
    write_gate("none", doc)
    if str(doc.get("type_code") or "").upper() != "TS":
        raise HTTPException(status_code=422, detail={"error": "not_ts", "doc_id": doc_id})
    from flowgate.delivery.verify.runs import service as _test_run_service
    from flowgate.delivery.verify.runs import spec as _test_spec_service

    current = _test_run_service._read_doc_content_or_empty(doc)
    contract = _test_spec_service.detect_contract_version(current)
    if contract == _test_spec_service.CONTRACT_LEGACY:
        try:
            _test_run_service.parse_test_cases(current)
            raise HTTPException(status_code=409, detail={
                "error": "legacy_executable_ts",
                "message": "This TS holds legacy executable cases; it is not re-interpreted "
                           "as a specification.",
            })
        except _test_run_service.TestCaseParseError:
            pass
    cases, errors = _test_spec_service.validate_cases_payload(body.cases)
    if not errors:
        errors = _test_spec_service.unrunnable_case_errors(
            cases, _test_spec_service.parse_spec(current)["cases"])
    if errors:
        raise HTTPException(status_code=422, detail={
            "error": "invalid_spec", "errors": errors,
            "message": "; ".join(err["message"] for err in errors[:10]),
        })
    _fields, block, _body = _test_spec_service.split_frontmatter(current)
    locale = body.locale if body.locale in ("ko", "en", "ja") else "ko"
    if body.locale is None:
        # Structured callers need not know the document's language. Match the same
        # first recognized H2 that the specification parser reads.
        headings = dict(zip(_test_spec_service.SPEC_SECTION_NAMES, ("ko", "en", "ja")))
        for line in _body.splitlines():
            heading = line.strip()
            if heading.startswith("## ") and heading[3:] in headings:
                locale = headings[heading[3:]]
                break
    content = _test_spec_service.replace_spec_cases(
        current, cases, title=(body.title or doc.get("title") or doc_id).strip(), locale=locale,
    )
    if body.intro is not None:
        content = _test_spec_service.replace_brief(content, body.intro)
    saved = update_document_content(
        doc_id, DocumentContentUpdate(content=content), current_user, request
    )
    if isinstance(saved, JSONResponse):
        return saved
    return {**saved, "ok": True, "cases": cases}


@router.patch("/workflow")
@require_permission("project.document.update")
def update_document_workflow_rpc(
    body: WorkflowUpdateRpc,
    current_user: dict = Depends(get_current_user),
) -> dict:
    """Save finalized workflow steps (RPC style — body)."""
    return update_document_workflow(
        body.doc_id,
        WorkflowUpdate(workflow_steps=body.workflow_steps),
        current_user,
    )


@router.patch("/update")
@require_permission("project.document.update")
def update_document_rpc(
    body: DocumentUpdateRpc,
    current_user: dict = Depends(get_current_user),
) -> dict:
    """Update document fields (RPC style — body)."""
    return update_document(
        body.doc_id,
        DocumentUpdate(**body.model_dump(exclude={"doc_id"})),
        current_user,
    )


@router.delete("/delete", status_code=204, response_model=None)
@require_permission("project.document.delete")
def delete_document_rpc(
    body: DocumentDeleteRpc,
    current_user: dict = Depends(get_current_user),
) -> None:
    """Delete a document (RPC style — body)."""
    return delete_document(body.doc_id, current_user)


@router.post("/transitions")
@require_permission("project.document.update")
def transition_document_rpc(
    body: TransitionRequestRpc,
    current_user: dict = Depends(get_current_user),
) -> dict:
    """Perform document state transition (RPC style — body)."""
    return transition_document(
        body.doc_id,
        TransitionRequest(to_state=body.to_state, reason=body.reason),
        current_user,
    )


from flowgate.workspace.document.core.routes_document import (  # noqa: E402
    upload_attachment_rpc, get_document, get_document_content, update_document_content,
    regenerate_document_file, convert_root_type, update_document_workflow, update_document, delete_document,
    transition_document, list_document_types, create_document_type, delete_document_type,
)
from flowgate.workspace.document.core.routes_attachments import (  # noqa: E402
    upload_attachment, list_attachments, download_attachment, delete_attachment, read_attachment,
    AttachmentCopyRequest, copy_attachment_to_source,
)
