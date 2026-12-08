"""FlowGate — DC bundle approval helpers of the process flow service.

Split out of ``process.py``, which re-exports every name defined here.
"""
from __future__ import annotations

import os
from typing import Any

from flowgate.infra import db
from flowgate.workspace.document.core import header_lint as linter
from flowgate.workspace.document.workflow.process_helpers import _get_doc_memo_file, document_write_ports
from flowgate.workspace.document.workflow.process_migration import _locate_file, _migrate_single_file


# ── DC bundle approval helpers ────────────────────────────────────────────────

def _read_dc_file_content(filename: str) -> str | None:
    """Read DC file contents from inbox or processed."""
    for directory in [db.INBOX_DIR, db.PROCESSED_DIR]:
        path = os.path.join(directory, filename)
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as f:
                return f.read()
    return None


def _normalize_approved_files(raw_files: Any) -> list[str]:
    """Normalize the approved_files header value into a filename list for display/approval."""
    if not isinstance(raw_files, list):
        return []

    normalized: list[str] = []
    for item in raw_files:
        filename = str(item).strip()
        if filename:
            normalized.append(filename)
    return normalized


def _collect_dc_artifact_memo_file_candidates(group_id: str) -> dict[str, list[str]]:
    """Collect candidate memo_file -> doc_id mappings for design artifacts within group_id."""
    memo_file_to_doc_ids: dict[str, list[str]] = {}
    for group_doc in db.get_documents_by_group_id(group_id):
        if group_doc.get("type") not in _DC_ARTIFACT_TYPES:
            continue
        memo_file = _get_doc_memo_file(group_doc)
        doc_id = (group_doc.get("doc_id") or "").strip()
        if not memo_file or not doc_id:
            continue
        doc_ids = memo_file_to_doc_ids.setdefault(memo_file, [])
        if doc_id not in doc_ids:
            doc_ids.append(doc_id)
    return memo_file_to_doc_ids


def _build_dc_artifact_memo_file_map(group_id: str) -> dict[str, str]:
    """Build a single memo_file -> doc_id mapping for design artifacts within group_id."""
    memo_file_to_doc_ids = _collect_dc_artifact_memo_file_candidates(group_id)

    ambiguous_items = {
        memo_file: doc_ids
        for memo_file, doc_ids in memo_file_to_doc_ids.items()
        if len(doc_ids) > 1
    }
    if ambiguous_items:
        details = ", ".join(
            f"{memo_file} -> {', '.join(doc_ids)}"
            for memo_file, doc_ids in sorted(ambiguous_items.items())
        )
        raise ValueError(f"doc_id mapping is ambiguous: {details}")

    return {
        memo_file: doc_ids[0]
        for memo_file, doc_ids in memo_file_to_doc_ids.items()
        if doc_ids
    }


def _make_dc_file_item(
    *,
    doc_id: str,
    file_name: str,
    reason: str = "",
    source: str,
) -> dict[str, str]:
    """Build the common item schema used to display DC approval targets."""
    return {
        "doc_id": doc_id,
        "file_name": file_name,
        "reason": reason,
        "source": source,
    }


def _build_dc_file_items(
    file_names: list[str],
    memo_file_map: dict[str, str],
    *,
    source: str,
    reason: str = "",
) -> list[dict[str, str]]:
    """Convert a filename list into a structure for displaying doc_id + file_name."""
    items: list[dict[str, str]] = []
    missing_files: list[str] = []
    for file_name in file_names:
        doc_id = memo_file_map.get(file_name)
        if not doc_id:
            missing_files.append(file_name)
            continue
        items.append(_make_dc_file_item(
            doc_id=doc_id,
            file_name=file_name,
            reason=reason,
            source=source,
        ))

    if missing_files:
        missing_text = ", ".join(missing_files)
        raise ValueError(f"Could not find a doc_id mapping: {missing_text}")
    return items


def _collect_approved_file_validation_issues(
    approved_files: list[str],
    group_id: str,
) -> list[dict[str, str]]:
    """Collect approved_files validation results into the error-item structure."""
    if not approved_files:
        return [{
            "file_name": "",
            "reason": "approved_files must specify at least one file",
            "message": "approved_files must specify at least one file",
        }]

    issues: list[dict[str, str]] = []
    group_docs = db.get_documents_by_group_id(group_id)
    group_memo_files = {
        db.get_created_memo_file(d["doc_id"])
        for d in group_docs
        if db.get_created_memo_file(d["doc_id"])
    }

    for filename in approved_files:
        if filename not in group_memo_files:
            issues.append({
                "file_name": filename,
                "reason": "No document exists in the group",
                "message": f"A file listed in approved_files does not exist: {filename}",
            })
            continue
        if _locate_file(filename) is None:
            issues.append({
                "file_name": filename,
                "reason": "File not found",
                "message": f"Could not find a file listed in approved_files: {filename}",
            })

    return issues


