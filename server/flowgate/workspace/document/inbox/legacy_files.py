"""Inbox file helpers of the legacy inbox service: bucket folders, file moves, inbox query and lint.

Split out of ``legacy_service.py``, which re-exports every name defined here.
"""
from __future__ import annotations
from flowgate.flow.graph.ports import card_document_ports as document_write_ports

import os
import shutil
from typing import Any

from flowgate.infra import db
from flowgate.workspace.document.core import header_lint as linter


BUCKET_DIRS = {
    "inbox": db.INBOX_DIR,
    "processed": db.PROCESSED_DIR,
    "error": db.ERROR_DIR,
    "conflict": db.CONFLICT_DIR,
}


# ── File I/O Helpers ─────────────────────────────────────────────────

def _safe_filename(filename: str) -> bool:
    """Block path traversal attacks."""
    return ".." not in filename and "/" not in filename and "\\" not in filename


def _move_file(filename: str, src_dir: str, dst_dir: str):
    with document_write_ports.write_paths([os.path.join(src_dir, filename), os.path.join(dst_dir, filename)]):
        src = os.path.join(src_dir, filename)
        dst = os.path.join(dst_dir, filename)
        if os.path.exists(src):
            os.makedirs(dst_dir, exist_ok=True)
            document_write_ports.write_gate("paths", [src,dst], lambda: shutil.move(src, dst))


def _resolve_duplicate_filename(filename: str) -> str:
    """Append a suffix like _2, _3 if the same filename exists in processed/accept."""
    name_part, ext = os.path.splitext(filename)
    exists_in_processed = os.path.exists(os.path.join(db.PROCESSED_DIR, filename))
    exists_in_accept = _file_exists_in_accept(filename)
    if not exists_in_processed and not exists_in_accept:
        return filename
    for suffix in range(2, 100):
        candidate = f"{name_part}_{suffix}{ext}"
        if not os.path.exists(os.path.join(db.PROCESSED_DIR, candidate)) and \
           not _file_exists_in_accept(candidate):
            return candidate
    raise ValueError(f"Failed to resolve duplicate filename: {filename}")


def _file_exists_in_accept(filename: str) -> bool:
    """Check whether a filename exists in the accept directory (including subdirectories)."""
    for root, _, files in os.walk(db.ACCEPT_DIR):
        if filename in files:
            return True
    return False


def _move_to_error(filename: str, errors: list[str]):
    """Move a file to error/ and create a failure reason memo."""
    with document_write_ports.write_paths([os.path.join(db.INBOX_DIR, filename), os.path.join(db.ERROR_DIR, filename), os.path.join(db.ERROR_DIR, "_error_" + filename)]):
        _move_file(filename, db.INBOX_DIR, db.ERROR_DIR)
        error_memo = os.path.join(db.ERROR_DIR, f"_error_{filename}")
        with document_write_ports.write_paths([error_memo]), open(error_memo, "w", encoding="utf-8") as f:
            f.write("---\n")
            f.write("reason: lint_failed\n")
            f.write(f"source_file: {filename}\n")
            f.write(f"created_at: {datetime.now().isoformat()}\n")
            f.write("---\n\n")
            f.write(f"# Lint Failed - {filename}\n\n")
            for e in errors:
                f.write(f"- {e}\n")


def _move_to_conflict(filename: str, reason: str, related_target_id: str | None = None):
    """Move a file to conflict/ and create a conflict reason memo."""
    with document_write_ports.write_paths([os.path.join(db.INBOX_DIR, filename), os.path.join(db.CONFLICT_DIR, filename), os.path.join(db.CONFLICT_DIR, "_conflict_" + filename)]):
        _move_file(filename, db.INBOX_DIR, db.CONFLICT_DIR)
        conflict_memo = os.path.join(db.CONFLICT_DIR, f"_conflict_{filename}")
        with document_write_ports.write_paths([conflict_memo]), open(conflict_memo, "w", encoding="utf-8") as f:
            f.write("---\n")
            f.write("reason: conflict_detected\n")
            f.write(f"source_file: {filename}\n")
            if related_target_id:
                f.write(f"related_target_id: {related_target_id}\n")
            f.write(f"created_at: {datetime.now().isoformat()}\n")
            f.write("---\n\n")
            f.write(f"# Conflict Detected - {filename}\n\n")
            f.write(f"- {reason}\n")


