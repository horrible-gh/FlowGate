"""FlowGate MVP — Preview / Apply / Error business logic."""
from __future__ import annotations

import hashlib
import os
from datetime import datetime

from flowgate.infra import db
from flowgate.workspace.document.core import header_lint as linter
from flowgate.workspace.document.inbox.legacy_brief import (  # noqa: F401 - re-exported
    _append_gap_item, _build_gap_category, _days_since, _find_target_docs_with_no_followup, _parse_due_date,
    _parse_iso_date, _parse_iso_datetime, _queue_sort_key, _sort_queue_items, _stale_open_documents,
    _suggest_next_action, _with_latest_event, BriefContext, build_action_queue, build_index_view,
    build_worker_draft, detect_workflow_gaps, get_action_queue_summary, get_brief, get_handover,
    get_rejected_history, get_tv_dashboard_summary, PRIORITY_ORDER, rebuild_index_view, STALE_OPEN_HOURS,
    WORKFLOW_GAP_RULES,
)
from flowgate.workspace.document.inbox.legacy_files import (  # noqa: F401 - re-exported
    _bucket_dir, _extract_reason_from_sidecar, _file_exists_in_accept, _list_bucket_files, _move_file,
    _move_to_conflict, _move_to_error, _read_bucket_file, _resolve_duplicate_filename, _safe_doc_id, _safe_filename,
    _split_header_and_body, BUCKET_DIRS, lint_inbox_file, list_inbox_files, read_inbox_file, scan_and_lint_all,
    document_write_ports,
)
from flowgate.workspace.document.inbox.legacy_views import (  # noqa: F401 - re-exported
    _assign_group_id, _CHAIN_MAX_DEPTH, _M_FOLLOWUP_TYPES, _parse_iso_datetime_safe, _ROOT_TYPES, build_chain_tree,
    build_memo_template, detect_gaps, envelope, get_conflict_comparison, get_document_detail, get_file_browser_view,
    get_filtered_documents, get_memo_detail, get_operational_stats, get_quick_filter_views,
    save_memo_template_to_inbox,
)


def get_reprocess_bucket_view(bucket: str) -> list[dict]:
    """Query reprocess candidates in the error/conflict bucket."""
    if bucket not in ("error", "conflict"):
        return []

    items: list[dict] = []
    for filename in _list_bucket_files(bucket):
        path = os.path.join(_bucket_dir(bucket) or "", filename)
        reason = _extract_reason_from_sidecar(bucket, filename)
        items.append({
            "filename": filename,
            "bucket": bucket,
            "reason": reason.get("reason") or "",
            "note": reason.get("note") or "",
            "related_target_id": reason.get("related_target_id") or "",
            "updated_at": datetime.fromtimestamp(os.path.getmtime(path)).isoformat() if os.path.exists(path) else "",
        })
    return items


def requeue_file(bucket: str, filename: str) -> dict:
    """Return an error/conflict file back to inbox."""
    if bucket not in ("error", "conflict"):
        return {"success": False, "message": f"Unsupported bucket: {bucket}"}
    if not _safe_filename(filename):
        return {"success": False, "message": "Invalid filename"}

    src_dir = _bucket_dir(bucket) or ""
    src_path = os.path.join(src_dir, filename)
    if not os.path.exists(src_path):
        return {"success": False, "message": f"File not found: {filename}"}

    _move_file(filename, src_dir, db.INBOX_DIR)
    reason = _extract_reason_from_sidecar(bucket, filename)
    db.insert_event(
        f"memo:{filename}",
        "requeued",
        memo_file=filename,
        reason=reason.get("reason") or None,
        related_target_id=reason.get("related_target_id") or None,
        note=f"{bucket} -> inbox",
    )
    return {"success": True, "bucket": bucket, "filename": filename, "moved_to": "inbox"}


def reprocess_file(bucket: str, filename: str) -> dict:
    """Restore an error/conflict file to inbox and immediately apply it."""
    requeue = requeue_file(bucket, filename)
    if not requeue.get("success"):
        return {"success": False, "step": "requeue", "error": requeue.get("message", "requeue failed")}

    result = apply_file(filename)
    return {
        "success": bool(result.get("success")),
        "step": "apply",
        "bucket": bucket,
        "filename": filename,
        "apply_result": result,
    }


