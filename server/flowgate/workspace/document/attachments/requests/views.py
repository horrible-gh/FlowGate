"""Views of AI attachment upload requests: the screen rows, the AI result, and preview / download before the
decision.

Split out of ``service.py``, which re-exports every name defined here.
"""
from __future__ import annotations

import codecs
from pathlib import Path
from typing import Optional

from flowgate.workspace.document.attachments.repository import attachment_upload_requests as db

from flowgate.workspace.document.attachments.constants import (
    ATTACH_DEFAULT_CONTENT_TYPE,
    ATTACH_DOWNLOAD_FORCED_OCTET_TYPES,
    ATTACH_PREVIEW_MAX_BYTES,
    ATTACH_TEXT_SNIFF_BYTES,
)
from flowgate.workspace.document.attachments.naming import (
    is_executable_extension,
    rfc5987_disposition,
)
from flowgate.workspace.document.attachments.requests.staging import (
    RequestError, _IMAGE_MAGIC, _valid_id, logger, require_permission, staged_file,
)


# ── views ────────────────────────────────────────────────────────────────────

def _previewable(row: dict) -> Optional[str]:
    """A hint for the screen; the preview call itself decides from the bytes."""
    ext = Path(row.get("filename") or "").suffix.lstrip(".").lower()
    return "image" if ext in ("png", "jpg", "jpeg", "gif", "webp") else "text"


def _conflict(row: dict) -> Optional[dict]:
    """Same-name attachment already on the request's target document (at request time)."""
    doc_id = row.get("target_doc_id")
    if row.get("status") not in db.OPEN_STATUSES or not doc_id:
        return None
    from flowgate.workspace.document.attachments.registry import registry_list

    try:
        folded = (row.get("filename") or "").casefold()
        from flowgate.workspace.document.attachments.flow import rows as flow_rows
        existing_rows = flow_rows(row["target_flow_id"]) if row.get("target_node_key") == "__flow__" else registry_list(doc_id)
        for existing in existing_rows:
            name = existing.get("display_name") or existing.get("filename") or ""
            if name.casefold() == folded:
                return {"doc_id": existing.get("doc_id") or doc_id, "filename": name, "case_only": name != row.get("filename"),
                        "size": int(existing.get("size") or 0), "content_sha256": existing.get("content_sha256"),
                        "uploaded_at": existing.get("uploaded_at")}
    except Exception:
        logger.debug("conflict lookup failed", exc_info=True)
    return None


def public(row: dict, *, with_conflict: bool = True) -> dict:
    return {
        "request_id": row["request_id"], "origin": row.get("origin"), "status": row.get("status"),
        "project_id": row.get("project_id"), "flow_id": row.get("target_flow_id"),
        "node_key": row.get("target_node_key"), "target_doc_id": row.get("target_doc_id"),
        "target_title": row.get("target_title"), "source_doc_id": row.get("source_doc_id"),
        "ai_run_id": row.get("ai_run_id"), "graph_run_id": row.get("graph_run_id"),
        "provider_name": row.get("provider_name"), "requested_by": row.get("requested_by"),
        "original_filename": row.get("original_filename"), "filename": row.get("filename"),
        "size": int(row.get("size") or 0), "content_type": row.get("content_type"),
        "content_sha256": row.get("content_sha256"), "note": row.get("note"),
        "decision": row.get("decision"), "decided_by": row.get("decided_by"), "decided_at": row.get("decided_at"),
        "final_doc_id": row.get("final_doc_id"), "final_filename": row.get("final_filename"),
        "error_code": row.get("error_code"), "expires_at": row.get("expires_at"),
        "backup_expires_at": row.get("backup_expires_at"),
        "created_at": row.get("created_at"), "updated_at": row.get("updated_at"),
        "preview": _previewable(row),
        "conflict": _conflict(row) if with_conflict else None,
    }


