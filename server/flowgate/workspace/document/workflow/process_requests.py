"""FlowGate — Q answers, cancellation, resume, review and revision requests of the process flow service.

Split out of ``process.py``, which re-exports every name defined here.
"""
from __future__ import annotations

import os
import shutil

from flowgate.infra import db
from flowgate.workspace.project.numbering import service as numbering_service
from flowgate.workspace.document.workflow.process_constants import (
    CANCEL_FOLLOWUP_ACTION_LABELS, D005_CANCEL_TYPES, REVIEW_REQUEST_TYPES, REVISION_REQUEST_TYPES,
)
from flowgate.workspace.document.workflow.process_helpers import (
    _find_file_in_accept, _find_file_in_any_bucket, _find_file_in_reject, _parse_questions,
    _read_file_from_any_bucket, _slugify, _strip_status_header_inplace, document_write_ports,
)


def create_answer(doc_pk: int, answers: list[dict]) -> dict:
    """Create the Q→A response form in OutBox."""
    doc = db.get_document_by_pk(doc_pk)
    if doc is None:
        return {"status": "error", "errors": ["Document not found"]}
    if doc["type"] != "Q":
        return {"status": "error", "errors": [f"Only Q-type documents can be answered (current: {doc['type']})"]}

    # Validate the response
    errors: list[str] = []
    for ans in answers:
        idx = ans.get("index", 0)
        text = (ans.get("text") or "").strip()
        if not text:
            errors.append(f"Response for question {idx} is empty.")
    if errors:
        return {"status": "error", "errors": errors}

    group_id = doc["group_id"]
    project = doc["project"]
    module = doc.get("module") or ""
    priority = doc.get("priority") or "medium"
    title = doc["title"] + " — Response"

    # Parse questions from the Q file body
    q_memo = db.get_created_memo_file(doc["doc_id"])
    q_content = _read_file_from_any_bucket(q_memo) if q_memo else None
    target_id_val = doc["doc_id"]

    # Build the A body
    body_lines: list[str] = []
    questions = _parse_questions(q_content) if q_content else []
    if questions:
        for i, q_text in enumerate(questions):
            ans_text = ""
            for ans in answers:
                if ans.get("index") == i + 1:
                    ans_text = ans.get("text", "")
                    break
            body_lines.append("### Q")
            body_lines.append(q_text)
            body_lines.append("")
            body_lines.append("### A")
            body_lines.append(ans_text)
            body_lines.append("")
    else:
        for ans in answers:
            body_lines.append("### Q")
            body_lines.append("(Question)")
            body_lines.append("")
            body_lines.append("### A")
            body_lines.append(ans.get("text", ""))
            body_lines.append("")

    body = "\n".join(body_lines)

    doc_code = numbering_service.reserve_document(
        group_id, "A", module=module or "none"
    )
    doc_number = doc_code
    filename = f"{doc_code}_{_slugify(title)}.md"

    header_lines = [
        "---",
        f"group_id: {group_id}",
        "type: A",
        f"doc_number: {doc_number}",
        f"project: {project}",
        f"module: {module}",
        f"title: {title}",
        f"priority: {priority}",
        f"target_id: {target_id_val}",
        "next:",
        "---",
        "",
        body,
    ]
    content = "\n".join(header_lines)

    os.makedirs(db.OUTBOX_DIR, exist_ok=True)
    filepath = os.path.join(db.OUTBOX_DIR, filename)
    with document_write_ports.write_paths([filepath]), open(filepath, "w", encoding="utf-8") as f:
        f.write(content)

    doc_id = f"{group_id}-{doc_code}"
    try:
        db.insert_document(
            doc_id=doc_id, doc_type="A", project=project, module=module,
            title=title, group_id=group_id, target_id=target_id_val,
            priority=priority, status="draft", direction="outbox",
        )
    except Exception:
        if os.path.exists(filepath):
            document_write_ports.write_gate("paths", [filepath], lambda: os.remove(filepath))
        raise
    db.insert_event(doc_id, "answer_generated", memo_file=filename)
    if group_id:
        db.update_group_updated_at(group_id)

    return {
        "status": "success",
        "group_id": group_id,
        "created_file": os.path.abspath(filepath),
        "message": "Response has been created.",
    }


