"""FlowGate — Internal helpers of the process flow service: file lookup, labels, headers and group notes.

Split out of ``process.py``, which re-exports every name defined here.
"""
from __future__ import annotations
from flowgate.flow.graph.ports import card_document_ports as document_write_ports

import os
import re
from typing import Any

from flowgate.infra import db
from flowgate.workspace.document.core import header_lint as linter
from flowgate.infra.storage import paths as storage_paths
from flowgate.workspace.document.repository.document_type_labels import get_type_name
from flowgate.workspace.document.workflow.process_constants import (
    APPROVABLE_TYPES, GROUP_ACTION_REASON_OPTIONS, REVIEW_REQUEST_TYPES, TYPE_ACTIONS,
)


# ── Filename safety ───────────────────────────────────────────────────────────

def _safe_filename(filename: str) -> bool:
    return ".." not in filename and "/" not in filename and "\\" not in filename


# ── Internal helpers ──────────────────────────────────────────────────────────

def _slugify(text: str) -> str:
    """Convert a title into a filename-safe form."""
    text = text.strip().lower()
    text = re.sub(r"[\s-]+", "_", text)
    text = re.sub(r"[^a-z0-9_]", "", text)
    text = re.sub(r"_+", "_", text).strip("_")
    return text[:50] or "untitled"


def _resolve_storage_path(file_path: str) -> str | None:
    """Resolve a stored path (relative / '/storage/...' / legacy absolute) to a real OS path.

    Delegates to the unified storage.paths.resolve_storage_path,
    which returns only existing files inside the storage jail. The sole caller
    (build_clipboard_text) re-checks existence, so a None for a missing file is
    behaviour-equivalent to the previous best-effort normpath.
    """
    if not file_path:
        return None
    resolved = storage_paths.resolve_storage_path(file_path)
    return str(resolved) if resolved is not None else None


def _find_file_in_reject(filename: str) -> str | None:
    """Search the reject/ directory for the original filename (or transferred prefixed file)."""
    return _find_file_in_bucket_tree(db.REJECT_DIR, filename)


def _find_file_in_accept(filename: str) -> str | None:
    """Search the accept/ directory for the original filename (or transferred prefixed file)."""
    return _find_file_in_bucket_tree(db.ACCEPT_DIR, filename)


def _find_file_in_bucket_tree(base_dir: str, filename: str) -> str | None:
    """Search the transfer-bucket tree for the original filename (or prefixed file)."""
    if not filename:
        return None
    suffix = f"_{filename}"
    for root, _, files in os.walk(base_dir):
        if filename in files:
            return os.path.join(root, filename)
        for name in files:
            if name.endswith(suffix):
                return os.path.join(root, name)
    return None


def _get_reject_reason(doc_id: str) -> str:
    """Extract the rejection reason from a rejection event."""
    events = db.get_events_by_doc_id(doc_id)
    for event in events:
        if event.get("event_type") == "rejected" and event.get("reason"):
            return event["reason"]
    return ""


def _get_doc_memo_file(doc: dict) -> str | None:
    """Look up the memo filename for the document.

    For A type, also check the 'answer_generated' event (T032).
    """
    memo = db.get_created_memo_file(doc["doc_id"])
    if memo:
        return memo
    if doc.get("type") == "A":
        for ev in db.get_events_by_doc_id(doc["doc_id"]):
            if ev.get("event_type") == "answer_generated" and ev.get("memo_file"):
                return ev["memo_file"]
    return None


def _strip_status_header_inplace(file_path: str) -> None:
    """Remove the status line from the YAML header before re-inserting."""
    with document_write_ports.write_paths([file_path]):
        with open(file_path, "r", encoding="utf-8") as f:
            lines = f.readlines()

        if not lines or lines[0].strip() != "---":
            return

        closing_index = -1
        for idx in range(1, len(lines)):
            if lines[idx].strip() == "---":
                closing_index = idx
                break
        if closing_index == -1:
            return

        header_lines = lines[1:closing_index]
        filtered_lines = [
            line for line in header_lines
            if not re.match(r"^\s*status\s*:", line)
        ]
        if len(filtered_lines) == len(header_lines):
            return

        with document_write_ports.write_paths([file_path]), open(file_path, "w", encoding="utf-8") as f:
            f.writelines([lines[0], *filtered_lines, *lines[closing_index:]])