def apply_selected_inbox(filenames: list[str]) -> list[dict]:
    """Sequentially apply only the selected inbox files."""
    results: list[dict] = []
    seen: set[str] = set()
    for filename in filenames:
        clean = (filename or "").strip()
        if not clean or clean in seen:
            continue
        seen.add(clean)
        results.append(apply_file(clean))
    return results


# ── Preview ───────────────────────────────────────────────────────

def preview_file(filename: str) -> dict:
    result = lint_inbox_file(filename)
    if not result["valid"]:
        return {**result, "preview": None}

    header = result["header"]
    doc_type = header["type"]

    if doc_type == "CONFIRM":
        target = (header.get("target") or "").strip()
        target_exists = bool(target) and os.path.exists(os.path.join(db.INBOX_DIR, target))
        target_preview = lint_inbox_file(target) if target_exists else None
        failure_reasons: list[str] = []
        if not target:
            failure_reasons.append("target field is empty")
        elif not target_exists:
            failure_reasons.append(f"target file is not in inbox: {target}")
        elif target_preview and not target_preview.get("valid"):
            failure_reasons.append("target file failed lint")

        return {
            **result,
            "preview": {
                "action": "CONFIRM",
                "target": target,
                "target_exists": target_exists,
                "target_valid": bool(target_preview and target_preview.get("valid")),
                "target_errors": (target_preview or {}).get("errors", []),
                "target_header": (target_preview or {}).get("header", {}),
                "failure_reasons": failure_reasons,
                "note": "On CONFIRM Apply, the target memo is applied first, then the CONFIRM memo is moved to processed.",
            },
        }

    project = header["project"]
    module = (header.get("module") or "").strip()
    next_id = db.get_next_doc_id(project, module, doc_type)
    preview: dict = {
        "doc_id": next_id,
        "type": doc_type,
        "project": project,
        "module": header.get("module"),
        "group_id": (header.get("group_id") or "").strip() or None,
        "owner": (header.get("owner") or "").strip() or None,
        "priority": (header.get("priority") or "").strip().lower() or None,
        "due_date": (header.get("due_date") or "").strip() or None,
        "title": header["title"],
        "status": "open",
    }

    # If target_id is present, show link info regardless of type
    target_id = (header.get("target_id") or "").strip()
    if target_id:
        target_doc = db.get_document_by_id(target_id) if target_id else None
        preview["target_id"] = target_id
        preview["target_transition"] = (
            f"{target_id}: {target_doc['status']} → closed"
            if target_doc else
            f"{target_id}: document not found (will error on Apply)"
        )

    return {**result, "preview": preview}


# ── Apply ─────────────────────────────────────────────────────────

