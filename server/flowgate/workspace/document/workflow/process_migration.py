"""FlowGate — AC/RJ files, file migration and inbox result drafts of the process flow service.

Split out of ``process.py``, which re-exports every name defined here.
"""
from __future__ import annotations

import os
import shutil
from datetime import datetime
from typing import Any

from flowgate.infra import db
from flowgate.workspace.project.templates import provision as template_provision
from flowgate.workspace.document.core import header_lint as linter
from flowgate.workspace.project.numbering import service as numbering_service
from flowgate.workspace.document.repository.document_type_labels import get_type_name
from flowgate.workspace.document.workflow.process_constants import (
    _RULE_TEMPLATE_DIRS, NEXT_TYPE_TEMPLATE_MAP, PREFIX_SUFFIX_MAX, VR_MIGRATION_TARGET_TYPES,
)
from flowgate.workspace.document.workflow.process_helpers import (
    _find_file_in_any_bucket, _get_next_ac_sequence, _safe_filename, _slugify, document_write_ports,
)


def _render_design_template_section(
    next_type: str, req_locale: str
) -> list[str]:
    """Render the help pointer that replaces an inline design-template body (0372 set 2)."""
    return ["", template_provision.render_help_pointer(next_type, req_locale)]


def _build_self_contained_sections(
    group_id: str, project: str, module: str, priority: str,
    source_doc_id: str, next_type: str | None, locale: str = "ko",
) -> list[str]:
    """Create the self-contained sections to append to the bottom of AC/RJ documents (T014)."""
    lines: list[str] = []

    # 1. Group reference document list
    lines.extend([
        "",
        f"## Reference Documents (Group: {group_id})",
        "",
        "> Paths may change when files are moved.",
        "",
        "| doc_id | type | title | status | path |",
        "|--------|------|-------|--------|------|",
    ])
    docs = db.get_documents_by_group_id(group_id)
    for d in docs:
        doc_doc_id = d["doc_id"]
        doc_type = d["type"]
        doc_title = d.get("title", "")
        doc_status = d.get("status", "")
        memo_file = db.get_created_memo_file(doc_doc_id)
        file_path = ""
        if memo_file:
            resolved = _find_file_in_any_bucket(memo_file)
            if resolved:
                file_path = os.path.abspath(resolved)
        lines.append(f"| {doc_doc_id} | {doc_type} | {doc_title} | {doc_status} | {file_path} |")

    # 2. Next-step writing guide
    #    Design types (D/P/L/DB) carry only the authenticated help pointer; the full
    #    template body is fetched on demand (set 2). Non-design mapped
    #    types (N/NR/T/TR) keep the legacy file-path pointer.
    is_design_next = bool(next_type) and template_provision.is_design_type(next_type)
    is_legacy_mapped = bool(next_type) and next_type in NEXT_TYPE_TEMPLATE_MAP
    if is_design_next or is_legacy_mapped:
        seq_placeholder = "{seq}"
        lines.extend(["", "## Next Step", "", f"type: {next_type}"])

        if is_design_next:
            req_locale = template_provision.normalize_locale(locale)
            lines.extend(_render_design_template_section(next_type, req_locale))  # type: ignore[arg-type]
        else:
            template_name = NEXT_TYPE_TEMPLATE_MAP[next_type]  # type: ignore[index]
            template_path = ""
            for d in _RULE_TEMPLATE_DIRS:
                candidate = os.path.join(d, template_name)
                if os.path.isfile(candidate):
                    template_path = os.path.abspath(candidate)
                    break
            if not template_path:
                template_path = os.path.join(_RULE_TEMPLATE_DIRS[0], template_name)
            lines.append(f"Template: {template_path}")

        lines.extend([
            "",
            "```yaml",
            "---",
            f"type: {next_type}",
            f"doc_id: {project}-{module}-{next_type}{seq_placeholder}",
            f"project: {project}",
            f"module: {module}",
            f"group_id: {group_id}",
            f"ref: {source_doc_id}",
            "title:",
            f"priority: {priority}",
            "---",
            "```",
        ])

    # 3. Q writing guidance
    lines.extend([
        "",
        "## If you're unsure, write a Q",
        "",
        "If the next direction is unclear, do not guess—write a Q.",
        "",
        "```yaml",
        "---",
        "type: Q",
        f"doc_id: {project}-{module}-Q{{seq}}",
        f"project: {project}",
        f"module: {module}",
        f"group_id: {group_id}",
        f"ref: {source_doc_id}",
        "title:",
        "---",
        "```",
    ])

    return lines