def _build_status_label(doc_status: str, location_key: str) -> str:
    """Create the status label displayed in the group detail UI."""
    status = (doc_status or "").strip().lower()
    if status == "accepted":
        return "Accepted"
    if status == "rejected":
        return "Rejected"
    if status == "cancelled":
        return "Cancelled"
    if status == "closed":
        return "Closed"
    if status in ("open", "active"):
        return "Open" if location_key == "inbox" else "Open (In Progress)"
    if not status:
        return "Unknown"
    return status


def _build_next_action_label(doc_type: str, doc_status: str, locale: str = "en") -> str:
    """Create the next-action label displayed in the group detail UI."""
    status = (doc_status or "").strip().lower()
    if status == "rejected":
        return "Review the rejection reason, then resume or rework"
    if status == "cancelled":
        return "Resubmit/discard/direct edit, then continue follow-up work"
    if status in ("accepted", "closed"):
        return "Proceed to the next step or confirm closure"
    if status not in ("open", "active"):
        return "Status check required"
    if doc_type == "Q":
        return "Draft Response"
    if doc_type in REVIEW_REQUEST_TYPES:
        return "Create a review request or approve/reject"
    if doc_type in APPROVABLE_TYPES:
        return "Process approval/rejection"
    return "Awaiting Next Action"


def _find_file_location_in_any_bucket(filename: str) -> tuple[str | None, str]:
    """Find the file and its location in inbox/processed/outbox/accept/reject/cancelled."""
    if not filename:
        return None, "missing"

    direct_buckets = [
        ("inbox", db.INBOX_DIR),
        ("processed", db.PROCESSED_DIR),
        ("outbox", db.OUTBOX_DIR),
        ("cancelled", db.CANCELLED_DIR),
        ("accept", db.ACCEPT_DIR),
        ("reject", db.REJECT_DIR),
    ]
    for bucket, folder in direct_buckets:
        path = os.path.join(folder, filename)
        if os.path.exists(path):
            return path, bucket

    suffix = f"_{filename}"
    for root, _, files in os.walk(db.ACCEPT_DIR):
        for name in files:
            if name == filename or name.endswith(suffix):
                return os.path.join(root, name), "accept"
    for root, _, files in os.walk(db.REJECT_DIR):
        for name in files:
            if name == filename or name.endswith(suffix):
                return os.path.join(root, name), "reject"
    for root, _, files in os.walk(db.CANCELLED_DIR):
        for name in files:
            if name == filename or name.endswith(suffix):
                return os.path.join(root, name), "cancelled"

    return None, "missing"


def _find_file_in_any_bucket(filename: str) -> str | None:
    """Find the file in inbox/processed/outbox/accept/reject and return the real path."""
    path, _ = _find_file_location_in_any_bucket(filename)
    return path


def _read_file_from_any_bucket(filename: str) -> str | None:
    """Find and read the file in inbox/processed/outbox/accept."""
    path = _find_file_in_any_bucket(filename)
    if path:
        with open(path, "r", encoding="utf-8") as f:
            return f.read()
    return None


def _split_header_and_body(content: str) -> tuple[dict | None, str]:
    header, _ = linter.parse_yaml_header(content)
    stripped = content.strip()
    if not stripped.startswith("---"):
        return header, stripped
    end_idx = stripped.find("---", 3)
    if end_idx == -1:
        return header, stripped
    body = stripped[end_idx + 3:].strip()
    return header, body


def _parse_questions(content: str) -> list[str]:
    """Extract questions from '### Q' sections in a Q document body."""
    _, body = _split_header_and_body(content)
    questions: list[str] = []
    current_lines: list[str] = []
    in_q_section = False
    for line in body.split("\n"):
        if line.strip() == "### Q":
            if in_q_section:
                q_text = "\n".join(current_lines).strip()
                if q_text:
                    questions.append(q_text)
            current_lines = []
            in_q_section = True
        elif line.strip() == "### A" and in_q_section:
            q_text = "\n".join(current_lines).strip()
            if q_text:
                questions.append(q_text)
            current_lines = []
            in_q_section = False
        elif in_q_section:
            current_lines.append(line)
    if in_q_section:
        q_text = "\n".join(current_lines).strip()
        if q_text:
            questions.append(q_text)
    return questions


