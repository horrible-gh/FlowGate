"""Document attachment routes.

Moved out of ``routes.py`` unchanged; ``routes.py`` re-exports every name.
"""
from __future__ import annotations

from typing import Optional
from fastapi import Depends, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel
from flowgate.account.identity.auth.middleware import get_current_user
from flowgate.workspace.document import attachments

from flowgate.workspace.document.core.routes_common import router
from flowgate.workspace.document.core.routes_document_support import _attachment_permission_refusal


# ── Attachments ────────────────────────────────────────────────────────────────
#
# · — the plan is the canonical contract:
#
#   POST   /documents/{doc_id}/attachments             upload (repeat `file` for many)
#   GET    /documents/{doc_id}/attachments             list
#   GET    /documents/{doc_id}/attachments/{name}      download
#   DELETE /documents/{doc_id}/attachments/{name}      delete
#   GET    /documents/{doc_id}/attachments/{name}/read read
#   POST   /documents/{doc_id}/attachments/{name}/copy copy into the source tree
#
# Everything below is a thin shell: parse, delegate to the attachment service, turn an
# AttachmentError into the the plan envelope. All judgement lives in the service, which is
# what lets the compatibility RPC and the canonical REST route share one body instead of one
# route function calling the other.

@router.post("/{doc_id}/attachments", status_code=201)
async def upload_attachment(
    doc_id: str,
    request: Request,
    file: list[UploadFile] = File(...),
    current_user: dict = Depends(get_current_user),
):
    """Upload one or more attachments to a document (P0011 §2).

    Replaces the pre-0060 body wholesale. What went away, and why (L0012 §6, "existing
    behaviour deliberately not followed"): `Path(name).name` sanitizing (lets a backslash path through on
    Linux), the single-shot epoch dedupe (two same-named parts in one request overwrote each
    other), `await file.read()` of the whole body into memory, the legacy
    `projects/*/attachments/{doc_id}` location, and the absolute `str(dest)` in the response
    (NR0003 G4).
    """
    refusal = await _attachment_permission_refusal(doc_id, current_user, "project.document.update")
    if refusal is not None:
        return refusal
    try:
        data = await attachments.upload_attachments(
            doc_id,
            list(file or []),
            current_user,
            request.headers.get("content-length"),
        )
    except attachments.AttachmentError as exc:
        return exc.response()
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001 — logged, then answered as the the plan envelope
        return attachments.unexpected(exc, operation="route:upload", doc_id=doc_id).response()
    return JSONResponse(status_code=201, content={"data": data})


@router.get("/{doc_id}/attachments")
async def list_attachments(
    doc_id: str,
    current_user: dict = Depends(get_current_user),
):
    """List a document's attachments (P0011 §3).

    A document with no attachments answers 200 and an empty array — not 404. The card draws
    its empty state from that answer.
    """
    refusal = await _attachment_permission_refusal(doc_id, current_user, "project.document.read")
    if refusal is not None:
        return refusal
    try:
        data = await attachments.alist_attachments(doc_id)
    except attachments.AttachmentError as exc:
        return exc.response()
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        return attachments.unexpected(exc, operation="route:list", doc_id=doc_id).response()
    return JSONResponse(status_code=200, content={"data": data})


@router.get("/{doc_id}/attachments/{name}")
async def download_attachment(
    doc_id: str,
    name: str,
    current_user: dict = Depends(get_current_user),
):
    """Download one attachment (P0011 §4).

    A read path, so a disposed group or a running AI run does not block it — D0010 §6-1 keeps
    the list and the download alive while the document is read-only.
    """
    refusal = await _attachment_permission_refusal(doc_id, current_user, "project.document.read")
    if refusal is not None:
        return refusal
    try:
        path, meta = await attachments.aresolve_download(doc_id, name)
    except attachments.AttachmentError as exc:
        return exc.response()
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        return attachments.unexpected(exc, operation="route:download", doc_id=doc_id).response()
    return FileResponse(
        path=str(path), media_type=meta["media_type"], headers=meta["headers"]
    )


@router.delete("/{doc_id}/attachments/{name}")
async def delete_attachment(
    doc_id: str,
    name: str,
    current_user: dict = Depends(get_current_user),
):
    """Delete one attachment — file first, then the row (P0011 §5, L0012 §2-8)."""
    refusal = await _attachment_permission_refusal(doc_id, current_user, "project.document.update")
    if refusal is not None:
        return refusal
    try:
        data = await attachments.adelete_attachment(doc_id, name, current_user)
    except attachments.AttachmentError as exc:
        return exc.response()
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        return attachments.unexpected(exc, operation="route:delete", doc_id=doc_id).response()
    return JSONResponse(status_code=200, content={"data": data})


@router.get("/{doc_id}/attachments/{name}/read")
async def read_attachment(
    doc_id: str,
    name: str,
    mode: str = Query("auto"),
    encoding: str = Query("utf-8"),
    current_user: dict = Depends(get_current_user),
):
    """Read an attachment's content instead of downloading it (P0011 §6)."""
    refusal = await _attachment_permission_refusal(doc_id, current_user, "project.document.read")
    if refusal is not None:
        return refusal
    try:
        data = await attachments.aread_attachment(doc_id, name, mode, encoding)
    except attachments.AttachmentError as exc:
        return exc.response()
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        return attachments.unexpected(exc, operation="route:read", doc_id=doc_id).response()
    return JSONResponse(status_code=200, content={"data": data})


class AttachmentCopyRequest(BaseModel):
    """P0011 §7 body. `group_id: null` means the base checkout, explicitly."""

    target_path: Optional[str] = None
    group_id: Optional[str] = None


@router.post("/{doc_id}/attachments/{name}/copy", status_code=201)
async def copy_attachment_to_source(
    doc_id: str,
    name: str,
    body: AttachmentCopyRequest,
    current_user: dict = Depends(get_current_user),
):
    """Copy an attachment into the project source tree (P0011 §7).

    Called by whoever works on the source, never by the attachment card — the approved deck
    has no copy button and D0010 §6-7 refuses to invent one.
    """
    refusal = await _attachment_permission_refusal(doc_id, current_user, "project.document.update")
    if refusal is not None:
        return refusal
    try:
        data = await attachments.acopy_to_source(
            doc_id, name, body.target_path, body.group_id, current_user
        )
    except attachments.AttachmentError as exc:
        return exc.response()
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        return attachments.unexpected(exc, operation="route:copy", doc_id=doc_id).response()
    return JSONResponse(status_code=201, content={"data": data})