def cancel_document(doc_pk: int, cancel_reason: str, followup_action: str) -> dict:
    """Cancel an approved document and clean up files according to the follow-up handling mode.

    D005 cancellation-allowed types: N / T / TR / NR / D / DS / R / M / P / L
    Behavior when canceling an N-type document:
    - Follow-up handling is fixed to InBox resubmission (resubmit).
    - Automatically cascade-cancel linked NR documents in accepted state (cascade_nr).
    Behavior when canceling a T-type document:
    - Three follow-up handling choices are available (resubmit / discard / user_edit).
    - Automatically cascade-cancel linked TR documents in accepted state
      (cascade_tr, fixed to discard).
    Cancels are allowed only for the PM (user). Automatic worker calls are prohibited.
    """
    cancel_reason = (cancel_reason or "").strip()
    if not cancel_reason:
        return {"status": "error", "errors": ["A cancellation reason is required."]}

    doc = db.get_document_by_pk(doc_pk)
    if doc is None:
        return {"status": "error", "message": f"Document not found: doc_id={doc_pk}"}

    current_status = (doc.get("status") or "").strip().lower()
    if current_status != "accepted":
        return {
            "status": "error",
            "message": f"Only approved documents can be cancelled (current status: {doc.get('status')})",
        }

    doc_type = (doc.get("type") or "").strip().upper()
    group_id = (doc.get("group_id") or "").strip()

    # T035: only D005-allowed types can be canceled
    if doc_type not in D005_CANCEL_TYPES:
        return {
            "status": "error",
            "message": f"{doc_type} is not eligible for approval cancellation (D005 cancellable types: {', '.join(sorted(D005_CANCEL_TYPES))})",
        }

    # N type: follow-up handling is fixed to InBox resubmission
    if doc_type == "N":
        action = "resubmit"
    else:
        action = (followup_action or "").strip().lower()
        if action not in CANCEL_FOLLOWUP_ACTION_LABELS:
            return {"status": "error", "errors": ["Please select a valid follow-up action."]}

    source_memo = db.get_created_memo_file(doc["doc_id"]) or ""
    with document_write_ports.write_gate("inventory", "scope", "cancel", doc=doc, action=action, memo=source_memo) as cancel_destinations:
        migration_results: list[dict] = []

        if action in {"resubmit", "discard"}:
            if not source_memo:
                return {"status": "error", "message": "Original file information could not be found"}

            accept_file_path = _find_file_in_accept(source_memo)
            if not accept_file_path:
                return {"status": "error", "message": "The original file could not be found in the accept repository"}

            if action == "resubmit":
                os.makedirs(db.INBOX_DIR, exist_ok=True)
                dest_path = os.path.join(db.INBOX_DIR, source_memo)
                if os.path.exists(dest_path):
                    return {"status": "error", "message": f"An identical file already exists in InBox: {source_memo}"}
                _strip_status_header_inplace(accept_file_path)
                document_write_ports.write_gate("paths", [accept_file_path,dest_path], lambda: shutil.move(accept_file_path, dest_path))
                migration_results.append({
                    "original": source_memo,
                    "migrated_to": os.path.abspath(dest_path),
                    "status": "cancelled",
                    "followup_action": action,
                })
            else:
                os.makedirs(db.CANCELLED_DIR, exist_ok=True)
                cancelled_name = cancel_destinations[str(accept_file_path)].name
                dest_path = os.path.join(db.CANCELLED_DIR, cancelled_name)
                document_write_ports.write_gate("paths", [accept_file_path,dest_path], lambda: shutil.move(accept_file_path, dest_path))
                migration_results.append({
                    "original": source_memo,
                    "migrated_to": os.path.abspath(dest_path),
                    "status": "cancelled",
                    "followup_action": action,
                })

        db.update_document_status_by_pk(doc_pk, "cancelled")
        db.insert_event(
            doc["doc_id"],
            "cancelled",
            memo_file=source_memo or None,
            reason=cancel_reason,
            note=action,
        )

        # On N cancellation: cascade-cancel linked NR documents in accepted state
        # (cascade_nr, D002)
        # On T cancellation: cascade-cancel linked TR documents in accepted state
        # (cascade_tr, fixed to discard, D005)
        cascade_cancelled: list[dict] = []
        if doc_type == "N":
            nr_docs = db.get_documents_by_target_id(
                doc["doc_id"], types=("NR",), statuses=("accepted",)
            )
            for nr_doc in nr_docs:
                db.update_document_status_by_pk(nr_doc["id"], "cancelled")
                db.insert_event(
                    nr_doc["doc_id"],
                    "cancelled",
                    reason=f"N cancellation cascade ({doc['doc_id']})",
                    note="cascade_nr",
                )
                cascade_cancelled.append({"doc_id": nr_doc["doc_id"], "type": nr_doc["type"]})

        elif doc_type == "T":
            # T035: automatically cascade-cancel accepted TR on T cancellation
            # (fixed to discard)
            tr_docs = db.get_documents_by_target_id(
                doc["doc_id"], types=("TR",), statuses=("accepted",)
            )
            for tr_doc in tr_docs:
                # Move the TR file from accept/ → cancelled/ (fixed to discard)
                tr_memo = db.get_created_memo_file(tr_doc["doc_id"])
                if tr_memo:
                    tr_accept_path = _find_file_in_accept(tr_memo)
                    if tr_accept_path:
                        os.makedirs(db.CANCELLED_DIR, exist_ok=True)
                        cancelled_name = cancel_destinations[str(tr_accept_path)].name
                        document_write_ports.write_gate("paths", [tr_accept_path,os.path.join(db.CANCELLED_DIR, cancelled_name)], lambda: shutil.move(tr_accept_path, os.path.join(db.CANCELLED_DIR, cancelled_name)))
                db.update_document_status_by_pk(tr_doc["id"], "cancelled")
                db.insert_event(
                    tr_doc["doc_id"],
                    "cancelled",
                    reason=f"T cancellation cascade ({doc['doc_id']})",
                    note="cascade_tr",
                )
                cascade_cancelled.append({"doc_id": tr_doc["doc_id"], "type": "TR"})

        if group_id:
            db.update_group_updated_at(group_id)

        return {
            "status": "success",
            "action": "cancel",
            "group_id": group_id,
            "doc_id": doc["doc_id"],
            "followup_action": action,
            "followup_label": CANCEL_FOLLOWUP_ACTION_LABELS[action],
            "migration": migration_results,
            "cascade_cancelled": cascade_cancelled,
            "message": "Approval cancellation completed.",
        }