def _create_ac_file(
    group_id: str, project: str, module: str, priority: str,
    source_doc_id: str,
    source_filename: str, source_type: str,
    locale: str = "en",
) -> dict:
    """Create an AC (approval notice) file in OutBox."""
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    target_id_val = source_doc_id
    title = f"{get_type_name(source_type, locale)} Approval"
    source_slug = _slugify(os.path.splitext(source_filename)[0]) if source_filename else _slugify(title)

    seq = _get_next_ac_sequence(project, module)
    doc_number = f"AC{seq:03d}"
    filename = f"AC{seq:03d}_{source_slug}.md"

    body_lines = [
        "# Approval Document",
        "",
        "## Approved Document Information",
        "",
        f"- Document ID: {source_doc_id}",
        f"- Document Type: {get_type_name(source_type, locale)} ({source_type})",
        f"- Original File: {source_filename or '-'}",
        "",
        "## Approver Information",
        "",
        "- Approver: FlowGate system",
        "- Approval Result: Approved",
        "",
        "## Timestamp",
        "",
        f"- Approved At: {now_str}",
    ]

    header_lines = [
        "---",
        f"group_id: {group_id}",
        "type: AC",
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

    return {"file_path": os.path.abspath(filepath), "filename": filename}


def _create_rj_file(
    group_id: str, project: str, module: str, priority: str,
    source_doc_id: str,
    source_filename: str, source_type: str,
    reject_reason: str, migration_results: list[dict],
    next_type: str | None = None,
    locale: str = "en",
) -> dict:
    """Create an RJ (rejection notice) file in OutBox."""
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    target_id_val = source_doc_id
    title = f"{get_type_name(source_type, locale)} Rejection"
    source_slug = _slugify(os.path.splitext(source_filename)[0]) if source_filename else _slugify(title)

    doc_code = numbering_service.reserve_document(
        group_id, "RJ", module=module or "none"
    )
    doc_number = doc_code
    filename = f"{doc_code}_{source_slug}.md"

    body_lines = [
        "## Rejection Details",
        "",
        f"- Rejected Target: {source_filename}",
        f"- Rejected At: {now_str}",
        "- Decision: Rejected",
        "",
        "## Reason for Rejection",
        "",
        reject_reason,
    ]

    if migration_results:
        body_lines.extend(["", "## Transfer Results", "", "| Original File | Transferred To |", "|---|---|"])
        for m in migration_results:
            body_lines.append(f"| {m.get('original', '')} | {m.get('migrated_to', '')} |")

    body_lines.extend([
        "",
        "## Notes",
        "",
        "Please deliver this rejection notice to the PL/sub-leader.",
        "Put a new proposal in InBox, or write a Q if anything is unclear.",
    ])

    # Add self-contained sections (T014)
    body_lines.extend(_build_self_contained_sections(
        group_id, project, module, priority, source_doc_id, next_type, locale,
    ))

    header_lines = [
        "---",
        f"group_id: {group_id}",
        "type: RJ",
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
            doc_id=doc_id, doc_type="RJ", project=project, module=module,
            title=title, group_id=group_id, target_id=target_id_val,
            priority=priority, status="draft", direction="outbox",
        )
    except Exception:
        if os.path.exists(filepath):
            document_write_ports.write_gate("paths", [filepath], lambda: os.remove(filepath))
        raise
    db.insert_event(doc_id, "created", memo_file=filename, reason=reject_reason)

    return {"file_path": os.path.abspath(filepath), "filename": filename}


# ── File transfer ─────────────────────────────────────────────────────────────

def _migrate_single_file(
    group_id: str, filename: str, doc_type: str,
    source_dir: str, dest_base: str,
) -> dict | None:
    """Transfer a single file to the accept/reject directory."""
    parsed = linter.parse_group_id(group_id) if group_id else None
    if not parsed:
        return None

    project = parsed["project"]
    module = parsed["module"]
    dest_dir = os.path.join(dest_base, project, module, doc_type)
    os.makedirs(dest_dir, exist_ok=True)

    seq = _get_migration_type_seq(group_id, doc_type, dest_dir)
    prefixed = _build_migration_filename(group_id, module, doc_type, seq, filename)
    final_name = _resolve_prefix_filename(dest_dir, prefixed)

    src_path = os.path.join(source_dir, filename)
    if os.path.exists(src_path):
        document_write_ports.write_gate("paths", [src_path,os.path.join(dest_dir, final_name)], lambda: shutil.move(src_path, os.path.join(dest_dir, final_name)))

    return {
        "original": filename,
        "migrated_to": os.path.abspath(os.path.join(dest_dir, final_name)),
    }


def _batch_migrate(
    group_id: str, target_files: list[dict],
    dest_base: str, action: str,
) -> dict:
    """Bulk transfer (L-002 §2-5 transaction)."""
    return document_write_ports.write_gate("inventory", "batch_migrate", group_id, target_files, dest_base, action)


def _collect_migration_targets(group_id: str) -> list[dict]:
    """Collect files targeted for bulk transfer on VR approval/rejection."""
    docs = db.get_documents_by_group_id(group_id)
    targets: list[dict] = []

    for d in docs:
        if d["type"] in VR_MIGRATION_TARGET_TYPES:
            status = d.get("status", "")
            if status in ("active", "open"):
                memo_file = db.get_created_memo_file(d["doc_id"])
                if memo_file:
                    source_dir = _locate_file(memo_file)
                    if source_dir:
                        targets.append({
                            "filename": memo_file,
                            "doc_type": d["type"],
                            "source_dir": source_dir,
                        })

    return targets


def _locate_file(filename: str) -> str | None:
    """Find the directory where the file exists."""
    for d in [db.INBOX_DIR, db.PROCESSED_DIR, db.OUTBOX_DIR]:
        if os.path.exists(os.path.join(d, filename)):
            return d
    return None


def _build_migration_filename(
    group_id: str, module: str, doc_type: str, seq: int, original_filename: str,
) -> str:
    """Build the transferred filename (L-002 §2-4)."""
    type_seq = f"{doc_type}{seq:03d}"
    return f"{group_id}_{module}_{type_seq}_{original_filename}"


def _get_migration_type_seq(group_id: str, doc_type: str, dest_dir: str) -> int:
    """Count existing files with the same group_id+doc_type in the transfer directory and return the next seq."""
    if not os.path.exists(dest_dir):
        return 1
    prefix = f"{group_id}_"
    type_marker = f"_{doc_type}"
    count = 0
    for name in os.listdir(dest_dir):
        if name.startswith(prefix) and type_marker in name:
            count += 1
    return count + 1


def _resolve_prefix_filename(dest_dir: str, prefix_filename: str) -> str:
    """Add a suffix when a filename conflict occurs (L-002 §2-4)."""
    if not os.path.exists(os.path.join(dest_dir, prefix_filename)):
        return prefix_filename

    name_part, ext = os.path.splitext(prefix_filename)
    for suffix in range(1, PREFIX_SUFFIX_MAX + 1):
        candidate = f"{name_part}_{suffix}{ext}"
        if not os.path.exists(os.path.join(dest_dir, candidate)):
            return candidate

    raise ValueError(f"Failed to resolve filename collision: {prefix_filename} (suffix limit {PREFIX_SUFFIX_MAX} exceeded)")


def _resolve_unique_filename(dest_dir: str, filename: str) -> str:
    """Create a unique filename by adding a suffix on directory-level filename conflicts."""
    if not os.path.exists(os.path.join(dest_dir, filename)):
        return filename
    stem, ext = os.path.splitext(filename)
    for suffix in range(2, PREFIX_SUFFIX_MAX + 2):
        candidate = f"{stem}_{suffix}{ext}"
        if not os.path.exists(os.path.join(dest_dir, candidate)):
            return candidate
    raise ValueError(f"Failed to resolve filename collision: {filename} (suffix limit {PREFIX_SUFFIX_MAX + 1} exceeded)")


def _create_inbox_result_file(
    group_id: str, project: str, module: str, priority: str,
    source_doc_id: str, source_title: str,
    result_type: str, result_label: str,
    reject_reason: str = "",
    locale: str = "en",
) -> str:
    """Automatically create the VR or RJ result file in inbox after V (review request) approval/rejection."""
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    type_label = get_type_name(result_type, locale)
    title = f"{source_title} — {type_label}"

    filename = f"{result_type}_{_slugify(title)}.md"

    body_lines = [
        f"## {type_label}",
        "",
        f"- Target Document: {source_doc_id}",
        f"- Title: {source_title}",
        f"- Result: {result_label}",
        f"- Processed At: {now_str}",
    ]
    if reject_reason:
        body_lines.extend(["", "## Reason for Rejection", "", reject_reason])

    header_lines = [
        "---",
        f"group_id: {group_id}",
        f"type: {result_type}",
        f"project: {project}",
        f"module: {module}",
        f"title: {title}",
        f"priority: {priority}",
        f"target_id: {source_doc_id}",
        "next:",
        "---",
        "",
    ]
    content = "\n".join(header_lines) + "\n".join(body_lines) + "\n"

    os.makedirs(db.INBOX_DIR, exist_ok=True)
    filepath = os.path.join(db.INBOX_DIR, filename)
    with document_write_ports.write_paths([filepath]), open(filepath, "w", encoding="utf-8") as f:
        f.write(content)

    return filename


def _create_auto_result_inbox_draft(
    *,
    group_id: str,
    project: str,
    module: str,
    priority: str,
    source_doc_id: str,
    source_type: str,
    source_title: str,
    result_type: str,
    locale: str = "en",
) -> dict[str, str]:
    """Automatically create the NR/TR result draft in inbox after N/T approval."""
    os.makedirs(db.INBOX_DIR, exist_ok=True)

    result_label = get_type_name(result_type, locale)
    safe_priority = priority if priority in linter.VALID_PRIORITIES else "medium"
    title = f"{source_title} — {result_label} Draft"
    if len(title) > linter.TITLE_MAX_LEN:
        title = title[:linter.TITLE_MAX_LEN]

    base_filename = f"{result_type}_{_slugify(source_doc_id + '_' + source_title)}.md"
    filename = _resolve_unique_filename(db.INBOX_DIR, base_filename)

    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    source_type_label = get_type_name(source_type, locale)
    body_lines = [
        f"## {result_label} Draft Instructions",
        "",
        f"- Target Instruction Document: {source_doc_id} ({source_type_label})",
        f"- Target Title: {source_title}",
        f"- Approved At: {now_str}",
        "",
        "## Result Summary",
        "",
        "- Summarize the work/investigation performed.",
        "- State the rationale for decisions and any remaining risks.",
        "",
        "## Pre-submission Checklist",
        "",
        "- Confirm that all required template fields are filled out.",
        "- Attach related deliverables/links in the body if needed.",
        "",
        "> After writing, you can Apply once lint passes.",
    ]

    header_lines = [
        "---",
        f"group_id: {group_id}",
        f"type: {result_type}",
        f"project: {project}",
        f"module: {module}",
        f"title: {title}",
        f"priority: {safe_priority}",
        f"target_id: {source_doc_id}",
        "next: V",
        "---",
        "",
    ]
    content = "\n".join(header_lines) + "\n".join(body_lines) + "\n"

    filepath = os.path.join(db.INBOX_DIR, filename)
    with document_write_ports.write_paths([filepath]), open(filepath, "w", encoding="utf-8") as f:
        f.write(content)

    return {
        "filename": filename,
        "file_path": os.path.abspath(filepath),
    }


def _cleanup_related_outbox_files(source_doc: dict[str, Any], source_filename: str) -> list[str]:
    """Clean up only the OutBox source files corresponding to the currently processed document and its direct target document."""
    candidates: list[tuple[str, str, str]] = []
    source_group_id = (source_doc.get("group_id") or "").strip()
    source_type = (source_doc.get("type") or "").strip()
    source_doc_id = (source_doc.get("doc_id") or "").strip()
    target_doc_id = (source_doc.get("target_id") or "").strip()

    if source_filename:
        candidates.append((source_filename, source_group_id, source_type))

    if source_doc_id:
        source_created_file = db.get_created_memo_file(source_doc_id)
        if source_created_file:
            candidates.append((source_created_file, source_group_id, source_type))

    if target_doc_id:
        target_doc = db.get_document_by_id(target_doc_id)
        target_created_file = db.get_created_memo_file(target_doc_id)
        if target_created_file:
            candidates.append((
                target_created_file,
                (target_doc or {}).get("group_id", ""),
                (target_doc or {}).get("type", ""),
            ))

    cleaned_files: list[str] = []
    seen: set[tuple[str, str, str]] = set()
    for filename, expected_group_id, expected_type in candidates:
        key = (filename, expected_group_id, expected_type)
        if key in seen:
            continue
        seen.add(key)
        removed = _cleanup_outbox_file(
            filename=filename,
            expected_group_id=expected_group_id,
            expected_type=expected_type,
        )
        if removed:
            cleaned_files.append(removed)

    return cleaned_files


def _cleanup_outbox_file(filename: str, expected_group_id: str = "", expected_type: str = "") -> str:
    """Clean up one matching OutBox file and return the removed absolute path."""
    if not filename or not _safe_filename(filename):
        return ""

    path = os.path.join(db.OUTBOX_DIR, filename)
    if not os.path.isfile(path):
        return ""

    try:
        with open(path, "r", encoding="utf-8") as f:
            content = f.read()
        header, _ = linter.parse_yaml_header(content)
    except Exception:
        return ""

    if not header:
        return ""
    if expected_group_id and (header.get("group_id") or "") != expected_group_id:
        return ""
    if expected_type and (header.get("type") or "") != expected_type:
        return ""

    document_write_ports.write_gate("paths", [path], lambda: os.remove(path))
    return os.path.abspath(path)