def apply_file(filename: str, _depth: int = 0) -> dict:
    """Numbering → DB save → inbox → processed move."""
    if _depth > 1:
        return {"success": False, "error": "CONFIRM chain depth exceeded", "filename": filename}

    if not _safe_filename(filename):
        return {"success": False, "error": "Invalid filename", "filename": filename}

    with document_write_ports.write_gate("inventory", "scope", "legacy_apply", filename=filename):
        if db.is_file_processed(filename):
            return {"success": False, "error": "File already processed", "filename": filename}

        result = lint_inbox_file(filename)
        if not result["valid"]:
            _move_to_error(filename, result["errors"])
            db.insert_event(
                f"memo:{filename}",
                "lint_failed",
                memo_file=filename,
                reason="lint_failed",
                note="; ".join(result["errors"]),
            )
            return {"success": False, "error": "Lint validation failed",
                    "errors": result["errors"], "filename": filename}

        file_hash = hashlib.sha256(result["content"].encode("utf-8")).hexdigest()
        if db.is_hash_processed(file_hash):
            return {
                "success": False,
                "error": "File already processed",
                "filename": filename,
            }

        header = result["header"]
        doc_type = header["type"]

        # ── D/DB/P/L single-item Apply blocked: must be processed via DC ──
        if doc_type in ("D", "DB", "P", "L"):
            return {
                "success": False,
                "error": f"{doc_type} type cannot be applied individually. Submit via DC (design complete).",
                "filename": filename,
            }

        # ── CONFIRM Processing ──
        if doc_type == "CONFIRM":
            target = header.get("target", "")
            if not target:
                _move_to_error(filename, ["CONFIRM memo has no target"])
                db.insert_event(
                    f"memo:{filename}",
                    "confirm_failed",
                    memo_file=filename,
                    reason="confirm_target_missing",
                    note="CONFIRM memo has no target",
                )
                return {"success": False, "error": "CONFIRM target missing", "filename": filename}

            target_path = os.path.join(db.INBOX_DIR, target)
            if not os.path.exists(target_path):
                _move_to_error(filename, [f"CONFIRM target '{target}' is not in inbox"])
                db.insert_event(
                    f"memo:{filename}",
                    "confirm_failed",
                    memo_file=filename,
                    reason="confirm_target_not_found",
                    related_doc_id=target,
                    note=f"CONFIRM target '{target}' is not in inbox",
                )
                return {"success": False, "error": f"target not found: {target}", "filename": filename}

            target_result = apply_file(target, _depth=_depth + 1)
            _move_file(filename, db.INBOX_DIR, db.PROCESSED_DIR)
            db.insert_event(
                f"memo:{filename}",
                "confirm_processed",
                memo_file=filename,
                reason="confirm_applied",
                related_doc_id=target,
                note=f"target={target}, success={target_result.get('success')}",
            )
            return {"success": target_result["success"],
                    "confirm_target": target, "target_result": target_result,
                    "filename": filename}

        # ── General Document Processing ──
        project = header["project"]
        module = (header.get("module") or "").strip()
        doc_id = db.get_next_doc_id(project, module, doc_type)
        title = header["title"]
        target_id = (header.get("target_id") or "").strip() or None
        owner = (header.get("owner") or "").strip() or None
        priority = (header.get("priority") or "").strip().lower() or None
        due_date = (header.get("due_date") or "").strip() or None

        # ── group_id: used directly from header ──
        group_id = (header.get("group_id") or "").strip() or None
        assign_warnings: list[str] = []

        # ── NR/TR: transition target document status to closed ──
        if doc_type in linter.NR_TR_TYPES:
            if not target_id:
                _move_to_error(filename, [f"{doc_type} type requires target_id"])
                db.insert_event(
                    f"memo:{filename}",
                    "apply_failed",
                    memo_file=filename,
                    reason="target_missing",
                    note=f"{doc_type} type requires target_id",
                )
                return {"success": False, "error": "target_id missing", "filename": filename}

            target_doc = db.get_document_by_id(target_id)
            if target_doc is None:
                _move_to_error(filename, [f"target_id '{target_id}' document not found"])
                db.insert_event(
                    f"memo:{filename}",
                    "apply_failed",
                    memo_file=filename,
                    reason="target_not_found",
                    related_target_id=target_id,
                    note=f"target_id '{target_id}' document not found",
                )
                return {"success": False, "error": f"target not found: {target_id}", "filename": filename}

            has_conflict, open_result_doc_ids = db.has_open_result_for_target(target_id)
            if has_conflict:
                reason = (
                    f"there are already open result documents for target '{target_id}': "
                    f"{', '.join(open_result_doc_ids)}"
                )
                _move_to_conflict(filename, reason, related_target_id=target_id)
                db.insert_event(
                    target_id,
                    "conflict_detected",
                    memo_file=filename,
                    file_hash=file_hash,
                    reason="conflict_open_result_exists",
                    related_target_id=target_id,
                    related_doc_id=",".join(open_result_doc_ids),
                    note=reason,
                )
                return {"success": False, "error": reason, "filename": filename}

            ok, msg = db.update_document_status(target_id, "closed")
            if not ok:
                _move_to_error(filename, [f"target '{target_id}' status transition failed: {msg}"])
                db.insert_event(
                    f"memo:{filename}",
                    "apply_failed",
                    memo_file=filename,
                    reason="target_transition_failed",
                    related_target_id=target_id,
                    note=msg,
                )
                return {"success": False, "error": msg, "filename": filename}

            db.insert_event(target_id, "status_changed",
                            memo_file=filename, note=f"{msg} (by {doc_type})")

        db.insert_document(
            doc_id,
            doc_type,
            project,
            module,
            title,
            target_id=target_id,
            group_id=group_id,
            owner=owner,
            priority=priority,
            due_date=due_date,
        )
        db.insert_event(doc_id, "created", memo_file=filename, file_hash=file_hash, note=f"hash:{file_hash}")

        # Directive types (DS/N/T) remain in inbox — moved to accept/reject on approval/rejection
        # Q type moves directly to accept/ after apply (T030)
        if doc_type in ("DS", "N", "T"):
            actual_filename = filename
            moved_to = "inbox"
        elif doc_type == "Q":
            # Q moves inbox→accept/ directly (T030: process/ passthrough not needed)
            actual_filename = _resolve_duplicate_filename(filename)
            if actual_filename != filename:
                src = os.path.join(db.INBOX_DIR, filename)
                tmp = os.path.join(db.INBOX_DIR, actual_filename)
                if os.path.exists(src):
                    document_write_ports.write_gate("paths", [src,tmp], lambda: os.rename(src, tmp))
            _move_file(actual_filename, db.INBOX_DIR, db.ACCEPT_DIR)
            moved_to = "accept"
        else:
            # Duplicate filename handling: append suffix if same filename exists in processed/accept
            actual_filename = _resolve_duplicate_filename(filename)
            if actual_filename != filename:
                src = os.path.join(db.INBOX_DIR, filename)
                tmp = os.path.join(db.INBOX_DIR, actual_filename)
                if os.path.exists(src):
                    document_write_ports.write_gate("paths", [src,tmp], lambda: os.rename(src, tmp))
            _move_file(actual_filename, db.INBOX_DIR, db.PROCESSED_DIR)
            moved_to = "processed"

        gap_warnings = detect_gaps(group_id) if group_id else []
        all_warnings = assign_warnings + gap_warnings

        return {
            "success": True,
            "doc_id": doc_id,
            "group_id": group_id,
            "gap_warnings": all_warnings,
            "filename": actual_filename,
            "moved_to": moved_to,
        }