def resume_document(doc_pk: int) -> dict:
    """Resume a rejected document (restore status=open + transfer file reject/ → inbox/).

    Keep the existing RJ event to preserve history instead of deleting it.
    """
    doc = db.get_document_by_pk(doc_pk)
    if doc is None:
        return {"status": "error", "message": f"Document not found: doc_id={doc_pk}"}
    if doc.get("status") != "rejected":
        return {
            "status": "error",
            "message": f"Only rejected documents can be resumed (current status: {doc.get('status')})",
        }

    source_memo = db.get_created_memo_file(doc["doc_id"])
    if not source_memo:
        return {"status": "error", "message": "Original file information could not be found"}

    # Search for the original file (or transferred prefixed file) in the reject/ directory
    reject_file_path = _find_file_in_reject(source_memo)
    if reject_file_path:
        os.makedirs(db.INBOX_DIR, exist_ok=True)
        dest_path = os.path.join(db.INBOX_DIR, source_memo)
        document_write_ports.write_gate("paths", [reject_file_path,dest_path], lambda: shutil.move(reject_file_path, dest_path))

    # Restore the status to open
    db.update_document_status_by_pk(doc_pk, "open")
    # Record the resume event (keep the existing RJ event)
    db.insert_event(doc["doc_id"], "resumed", memo_file=source_memo, note="Resumed after rejection")

    group_id = doc.get("group_id") or ""
    if group_id:
        db.update_group_updated_at(group_id)

    return {
        "status": "success",
        "doc_id": doc["doc_id"],
        "group_id": group_id,
        "message": "The document has been resumed. Please rework it in InBox and request approval again.",
    }


