"""Document creation routes: related document and next-empty document.

Moved out of ``routes.py`` unchanged; ``routes.py`` re-exports every name.
"""
from __future__ import annotations

from flowgate.workspace.document.core.routes_common import document_write_ports
import json as _json
from typing import Any, Optional
from fastapi import Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from flowgate.account.identity.auth.middleware import get_current_user
from flowgate.workspace.document.core import service as document_service
from flowgate.workspace.document.core.type_code import doc_code_seq_text
from flowgate.workspace.document.core.constants import (
    AUTO_COMPLETE_TYPES,
    WORK_PLAN_TYPE,
    is_server_assembled_type,
)
from flowgate.workspace.project.numbering import service as numbering_service
from flowgate.infra.storage import paths as storage_paths
from flowgate.account.identity.rbac.access import require_target_permission as require_permission

from flowgate.workspace.document.core.routes_common import (
    WORKFLOW_ROOT_TYPES, _reject_if_group_ai_running, _reject_if_revert_pending, _get_project_branch,
    router, _try_close_parent_on_child_created,
)
from flowgate.workspace.document.core.routes_models import RelatedDocCreate, NextEmptyDocumentCreate
from flowgate.workspace.document.core.routes_create_support import (
    _RELATED_ALLOWED_TYPES, _slugify_title, _next_workflow_type, _build_next_empty_content,
    _canonical_doc_module, _tr2_error_response,
)