def _bucket_dir(bucket: str) -> str | None:
    return BUCKET_DIRS.get(bucket)


def _safe_doc_id(doc_id: str) -> bool:
    return bool(doc_id) and ".." not in doc_id and "\\" not in doc_id


def _list_bucket_files(bucket: str, include_sidecar: bool = False) -> list[str]:
    folder = _bucket_dir(bucket)
    if not folder or not os.path.exists(folder):
        return []

    files: list[str] = []
    for name in sorted(os.listdir(folder)):
        path = os.path.join(folder, name)
        if not os.path.isfile(path):
            continue
        if not name.endswith(".md"):
            continue
        if not include_sidecar and name.startswith("_"):
            continue
        files.append(name)
    return files


def _read_bucket_file(bucket: str, filename: str) -> str | None:
    folder = _bucket_dir(bucket)
    if not folder or not _safe_filename(filename):
        return None
    path = os.path.join(folder, filename)
    if not os.path.exists(path):
        return None
    with open(path, "r", encoding="utf-8") as f:
        return f.read()


def _extract_reason_from_sidecar(bucket: str, filename: str) -> dict[str, Any]:
    prefix = "_error_" if bucket == "error" else "_conflict_"
    sidecar = _read_bucket_file(bucket, f"{prefix}{filename}")
    if sidecar is None:
        return {"reason": "", "note": "", "related_target_id": ""}

    header, _ = linter.parse_yaml_header(sidecar)
    note_lines = [
        line.strip()[2:].strip()
        for line in sidecar.splitlines()
        if line.strip().startswith("- ")
    ]
    return {
        "reason": (header or {}).get("reason", ""),
        "note": "\n".join(note_lines),
        "related_target_id": (header or {}).get("related_target_id", ""),
    }


def _split_header_and_body(content: str) -> tuple[dict | None, str]:
    header, _ = linter.parse_yaml_header(content)
    stripped = content.strip()
    if not stripped.startswith("---"):
        return header, stripped

    end_idx = stripped.find("---", 3)
    if end_idx == -1:
        return header, stripped

    body = stripped[end_idx + 3 :].strip()
    return header, body


# ── Inbox Query ──────────────────────────────────────────────────────

def list_inbox_files() -> list[str]:
    """Return the list of unprocessed inbox files (excluding files already applied)."""
    if not os.path.exists(db.INBOX_DIR):
        return []
    return sorted(
        f for f in os.listdir(db.INBOX_DIR)
        if os.path.isfile(os.path.join(db.INBOX_DIR, f))
        and f.endswith(".md")
        and not db.is_file_processed(f)
    )


def read_inbox_file(filename: str) -> str | None:
    if not _safe_filename(filename):
        return None
    path = os.path.join(db.INBOX_DIR, filename)
    if not os.path.exists(path):
        return None
    with open(path, "r", encoding="utf-8") as f:
        return f.read()


# ── Lint ──────────────────────────────────────────────────────────

def lint_inbox_file(filename: str) -> dict:
    content = read_inbox_file(filename)
    if content is None:
        return {"filename": filename, "valid": False,
                "errors": ["File not found"], "header": None, "content": ""}

    allowed = db.get_allowed_projects()
    header, errors = linter.lint_file_content(content, allowed)
    return {
        "filename": filename,
        "valid": len(errors) == 0,
        "errors": errors,
        "header": header,
        "content": content,
    }


def scan_and_lint_all() -> list[dict]:
    return [lint_inbox_file(f) for f in list_inbox_files()]