def ai_result(row: dict) -> dict:
    """What the requesting AI gets back: stored, waiting, and that it must not wait."""
    title = row.get("target_title") or row.get("target_node_key")
    return {
        "ok": True,
        "request_id": row["request_id"],
        "status": row["status"],
        "filename": row["filename"],
        "size": int(row.get("size") or 0),
        "content_sha256": row["content_sha256"],
        "target": {"flow_id": row["target_flow_id"], "node_key": row["target_node_key"],
                   "doc_id": row.get("target_doc_id"), "title": row.get("target_title")},
        "expires_at": row.get("expires_at"),
        "message": (f"Stored and waiting for a person's approval to attach it to '{title}'. "
                    "Do not wait for the decision and do not re-send the same file: continue your work. "
                    "The decision may come after this run ends; mention the request in your reply."),
    }


def get_row(request_id: str) -> dict:
    if not _valid_id(request_id):
        raise RequestError(404, "attachment_request_not_found", "attachment request not found")
    row = db.get(request_id)
    if row is None:
        raise RequestError(404, "attachment_request_not_found", "attachment request not found")
    return row


def readable_row(request_id: str, user: dict) -> dict:
    row = get_row(request_id)
    require_permission(user, "project.document.read", row["project_id"])
    return row


def list_for_node(flow_id: str, node_key: str, user: dict, *, include_closed: bool = False) -> dict:
    from flowgate.workspace.project.repository import groups as db_groups

    group = db_groups.get_by_id(flow_id)
    if not group:
        raise RequestError(404, "attachment_target_flow_not_found", "the Flow does not exist")
    require_permission(user, "project.document.read", group.get("project_id"))
    statuses = None if include_closed else list(db.OPEN_STATUSES)
    rows = db.list_for_node(flow_id, node_key, statuses)
    return {"ok": True, "flow_id": flow_id, "node_key": node_key,
            "requests": [public(r) for r in rows], "pending": sum(1 for r in rows if r["status"] in db.OPEN_STATUSES)}


def pending_counts(flow_id: str, user: dict) -> dict:
    from flowgate.workspace.project.repository import groups as db_groups

    group = db_groups.get_by_id(flow_id)
    if not group:
        raise RequestError(404, "attachment_target_flow_not_found", "the Flow does not exist")
    require_permission(user, "project.document.read", group.get("project_id"))
    by_node = db.count_pending_by_node(flow_id)
    return {"ok": True, "flow_id": flow_id, "total": sum(by_node.values()), "by_node": by_node}


def chat_groups(doc_id: str) -> list[dict]:
    """The chat timeline block: requests of one CH grouped by run, each placed right after the
    run's (last) AI reply — the anchor a run change uses (``activity.compute(KIND_CHANGE)``)."""
    from flowgate.interaction.chat.session import activity
    from flowgate.interaction.chat.session import repository as repo

    rows = db.list_for_source_doc(doc_id)
    groups: dict[str, dict] = {}
    order: list[str] = []
    for row in rows:
        key = row.get("ai_run_id") or row["request_id"]
        if key not in groups:
            groups[key] = {"run_id": row.get("ai_run_id"), "run_start_seq": row.get("run_start_seq"), "rows": []}
            order.append(key)
        groups[key]["rows"].append(row)
    out = []
    for key in order:
        group = groups[key]
        replies: list[int] = []
        if group["run_id"]:
            try:
                replies = repo.reply_seqs(doc_id, group["run_id"])
            except Exception:
                replies = []
        seq, position, state = activity.compute(activity.KIND_CHANGE, replies, group["run_start_seq"])
        items = [public(r) for r in group["rows"]]
        out.append({
            "id": key, "run_id": group["run_id"], "anchor_seq": seq, "anchor_position": position,
            "anchor_state": state, "created_at": group["rows"][0].get("created_at"),
            "pending": sum(1 for r in group["rows"] if r["status"] in db.OPEN_STATUSES),
            "requests": items,
        })
    return out


def list_for_chat(doc_id: str, user: dict) -> dict:
    from flowgate.workspace.document.repository import documents as db_documents

    doc = db_documents.get_by_id(doc_id)
    if not doc:
        raise RequestError(404, "attachment_request_not_found", "chat document not found")
    require_permission(user, "project.document.read", doc.get("project_id"))
    return {"ok": True, "doc_id": doc_id, "groups": chat_groups(doc_id)}


