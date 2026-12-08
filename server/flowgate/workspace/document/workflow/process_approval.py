"""FlowGate — Approval and rejection of the process flow service.

Split out of ``process.py``, which re-exports every name defined here.
"""
from __future__ import annotations

from flowgate.infra import db
from flowgate.workspace.document.core import header_lint as linter
from flowgate.workspace.document.workflow.process_constants import APPROVABLE_TYPES, AUTO_RESULT_DRAFT_TYPES
from flowgate.workspace.document.workflow.process_next_action import _collect_next_stage_candidates
from flowgate.workspace.document.workflow.process_migration import (
    _batch_migrate, _cleanup_related_outbox_files, _collect_migration_targets, _create_ac_file,
    _create_auto_result_inbox_draft, _create_inbox_result_file, _create_rj_file, _migrate_single_file,
)
from flowgate.workspace.document.workflow.process_dc import (
    _build_dc_error_file_items, _build_dc_item_payload, _collect_approved_file_validation_issues,
    _collect_dc_bundle_mismatch_files, _dc_approve_artifacts, _dc_reject_all_artifacts, _normalize_approved_files,
    _read_dc_file_content, resolve_bundle_targets,
)


def approve_document(
    doc_pk: int,
    approved_types: list[str] | None = None,  # DEPRECATED: ignored; kept for flow_gate.py compatibility
    confirm_extra: bool = False,
) -> dict:
    """Approve an InBox document (create AC + transfer files).

    For DC type, approve it in bundle mode using approved_files from the DC
    header together with DS-based discovery.
    """
    doc = db.get_document_by_pk(doc_pk)
    if doc is None:
        return {"status": "error", "message": f"Document not found: doc_id={doc_pk}"}

    source_type = doc["type"]
    if source_type not in APPROVABLE_TYPES:
        return {"status": "error", "message": f"{source_type} is not eligible for approval"}

    group_id = doc["group_id"]
    project = doc["project"]
    module = doc.get("module") or ""
    priority = doc.get("priority") or "medium"
    source_memo = db.get_created_memo_file(doc["doc_id"])
    source_filename = source_memo or ""

    migration_results: list[dict] = []

    if source_type == "DC":
        # 1. Read approved_files from the DC header
        source_content = _read_dc_file_content(source_filename)
        if source_content is None:
            return {"status": "error", "message": "Unable to read the DC file"}
        header, parse_err = linter.parse_yaml_header(source_content)
        if parse_err or header is None:
            return {"status": "error", "message": f"Failed to parse the DC header: {parse_err}"}
        approved_files = _normalize_approved_files(header.get("approved_files") or [])
        target_id_dc = (header.get("target_id") or "").strip()

        # 2. Validate approved_files
        validation_issues = _collect_approved_file_validation_issues(
            approved_files, group_id
        )
        if validation_issues:
            return {
                "status": "error",
                "message": "; ".join(issue["message"] for issue in validation_issues),
                "error_file_items": _build_dc_error_file_items(
                    group_id,
                    issues=validation_issues,
                ),
            }

        # 3. Discover bundle targets
        mismatch_files = _collect_dc_bundle_mismatch_files(approved_files, target_id_dc)
        if mismatch_files:
            return {
                "status": "error",
                "message": "Unable to find bundle target files",
                "error_file_items": _build_dc_error_file_items(
                    group_id,
                    mismatch_files=mismatch_files,
                ),
            }
        bundle_files, extra_files = resolve_bundle_targets(
            approved_files, target_id_dc, group_id
        )
        if not bundle_files:
            return {
                "status": "error",
                "message": "Unable to find bundle target files",
                "error_file_items": _build_dc_error_file_items(
                    group_id,
                    mismatch_files=approved_files,
                ),
            }

        # 4. C3: extra discovered files — return extra_found when confirm is absent
        if extra_files and not confirm_extra:
            try:
                item_payload = _build_dc_item_payload(group_id, approved_files, extra_files)
            except ValueError as exc:
                return {"status": "error", "message": str(exc)}
            return {
                "status": "extra_found",
                "group_id": group_id,
                "extra_files": extra_files,
                "extra_file_items": item_payload["extra_file_items"],
                "bundle_files": bundle_files,
                "bundle_file_items": item_payload["bundle_file_items"],
                "approved_file_items": item_payload["approved_file_items"],
                "message": "Additional files were found during DS discovery. Please confirm whether to include them in the approval.",
            }

        # 5. Execute bundle approval
        dc_result = _dc_approve_artifacts(group_id, doc["doc_id"], bundle_files)
        if not dc_result.get("success", True):
            return {"status": "error", "message": dc_result.get("error", "Bundle approval failed")}
        migration_results = dc_result.get("migration", [])
    elif source_type == "VR":
        # Bulk transfer
        targets = _collect_migration_targets(group_id)
        batch_result = _batch_migrate(group_id, targets, db.ACCEPT_DIR, "accepted")
        if not batch_result["success"]:
            return {"status": "error", "message": batch_result.get("error", "Bulk transfer failed")}
        migration_results = batch_result["results"]
    else:
        # Single-file transfer: instructions (DS/N/T) move from inbox, others from processed
        if source_filename:
            source_dir = db.INBOX_DIR if source_type in ("DS", "N", "T") else db.PROCESSED_DIR
            mig = _migrate_single_file(
                group_id, source_filename, source_type, source_dir, db.ACCEPT_DIR,
            )
            if mig:
                migration_results.append(mig)

    # Update the source document status
    db.update_document_status_by_pk(doc_pk, "accepted")
    db.insert_event(doc["doc_id"], "accepted", memo_file=source_filename)

    # Create the AC file
    ac_result = _create_ac_file(
        group_id, project, module, priority,
        doc["doc_id"], source_filename, source_type,
    )

    # Clean up only the OutBox source files corresponding to the current
    # processed document and its direct target document.
    cleaned_outbox_files = _cleanup_related_outbox_files(doc, source_filename)

    auto_inbox_result: dict[str, str] = {}
    result_type = AUTO_RESULT_DRAFT_TYPES.get(source_type)
    if result_type:
        auto_inbox_result = _create_auto_result_inbox_draft(
            group_id=group_id,
            project=project,
            module=module,
            priority=priority,
            source_doc_id=doc["doc_id"],
            source_type=source_type,
            source_title=doc["title"],
            result_type=result_type,
        )

    if group_id:
        db.update_group_updated_at(group_id)

    # next_actions: next-step guidance on DS/DC approval (T040)
    next_actions: list[dict] = []
    if source_type == "DS":
        try:
            next_actions = _collect_next_stage_candidates(doc, group_id, project, module)
        except Exception:
            next_actions = []
    elif source_type == "DC":
        try:
            has_rejection = any(
                m.get("action") == "rejected" for m in migration_results
            )
            if has_rejection:
                next_actions = []
            else:
                next_actions = _collect_next_stage_candidates(doc, group_id, project, module)
        except Exception:
            next_actions = []

    return {
        "status": "success",
        "action": "approve",
        "group_id": group_id,
        "source_type": source_type,
        "source_file": source_filename,
        "created_file": ac_result.get("file_path", ""),
        "migration": migration_results,
        "cleaned_outbox_files": cleaned_outbox_files,
        "auto_inbox_result_file": auto_inbox_result.get("file_path", ""),
        "auto_inbox_result_filename": auto_inbox_result.get("filename", ""),
        "inbox_result_file": auto_inbox_result.get("filename", ""),
        "next_actions": next_actions,
        "message": "Approval notice has been created.",
    }