def _resolve_dc_error_doc_id(
    memo_file_candidates: dict[str, list[str]],
    file_name: str,
) -> tuple[str, str]:
    """Safely interpret doc_id for error display."""
    doc_ids = memo_file_candidates.get(file_name) or []
    if len(doc_ids) == 1:
        return doc_ids[0], ""
    if len(doc_ids) > 1:
        return "", "Ambiguous doc_id mapping"
    return "", ""


def _build_dc_error_file_items(
    group_id: str,
    *,
    issues: list[dict[str, str]] | None = None,
    mismatch_files: list[str] | None = None,
) -> list[dict[str, str]]:
    """Convert C4/C5 errors into the common item schema."""
    memo_file_candidates = _collect_dc_artifact_memo_file_candidates(group_id)
    items: list[dict[str, str]] = []

    for issue in issues or []:
        file_name = (issue.get("file_name") or "").strip()
        if not file_name:
            continue
        doc_id, doc_id_reason = _resolve_dc_error_doc_id(memo_file_candidates, file_name)
        reason = (issue.get("reason") or "").strip()
        if doc_id_reason:
            reason = f"{reason} / {doc_id_reason}" if reason else doc_id_reason
        items.append(_make_dc_file_item(
            doc_id=doc_id,
            file_name=file_name,
            reason=reason,
            source="error",
        ))

    for file_name in mismatch_files or []:
        normalized_name = str(file_name).strip()
        if not normalized_name:
            continue
        doc_id, doc_id_reason = _resolve_dc_error_doc_id(
            memo_file_candidates,
            normalized_name,
        )
        reason = "Not eligible for DS linkage"
        if doc_id_reason:
            reason = f"{reason} / {doc_id_reason}"
        items.append(_make_dc_file_item(
            doc_id=doc_id,
            file_name=normalized_name,
            reason=reason,
            source="error",
        ))

    return items


def _build_dc_item_payload(
    group_id: str,
    approved_files: list[str],
    extra_files: list[str] | None = None,
) -> dict[str, Any]:
    """Build the common item payload for DC approval preview/extra_found."""
    normalized_extra_files = list(extra_files or [])
    memo_file_map = _build_dc_artifact_memo_file_map(group_id)
    approved_file_items = _build_dc_file_items(
        approved_files,
        memo_file_map,
        source="yaml",
    )
    extra_file_items = _build_dc_file_items(
        normalized_extra_files,
        memo_file_map,
        source="ds_scan",
    )
    return {
        "approved_files": list(approved_files),
        "approved_file_items": approved_file_items,
        "extra_files": normalized_extra_files,
        "extra_file_items": extra_file_items,
        "bundle_files": list(approved_files) + normalized_extra_files,
        "bundle_file_items": list(approved_file_items) + list(extra_file_items),
    }


def _build_dc_approval_preview(doc: dict) -> dict[str, Any]:
    """Build the approved_files preview data used by the DC approval panel."""
    preview: dict[str, Any] = {
        "approved_files": [],
        "approved_file_items": [],
        "bundle_files": [],
        "bundle_file_items": [],
        "extra_files": [],
        "extra_file_items": [],
        "preview_error": "",
    }
    if (doc.get("type") or "") != "DC":
        return preview

    source_filename = db.get_created_memo_file(doc["doc_id"]) or ""
    if not source_filename:
        preview["preview_error"] = "DC file not found."
        return preview

    source_content = _read_dc_file_content(source_filename)
    if source_content is None:
        preview["preview_error"] = "Unable to read the DC file."
        return preview

    header, parse_err = linter.parse_yaml_header(source_content)
    if parse_err or header is None:
        preview["preview_error"] = f"Failed to parse the DC header: {parse_err}"
        return preview

    group_id = (doc.get("group_id") or "").strip()
    target_id_dc = (header.get("target_id") or "").strip()
    approved_files = _normalize_approved_files(header.get("approved_files") or [])
    try:
        preview.update(_build_dc_item_payload(group_id, approved_files))
    except ValueError as exc:
        preview["preview_error"] = str(exc)
        return preview

    val_errors = validate_approved_files(approved_files, group_id, target_id_dc)
    if val_errors:
        preview["preview_error"] = "; ".join(val_errors)
        return preview

    bundle_files, extra_files = resolve_bundle_targets(
        approved_files, target_id_dc, group_id
    )
    if not bundle_files:
        preview["preview_error"] = "Unable to find bundle target files"
        return preview

    try:
        preview.update(_build_dc_item_payload(group_id, approved_files, extra_files))
    except ValueError as exc:
        preview["preview_error"] = str(exc)
        return preview
    return preview