# ── preview / download before the decision ──────────────────────────────────

def _image_type(head: bytes) -> Optional[str]:
    for magic, media in _IMAGE_MAGIC:
        if head.startswith(magic):
            return media
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp"
    return None


_BOMS = (
    (codecs.BOM_UTF32_LE, "utf-32"), (codecs.BOM_UTF32_BE, "utf-32"), (codecs.BOM_UTF8, "utf-8-sig"),
    (codecs.BOM_UTF16_LE, "utf-16"), (codecs.BOM_UTF16_BE, "utf-16"),
)


def preview(request_id: str, user: dict) -> dict:
    """Text up to 1 MiB (flagged when cut), or the image kind, or ``binary`` (download only).
    Never HTML: the screen shows the text as text."""
    row = readable_row(request_id, user)
    if row["status"] not in db.OPEN_STATUSES:
        raise RequestError(410, "attachment_request_closed", "the request is closed; its staged file is gone")
    path = staged_file(row)
    if not path.is_file():
        raise RequestError(410, "attachment_request_file_missing", "the staged file is gone")
    with open(path, "rb") as fh:
        data = fh.read(ATTACH_PREVIEW_MAX_BYTES + 1)
    # Fixed 1 MiB — independent of the attach_upload_max_mb system setting.
    truncated = len(data) > ATTACH_PREVIEW_MAX_BYTES
    data = data[:ATTACH_PREVIEW_MAX_BYTES]
    base = {"ok": True, "request_id": row["request_id"], "filename": row["filename"], "size": int(row["size"])}
    image = _image_type(data[:16])
    if image is not None:
        return {**base, "kind": "image", "media_type": image, "content": None, "truncated": False}
    head = data[:ATTACH_TEXT_SNIFF_BYTES]
    encoding = next((name for bom, name in _BOMS if head.startswith(bom)), None)
    if encoding is None and b"\x00" in head:
        return {**base, "kind": "binary", "media_type": None, "content": None, "truncated": False}
    for candidate in ([encoding] if encoding else []) + ["utf-8", "cp949"]:
        try:
            text = data.decode(candidate, errors="strict" if not truncated else "ignore")
        except (UnicodeDecodeError, LookupError):
            continue
        return {**base, "kind": "text", "encoding": candidate, "content": text.lstrip("﻿"),
                "truncated": truncated, "media_type": None}
    return {**base, "kind": "binary", "media_type": None, "content": None, "truncated": False}


def content(request_id: str, user: dict, inline: bool = False) -> tuple[Path, dict]:
    """(path, response meta) for the staged bytes. Served like an attachment download:
    executable / markup kinds as octet-stream, ``attachment`` disposition and ``nosniff``.
    ``inline`` only for a verified raster image."""
    row = readable_row(request_id, user)
    if row["status"] not in db.OPEN_STATUSES:
        raise RequestError(410, "attachment_request_closed", "the request is closed; its staged file is gone")
    path = staged_file(row)
    if not path.is_file():
        raise RequestError(410, "attachment_request_file_missing", "the staged file is gone")
    media = row.get("content_type") or ATTACH_DEFAULT_CONTENT_TYPE
    if media in ATTACH_DOWNLOAD_FORCED_OCTET_TYPES or is_executable_extension(row["filename"]):
        media = ATTACH_DEFAULT_CONTENT_TYPE
    disposition = rfc5987_disposition(row["filename"])
    if inline:
        with open(path, "rb") as fh:
            image = _image_type(fh.read(16))
        if image is not None:
            media = image
            disposition = "inline"
    headers = {
        "Content-Disposition": disposition,
        "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "default-src 'none'; sandbox",
        "Cache-Control": "no-store",
        "ETag": f'"sha256-{row["content_sha256"]}"',
    }
    return path, {"media_type": media, "headers": headers}