def reject_document(doc_pk: int, reject_reason: str) -> dict:
    """Reject an InBox document (create RJ + transfer files)."""
    reject_reason = (reject_reason or "").strip()
    if not reject_reason:
        return {"status": "error", "errors": ["A rejection reason is required."]}

    doc = db.get_document_by_pk(doc_pk)
    if doc is None:
        return {"status": "error", "message": f"Document not found: doc_id={doc_pk}"}

    source_type = doc["type"]
    if source_type not in APPROVABLE_TYPES:
        return {"status": "error", "message": f"{source_type} is not eligible for rejection"}

    group_id = doc["group_id"]
    project = doc["project"]
    module = doc.get("module") or ""
    priority = doc.get("priority") or "medium"
    source_memo = db.get_created_memo_file(doc["doc_id"])
    source_filename = source_memo or ""

    migration_results: list[dict] = []

    if source_type == "DC":
        # DC rejection (full rejection): mark all D/DB/P/L documents in the group as rejected
        dc_result = _dc_reject_all_artifacts(group_id, reject_reason)
        migration_results = dc_result.get("migration", [])
    elif source_type == "VR":
        targets = _collect_migration_targets(group_id)
        batch_result = _batch_migrate(group_id, targets, db.REJECT_DIR, "rejected")
        if not batch_result["success"]:
            return {"status": "error", "message": batch_result.get("error", "Bulk transfer failed")}
        migration_results = batch_result["results"]
    else:
        if source_filename:
            source_dir = db.INBOX_DIR if source_type in ("DS", "N", "T") else db.PROCESSED_DIR
            mig = _migrate_single_file(
                group_id, source_filename, source_type, source_dir, db.REJECT_DIR,
            )
            if mig:
                migration_results.append(mig)

    db.update_document_status_by_pk(doc_pk, "rejected")
    db.insert_event(doc["doc_id"], "rejected", memo_file=source_filename, reason=reject_reason)

    source_next = doc.get("next") or ""
    rj_result = _create_rj_file(
        group_id, project, module, priority,
        doc["doc_id"], source_filename, source_type,
        reject_reason, migration_results,
        next_type=source_next,
    )

    if group_id:
        db.update_group_updated_at(group_id)

    # On V (review request) rejection, automatically create the RJ result file in inbox
    rj_inbox_file = ""
    if source_type == "V":
        rj_inbox_file = _create_inbox_result_file(
            group_id, project, module, priority,
            doc["doc_id"], doc["title"], "RJ", "Rejected",
            reject_reason=reject_reason,
        )

    return {
        "status": "success",
        "action": "reject",
        "group_id": group_id,
        "source_type": source_type,
        "source_file": source_filename,
        "created_file": rj_result.get("file_path", ""),
        "migration": migration_results,
        "inbox_result_file": rj_inbox_file,
        "message": "Rejection notice has been created.",
    }