def apply_all_inbox() -> list[dict]:
    """Sequentially apply all .md files in inbox."""
    results: list[dict] = []
    for filename in list_inbox_files():
        results.append(apply_file(filename))
    return results


# ── CONFIRM Scan ──────────────────────────────────────────────────────

def process_confirm_memos() -> list[dict]:
    results = []
    for filename in list_inbox_files():
        content = read_inbox_file(filename)
        if content is None:
            continue
        header, _ = linter.parse_yaml_header(content)
        if header and header.get("type") == "CONFIRM":
            results.append(apply_file(filename))
    return results


# ── Status Update ────────────────────────────────────────────────────

def change_status(
    doc_id: str,
    new_status: str,
    reason_note: str | None = None,
    related_target_id: str | None = None,
) -> dict:
    ok, msg = db.update_document_status(doc_id, new_status)
    if ok:
        reason = "rejected" if new_status == "rejected" else None
        note = msg
        if reason_note:
            note = f"{msg} | reason: {reason_note}"
        db.insert_event(
            doc_id,
            "status_changed",
            reason=reason,
            related_target_id=related_target_id,
            note=note,
        )
    return {"success": ok, "message": msg}


def update_metadata(doc_id: str, owner: str | None, priority: str | None, due_date: str | None) -> dict:
    """Manually update document operational metadata."""
    owner_norm = (owner or "").strip() or None
    priority_norm = (priority or "").strip().lower() or None
    due_date_norm = (due_date or "").strip() or None

    errors = linter.validate_metadata_values(owner_norm, priority_norm, due_date_norm)
    if errors:
        return {"success": False, "message": "; ".join(errors)}

    ok, msg = db.update_document_metadata(doc_id, owner_norm, priority_norm, due_date_norm)
    if ok:
        db.insert_event(
            doc_id,
            "metadata_updated",
            note=f"owner={owner_norm or '-'}, priority={priority_norm or '-'}, due_date={due_date_norm or '-'}",
        )
    return {"success": ok, "message": msg}


def get_conflict_history() -> dict:
    """Return the combined conflict bucket and conflict event history."""
    files = get_reprocess_bucket_view("conflict")
    conflict_events = db.get_conflict_events(200)
    return {
        "total_files": len(files),
        "files": files,
        "events": conflict_events,
    }