def _group_documents_with_actions(docs: list[dict], is_inbox: bool, locale: str = "en") -> dict:
    """Group the document list by group_id and assign actions by type."""
    group_map: dict[str, dict] = {}
    for d in docs:
        gid = d.get("group_id") or "(ungrouped)"
        if gid not in group_map:
            group_obj = db.get_group(gid) if gid != "(ungrouped)" else None
            group_map[gid] = {
                "group_id": gid,
                "group_status": (group_obj or {}).get("status", ""),
                "documents": [],
            }

        doc_type = d.get("type", "")
        memo_file = db.get_created_memo_file(d["doc_id"])
        resolved_file_path = _find_file_in_any_bucket(memo_file) if memo_file else None

        item = {
            "doc_id": d["id"],
            "doc_id_str": d["doc_id"],
            "type": doc_type,
            "type_label": get_type_name(doc_type, locale),
            "title": d.get("title", ""),
            "priority": d.get("priority", ""),
            "status": d.get("status", ""),
            "next": d.get("next", ""),
            "created_at": d.get("created_at", ""),
            "file_path": (
                os.path.abspath(resolved_file_path)
                if resolved_file_path else ""
            ),
        }

        if is_inbox:
            item["actions"] = TYPE_ACTIONS.get(doc_type, [])

        group_map[gid]["documents"].append(item)

    return {"groups": list(group_map.values())}


def _normalize_group_reason_option(reason_option: str) -> tuple[str, str]:
    """Normalize the option value for group close/discard reasons."""
    option_map = {
        item["value"]: item["label"]
        for item in GROUP_ACTION_REASON_OPTIONS
    }
    key = (reason_option or "").strip()
    if key in option_map:
        return key, option_map[key]
    return "other", option_map["other"]


def _get_group_action_reason_label(reason_value: str) -> str:
    """Convert the group close/discard reason value into a display label."""
    return _normalize_group_reason_option(reason_value)[1] if reason_value else ""


def _build_group_event_label(event_type: str) -> str:
    """Return the display label for a group event type."""
    return {
        "group_closed": "Group Closed",
        "group_disposed": "Group Disposed",
    }.get(event_type, event_type)


def _build_group_action_note(
    *,
    action_label: str,
    at: str,
    reason_value: str,
    reason_label: str,
    reason_detail: str,
    warning: str,
) -> str:
    """Build the note string for a group close/discard event."""
    lines = [
        f"{action_label}: {at}",
        f"Reason option: {reason_label} ({reason_value})",
    ]
    if reason_detail:
        lines.append(f"Detailed reason: {reason_detail}")
    if warning:
        lines.append(f"Note: {warning}")
    return "\n".join(lines)


def _can_close_group(group_id: str, docs: list[dict]) -> tuple[bool, str]:
    """Determine whether the group can be closed (L-002 §3)."""
    tr_docs = [d for d in docs if d.get("type") == "TR"]
    if not tr_docs:
        return False, "There are no TR documents in the group"

    for tr in tr_docs:
        status = tr.get("status", "")
        if status not in ("accepted", "closed", "rejected"):
            return False, f"There is an incomplete TR: {tr.get('doc_id', '')}"

    return True, ""


def _read_memo_header(path: str) -> dict[str, Any] | None:
    """Read the YAML header of a memo file."""
    try:
        with open(path, "r", encoding="utf-8") as f:
            content = f.read()
    except OSError:
        return None

    header, _ = linter.parse_yaml_header(content)
    return header


def _get_next_ac_sequence(project: str, module: str) -> int:
    """Calculate the next AC sequence number, including AC items not yet recorded in the DB."""
    max_seq = db.get_next_number(project, module, "AC") - 1
    filename_pattern = re.compile(r"^AC\d+_.*\.md$", re.IGNORECASE)

    for base_dir in (db.OUTBOX_DIR, db.ACCEPT_DIR):
        if not os.path.exists(base_dir):
            continue
        for root, _, files in os.walk(base_dir):
            for name in files:
                if not filename_pattern.match(name):
                    continue

                header = _read_memo_header(os.path.join(root, name))
                if not header or str(header.get("type") or "").strip() != "AC":
                    continue
                if str(header.get("project") or "").strip() != project:
                    continue
                if str(header.get("module") or "").strip() != module:
                    continue

                match = re.fullmatch(r"AC(\d+)", str(header.get("doc_number") or "").strip())
                if match:
                    max_seq = max(max_seq, int(match.group(1)))

    return max_seq + 1