def create_review_request(
    doc_pk: int,
    *,
    targets: list[str] | None = None,
    focus: str | None = None,
    skipped_sections: list[str] | None = None,
) -> dict:
    """Create a V (review request) file in OutBox for D/P/L/NR/TR."""
    doc = db.get_document_by_pk(doc_pk)
    if doc is None:
        return {"status": "error", "message": "Document not found"}

    source_type = doc["type"]
    if source_type not in REVIEW_REQUEST_TYPES:
        return {
            "status": "error",
            "message": f"{source_type} is not eligible for a review request. Eligible types: {', '.join(sorted(REVIEW_REQUEST_TYPES))}",
        }

    group_id = doc["group_id"]
    project = doc["project"]
    module = doc.get("module") or ""
    priority = doc.get("priority") or "medium"
    source_memo = db.get_created_memo_file(doc["doc_id"])
    source_filename = source_memo or ""
    source_file_path = _find_file_in_any_bucket(source_filename) or os.path.join(db.INBOX_DIR, source_filename)
    title = f"{doc['title']} Review Request"

    doc_code = numbering_service.reserve_document(
        group_id, "V", module=module or "none"
    )
    doc_number = doc_code
    filename = f"{doc_code}_{_slugify(title)}.md"

    target_id_val = doc["doc_id"]

    body_lines = [
        "## Review Target",
        "",
        f"- Document: {source_filename}",
        f"- Path: {os.path.abspath(source_file_path)}",
        "",
    ]

    # Review-scope section (optional)
    scope_parts: list[str] = []
    if source_type == "DC" and targets:
        scope_parts.append(f"Review targets: {', '.join(targets)}")
    if source_type in ("NR", "TR") and skipped_sections:
        scope_parts.append(f"Already checked (optional): {', '.join(skipped_sections)}")
    if focus:
        scope_parts.append(f"Focus areas: {focus}")
    if scope_parts:
        body_lines.append("## Review Scope")
        body_lines.append("")
        body_lines.extend(scope_parts)
        body_lines.append("")

    body_lines.extend([
        "## Notes",
        "",
        "Please deliver this review request to the reviewer.",
        "After the review is complete, please submit a VR (review report) to InBox.",
    ])

    header_lines = [
        "---",
        f"group_id: {group_id}",
        "type: V",
        f"doc_number: {doc_number}",
        f"project: {project}",
        f"module: {module}",
        f"title: {title}",
        f"priority: {priority}",
        f"target_id: {target_id_val}",
        "next:",
        "---",
        "",
    ]
    content = "\n".join(header_lines) + "\n".join(body_lines) + "\n"

    os.makedirs(db.OUTBOX_DIR, exist_ok=True)
    filepath = os.path.join(db.OUTBOX_DIR, filename)
    with document_write_ports.write_paths([filepath]), open(filepath, "w", encoding="utf-8") as f:
        f.write(content)

    doc_id = f"{group_id}-{doc_code}"
    try:
        db.insert_document(
            doc_id=doc_id, doc_type="V", project=project, module=module,
            title=title, group_id=group_id, target_id=target_id_val,
            priority=priority, status="draft", direction="outbox",
        )
    except Exception:
        if os.path.exists(filepath):
            document_write_ports.write_gate("paths", [filepath], lambda: os.remove(filepath))
        raise
    db.insert_event(doc_id, "created", memo_file=filename)
    if group_id:
        db.update_group_updated_at(group_id)

    return {
        "status": "success",
        "group_id": group_id,
        "source_type": source_type,
        "source_file": source_filename,
        "created_file": os.path.abspath(filepath),
        "message": "Review request has been created.",
    }


def create_revision_request(
    doc_pk: int,
    *,
    reason: str,
) -> dict:
    """Issue a revision request for D/P/L/DB/NR/TR (D004 §3.1).

    Switch the target document to pending and record a revision_requested event.
    """
    reason = (reason or "").strip()
    if not reason:
        return {"status": "error", "errors": ["A revision reason is required."]}

    doc = db.get_document_by_pk(doc_pk)
    if doc is None:
        return {"status": "error", "message": "Document not found"}

    source_type = doc["type"]
    if source_type not in REVISION_REQUEST_TYPES:
        return {
            "status": "error",
            "message": f"{source_type} is not eligible for a revision request. Eligible types: {', '.join(sorted(REVISION_REQUEST_TYPES))}",
        }

    group_id = doc["group_id"]
    source_memo = db.get_created_memo_file(doc["doc_id"])
    source_filename = source_memo or ""

    # Switch the status to pending
    db.update_document_status_by_pk(doc_pk, "pending")
    db.insert_event(
        doc["doc_id"],
        "revision_requested",
        memo_file=source_filename,
        reason=reason,
    )

    if group_id:
        db.update_group_updated_at(group_id)

    return {
        "status": "success",
        "group_id": group_id,
        "source_type": source_type,
        "source_file": source_filename,
        "message": "A revision request has been issued. Please revise and resubmit.",
    }