def validate_approved_files(
    approved_files: list[str],
    group_id: str,
    target_id: str,
) -> list[str]:
    """Validate approved_files. Return the list of error messages."""
    _ = target_id
    issues = _collect_approved_file_validation_issues(approved_files, group_id)
    return [issue["message"] for issue in issues]


def _collect_dc_ds_linked_files(target_id: str) -> list[str]:
    """Return the memo_file list of accepted design artifacts linked to the DS target."""
    if not target_id:
        return []

    ds_linked_docs = db.get_documents_by_target_id(
        target_id, types=("D", "P", "L", "DB"), statuses=("accepted",)
    )
    ds_linked_files = [
        db.get_created_memo_file(d["doc_id"])
        for d in ds_linked_docs
    ]
    return [f for f in ds_linked_files if f]


def _collect_dc_bundle_mismatch_files(
    approved_files: list[str],
    target_id: str,
) -> list[str]:
    """Return the list of files in approved_files that are not linked DS targets."""
    ds_linked_set = set(_collect_dc_ds_linked_files(target_id))
    return [filename for filename in approved_files if filename not in ds_linked_set]


def resolve_bundle_targets(
    approved_files: list[str],
    target_id: str,
    group_id: str,
) -> tuple[list[str], list[str]]:
    """Return the list of files targeted for bundle approval and the list of additionally discovered files.

    Returns:
        (bundle_files, extra_files)
        bundle_files: combined list of approved_files + extra_files
        extra_files: files additionally discovered through DS search (C3 case)
        If bundle_files is empty, it is a C5 error case (handled by the caller)
    """
    _ = group_id
    ds_linked_files = _collect_dc_ds_linked_files(target_id)

    ds_linked_set = set(ds_linked_files)

    # If an explicitly listed file is not found in the DS search result, it is a C5 case
    for filename in approved_files:
        if filename not in ds_linked_set:
            return [], []

    extra_files = [f for f in ds_linked_files if f not in set(approved_files)]
    bundle_files = list(approved_files) + extra_files
    return bundle_files, extra_files


# ── DC artifact bundle approval/rejection ─────────────────────────────────────

_DC_ARTIFACT_TYPES = {"D", "DB", "P", "L"}


def _dc_approve_artifacts(
    group_id: str,
    dc_doc_id: str,
    bundle_files: list[str],
) -> dict:
    """Bulk-approve the artifacts included in bundle_files during DC approval.

    Roll back everything if transfer fails.
    """
    return document_write_ports.write_gate("inventory", "dc_approve", group_id, dc_doc_id, bundle_files)


def _dc_reject_all_artifacts(group_id: str, reject_reason: str) -> dict:
    """When fully rejecting a DC, mark all D/DB/P/L in the group as rejected."""
    docs = db.get_documents_by_group_id(group_id)
    migration_results: list[dict] = []

    for d in docs:
        if d["type"] not in _DC_ARTIFACT_TYPES:
            continue
        status = d.get("status", "")
        if status not in ("open", "active"):
            continue

        memo_file = db.get_created_memo_file(d["doc_id"])
        if not memo_file:
            continue
        source_dir = _locate_file(memo_file)
        if not source_dir:
            continue

        mig = _migrate_single_file(group_id, memo_file, d["type"], source_dir, db.REJECT_DIR)
        db.update_document_status_by_pk(d["id"], "rejected")
        db.insert_event(d["doc_id"], "rejected", memo_file=memo_file,
                        reason=reject_reason, note="Rejected due to full DC rejection")
        if mig:
            mig["action"] = "rejected"
            migration_results.append(mig)

    return {"migration": migration_results}