@router.post("/related", status_code=201)
@require_permission("project.document.create")
def create_related_document(
    body: RelatedDocCreate,
    current_user: dict = Depends(get_current_user),
) -> dict:
    """Create a new related document (T180).

    - Assigns a number using D009 id_counter (numbering)
    - Automatically sets target_id to the current document's doc_id
    - Creates a default markdown file (template="default") or empty file (template="none")
    """
    title = (body.title or "").strip()
    if not title:
        raise HTTPException(status_code=422, detail="Title is required.")
    if len(title) > 100:
        raise HTTPException(status_code=422, detail="Title must be 100 characters or fewer.")
    if body.type_code not in _RELATED_ALLOWED_TYPES:
        raise HTTPException(
            status_code=422,
            detail=f"Disallowed document type: {body.type_code}. Allowed: {sorted(_RELATED_ALLOWED_TYPES)}",
        )
    if not body.group_id:
        raise HTTPException(status_code=422, detail="group_id is required.")
    if not body.target_id:
        raise HTTPException(status_code=422, detail="target_id is required.")
    # The access boundary resolves project_id/group_id but not target_id, so the target is
    # checked here the way next-empty checks prev_doc_id: it must exist and sit in the same
    # project and Flow, before a number is reserved or a file is written.
    target_doc = document_service.get_document(body.target_id)
    if target_doc is None:
        raise HTTPException(status_code=404, detail=f"Target document not found: {body.target_id}")
    if target_doc.get("project_id") != body.project_id:
        raise HTTPException(status_code=422, detail="project_id does not match the target document.")
    if target_doc.get("group_id") != body.group_id:
        raise HTTPException(status_code=422, detail="group_id does not match the target document.")

    _reject_if_group_ai_running({"group_id": body.group_id})

    # v02gui.0012: number, store and record the document under the group row's module, never
    # under whatever module the request carried (a stale one from before a Group rename
    # included) — one Flow keeps one id_counter row and one storage directory.
    from flowgate.workspace.project.repository import groups as db_groups
    from flowgate.workspace.project.repository import module_identifiers
    doc_module = module_identifiers.canonical_group_module(
        body.project_id, db_groups.get_by_id(body.group_id), body.module
    )

    # Assign a number using D009 id_counter (numbering)
    try:
        doc_code = numbering_service.reserve_document(
            group_id=body.group_id,
            doc_type=body.type_code,
            module=doc_module,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    # full doc_id: {group_id}.{doc_code} (D013 canonical)
    doc_id = f"{body.group_id}.{doc_code}"

    # seq is the numeric part of doc_code
    numeric = doc_code_seq_text(doc_code)
    seq = int(numeric) if numeric is not None else 0

    # Create markdown file
    slug = _slugify_title(title)
    doc_file_path = storage_paths.document_path(
        project_id=body.project_id,
        group_code=body.group_id,
        doc_code=doc_code,
        filename=f"{slug}.md",
        module=doc_module,
        branch=_get_project_branch(body.project_id),
    )

    if body.template == "default":
        md_content = (
            f"---\n"
            f"title: {title}\n"
            f"type: {body.type_code}\n"
            f"doc_id: {doc_id}\n"
            f"target_id: {body.target_id}\n"
            f"---\n\n"
        )
    else:
        md_content = ""

    stored_file_path: Optional[str] = None
    try:
        doc_file_path.parent.mkdir(parents=True, exist_ok=True)
        document_write_ports.write_gate("paths", [doc_file_path], lambda: doc_file_path.write_text(md_content, encoding="utf-8"))
        stored_file_path = storage_paths.to_storage_relative(
            doc_file_path, body.project_id
        )
    except Exception:
        pass  # on file creation failure, continue with DB registration

    data: dict[str, Any] = {
        "doc_id": doc_id,
        "project_id": body.project_id,
        "module": doc_module,
        "group_id": body.group_id,
        "type_code": body.type_code,
        "seq": seq,
        "title": title,
        "status": "draft",
        "target_id": body.target_id,
        "owner_id": current_user["user_id"],
        "file_path": stored_file_path,
    }

    doc = document_service.create_document(data, actor_user_id=current_user["user_id"])
    # T823: transition non-root related docs to pending_review.
    if body.type_code.upper() not in WORKFLOW_ROOT_TYPES:
        from flowgate.flow.workflow.pipeline.service import transition_document_review
        transition_document_review(
            doc_id=doc_id,
            action="submit",
            actor_user_id=current_user["user_id"],
            user_permissions={"document.update"},
        )
        from flowgate.workspace.document.repository import documents as _db_docs
        refreshed = _db_docs.get_by_id(doc_id)
        if refreshed is not None:
            doc = refreshed
    # T528: child creation → automatically transition parent (R/M) open → closed
    _try_close_parent_on_child_created(body.target_id, current_user["user_id"])
    return {"data": doc, "doc_id": doc_id}

@router.post("/next-empty", status_code=201)
@require_permission("project.document.create")
def create_next_empty_document(
    request: Request,
    body: NextEmptyDocumentCreate,
    current_user: dict = Depends(get_current_user),
) -> dict:
    """Create an empty document corresponding to the current workflow head.

    For types other than M, the document is registered in a review-pending state
    rather than immediately marked as complete.
    """
    from flowgate.flow.workflow.repository import workflow_sequences as _db_wfseq
    from flowgate.infra.db.connection import get_store, now_iso

    title = (body.title or "").strip()
    type_code = (body.type_code or "").strip().upper()
    if type_code == WORK_PLAN_TYPE:
        raise HTTPException(status_code=410, detail={"code": "work_plan_retired"})
    # v02gui.0012: the group's permanent module key wins over the request's module.
    module = _canonical_doc_module(body.project_id, body.group_id, body.module)
    if type_code != WORK_PLAN_TYPE and not title:
        raise HTTPException(status_code=422, detail="Title is required.")
    if type_code != WORK_PLAN_TYPE and len(title) > 100:
        raise HTTPException(status_code=422, detail="Title must be 100 characters or fewer.")
    if type_code in {"AC", "RJ", "V", "C"}:
        raise HTTPException(status_code=422, detail=f"Cannot create an empty document for type: {type_code}")
    # a TSR is assembled by test_run_service out of a finished
    # run, so there is no such thing as an empty one to fill in. Until now the type list above
    # did not name it and the head-type comparison below happily passed a TSR request through
    # (head=TSR, requested=TSR), which is how a hand-made TSR took the slot the run was going
    # to fill. Refused HERE — before the number is reserved, the file is written, the document
    # row is created and the workflow slot is bound — so a refused request leaves nothing
    # behind. The official assembly path does not come through this route.
    if is_server_assembled_type(type_code):
        raise HTTPException(
            status_code=422,
            detail=(
                f"{type_code} is assembled by the server from a test run and cannot be "
                "created as an empty document. Run the test on the approved TS document."
            ),
        )

    prev_doc = document_service.get_document(body.prev_doc_id)
    if prev_doc is None:
        raise HTTPException(status_code=404, detail=f"Previous document not found: {body.prev_doc_id}")
    if prev_doc.get("project_id") != body.project_id:
        raise HTTPException(status_code=422, detail="project_id does not match the previous document.")
    if prev_doc.get("group_id") != body.group_id:
        raise HTTPException(status_code=422, detail="group_id does not match the previous document.")
    _reject_if_group_ai_running(prev_doc)
    _reject_if_revert_pending(prev_doc)

    # prev_doc may be the sequence root OR a produced child (the just-approved doc the
    # FE navigated to). Resolve the owning sequence either way (the earlier implementation — creating
    # from a child gave seq=None → 422 "Workflow is not defined.").
    seq = _db_wfseq.get_sequence_for_member_doc(body.prev_doc_id)
    if seq is None:
        raise HTTPException(status_code=422, detail="Workflow is not defined.")

    head = _db_wfseq.get_effective_head(seq["id"])
    if head is None:
        raise HTTPException(status_code=409, detail="No next workflow step exists.")
    head_type = str(head.get("type") or "").upper()
    if head_type != type_code:
        raise HTTPException(
            status_code=409,
            detail=f"Current next step is {head_type}. Requested type: {type_code}",
        )
    result_doc_id = head.get("result_doc_id")
    result_review = head.get("result_doc_review_status")
    if result_doc_id is not None and result_review != "approved":
        raise HTTPException(
            status_code=409,
            detail="Workflow step has already been created.",
        )

    # (RC1): a TR2 cannot exist without its source root. Make sure of it
    # here — provisioning a not-yet-ready group worktree synchronously — BEFORE the
    # number is reserved and anything is written, so a refusal leaves nothing behind and
    # tells the client whether a retry can help (retryable + public reason).
    if type_code == "TR2":
        from flowgate.delivery.report.tr2 import service as _tr2_pre
        try:
            _tr2_pre.ensure_source_root(body.project_id, body.group_id)
        except _tr2_pre.Tr2ValidationError as exc:
            return _tr2_error_response(exc)

    try:
        doc_code = numbering_service.reserve_document(
            group_id=body.group_id,
            doc_type=type_code,
            module=module,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    numeric = doc_code_seq_text(doc_code)
    seq_no = int(numeric) if numeric is not None else 0
    doc_id = f"{body.group_id}.{doc_code}"
    next_type = _next_workflow_type(seq["id"], head["id"])
    # a work plan's canonical form is JSON, not Markdown (decision 2).
    # Writing a Markdown skeleton here when the head slot is WP creates the document but its
    # reader cannot open it, leaving "this work plan cannot be opened as a table" on screen (user report).
    is_work_plan = type_code == WORK_PLAN_TYPE
    from flowgate.flow.workplan.plan import service as _wp
    # a TR2 is a canonical JSON proposal too. This route used to register a
    # Markdown skeleton for it, which the TR2 reader then failed to open ("No such file ...
    # _document.json"). Its row now names the canonical file, and the canonical writer
    # creates that file as revision 1 once the slot is registered (same writer as inbox).
    is_tr2 = type_code == "TR2"
    from flowgate.delivery.report.tr2 import service as _tr2

    wp_plan = (
        _wp.auto_plan_body(body.project_id, _db_wfseq.get_sequence_items(seq["id"]))
        if is_work_plan else None
    )
    wp_title_locale = (
        _wp.resolve_title_locale(creation_locale=request.headers.get("x-locale"))
        if is_work_plan else None
    )
    if wp_plan is not None and wp_title_locale is not None:
        title = _wp.derived_title(wp_plan, wp_title_locale)

    doc_file_path = storage_paths.document_path(
        project_id=body.project_id,
        group_code=body.group_id,
        doc_code=doc_code,
        filename=(_wp.DOCUMENT_FILENAME if is_work_plan
                  else _tr2.DOCUMENT_FILENAME if is_tr2 else "document.md"),
        module=module,
        branch=_get_project_branch(body.project_id),
    )

    try:
        if is_tr2:
            pass  # Written by tr2_service.create inside the transaction below.
        elif is_work_plan:
            # This path has no create dialog, so no user-chosen quantities or providers. Rather
            # than inventing them it reads from what is already settled — quantities from this
            # group's workflow sequence, providers from the project's run chain and per-doc-type table (work_plan_service.auto_plan_body).
            _wp.write_body_atomically(
                doc_file_path,
                wp_plan,
            )
        else:
            md_content = _build_next_empty_content(
                project_id=body.project_id,
                module=module,
                group_id=body.group_id,
                type_code=type_code,
                doc_code=doc_code,
                title=title,
                target_id=body.prev_doc_id,
                next_type=next_type,
            )
            doc_file_path.parent.mkdir(parents=True, exist_ok=True)
            document_write_ports.write_gate("paths", [doc_file_path], lambda: doc_file_path.write_text(md_content, encoding="utf-8"))
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"Failed to create document file: {exc}") from exc

    data: dict[str, Any] = {
        "doc_id": doc_id,
        "project_id": body.project_id,
        "module": module,
        "group_id": body.group_id,
        "type_code": type_code,
        "seq": seq_no,
        "title": title,
        "status": "draft",
        "target_id": body.prev_doc_id,
        "triggered_by": body.prev_doc_id,
        "owner_id": current_user["user_id"],
        "file_path": storage_paths.to_storage_relative(doc_file_path, body.project_id),
    }
    if is_tr2:
        # tr2_service derives the canonical path from the row; keep it on this branch directory.
        data["branch"] = _get_project_branch(body.project_id)
    if is_work_plan:
        # The marker the work-plan screen reads as "a human-created plan". Same value as the create-dialog path.
        data["meta"] = _json.dumps({"work_plan": {"origin": "human", "title_locale": wp_title_locale}}, ensure_ascii=False)

    try:
        store = get_store()
        with store.transaction():
            doc = document_service.create_document(data, actor_user_id=current_user["user_id"])
            if type_code in AUTO_COMPLETE_TYPES:
                _db_wfseq.set_item_result_doc_id(head["id"], doc["doc_id"])
                from flowgate.workspace.document.repository import documents as _db_docs
                _db_docs.update(doc["doc_id"], {"doc_review_status": "approved"})
                # NOTE: do NOT silently finalize here even when this memo fills the
                # last pending slot. AC (final approval) is an explicit review step
                # The caller must be told when the workflow is done. With no pending slots
                # left, head resolution surfaces AC/pending so the final-approval
                # screen appears; wf_done is set only when AC is approved.
            else:
                from flowgate.flow.workflow.pipeline.service import (
                    register_workflow_result,
                    transition_document_review,
                )
                register_workflow_result(
                    item_id=head["id"],
                    registered_path=storage_paths.to_storage_relative(
                        doc_file_path, body.project_id
                    ),
                    registered_doc_id=doc["doc_id"],
                    registered_at=now_iso(),
                    actor_user_id=current_user["user_id"],
                )
                # Document review status transitions go through transition_document_review()
                transition_document_review(
                    doc_id=doc["doc_id"],
                    action="submit",
                    actor_user_id=current_user["user_id"],
                    user_permissions={"document.update"},
                )
                if is_tr2:
                    _tr2.create(doc["doc_id"], _tr2.initial_body(doc["doc_id"]),
                                actor=current_user["user_id"])
                from flowgate.workspace.document.repository import documents as _db_docs
                refreshed = _db_docs.get_by_id(doc["doc_id"])
                if refreshed is not None:
                    doc = refreshed
            # (form ②): attach AI queries in the SAME transaction
            # so a failure rolls them back with the document (+ .md unlink below).
            if body.questions:
                from flowgate.workspace.question import q as q_service
                doc["question_precheck"] = q_service.add_questions(
                    doc_id=doc["doc_id"],
                    questions=[q.model_dump() for q in body.questions],
                    asker_kind="ai",
                    project_id=body.project_id,
                    document_accompanied=True,
                )
            if is_work_plan:
                # next-empty has no later body synthesis. Snapshot the
                # canonical JSON written above, inside the creation transaction.
                _wp.ensure_revision_snapshot(
                    doc,
                    doc_file_path,
                    created_by=current_user["user_id"],
                    revision_no=0,
                )
    except Exception as exc:
        try:
            document_write_ports.write_gate("paths", [doc_file_path], lambda: doc_file_path.unlink(missing_ok=True))
            if is_tr2:
                document_write_ports.write_gate("paths", [_tr2.snapshot_path(data, 1)], lambda: _tr2.snapshot_path(data, 1).unlink(missing_ok=True))
        except OSError:
            pass
        if isinstance(exc, _tr2.Tr2ValidationError):
            return _tr2_error_response(exc)
        from flowgate.flow.workflow.pipeline.service import WorkflowSlotConflictError
        if isinstance(exc, WorkflowSlotConflictError):
            # (RC2): an identified workflow conflict, never a bare 500.
            return JSONResponse(status_code=409, content=exc.body())
        raise

    # T528: child creation → automatically transition parent (R/M) open → closed
    _try_close_parent_on_child_created(body.prev_doc_id, current_user["user_id"])
    return {"data": doc, "doc_id": doc_id, "stored_path": str(doc_file_path)}
