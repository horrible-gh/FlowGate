"""Read-only HTTP of a card's reflections (반영결과). User JWT, document read permission (as the card merge).

    GET /api/v1/flows/{flow_id}/nodes/{node_key}/reflections                                   summary + commits
    GET /api/v1/flows/{flow_id}/nodes/{node_key}/reflections/summary                           summary only
    GET /api/v1/flows/{flow_id}/nodes/{node_key}/reflections/files/{file_id}                   before / after inline
    GET /api/v1/flows/{flow_id}/nodes/{node_key}/reflections/files/{file_id}/{side}/download   side: before | after
    GET /api/v1/flows/{flow_id}/nodes/{node_key}/reflections/zip                               every file, one zip

There is deliberately no POST / PUT / PATCH / DELETE: a reflection cannot be changed by a person or an AI.
A card whose commits cannot be checked answers 503 ``reflection_unavailable`` (never an empty list). Downloads and
the zip are streamed in chunks.
"""
from __future__ import annotations

from urllib.parse import quote

from fastapi import APIRouter, Request
from fastapi.responses import Response, StreamingResponse

from flowgate.flow.card.memos import access as legacy
from flowgate.flow.card.settings import repository as card_settings
from flowgate.delivery.report.reflection import service

router = APIRouter(prefix="/api/v1", tags=["CardReflections"])


def _card(request: Request, flow_id: str, node_key: str) -> None:
    user_id = legacy.authenticate(request)
    group = legacy.load_flow(flow_id)
    legacy.authorize(user_id, group, "read")
    if card_settings.card_node(flow_id, node_key) is None:
        raise legacy.GraphApiError(404, "node_not_found", {"flow_id": flow_id, "node_key": node_key},
                                   message="The card does not exist in this flow.")


def _file(flow_id: str, node_key: str, file_id: int) -> dict:
    row = service.file_row(flow_id, node_key, file_id)
    if row is None:
        raise legacy.GraphApiError(404, "reflection_file_not_found",
                                   {"flow_id": flow_id, "node_key": node_key, "file_id": file_id},
                                   message="The reflection file does not exist on this card.")
    return row


def _checked(flow_id: str, node_key: str, read):
    try:
        return read()
    except service.ReflectionUnavailable as exc:
        raise legacy.GraphApiError(503, "reflection_unavailable",
                                   {"flow_id": flow_id, "node_key": node_key, "reason": exc.code},
                                   message="The card's commits cannot be checked right now.") from exc


def _download(request: Request, handler):
    """Errors in the Graph envelope; success as the file itself."""
    holder: dict = {}

    def wrapped() -> dict:
        holder["response"] = handler()
        return {}

    response = legacy.run(request, wrapped)
    return holder.get("response") or response


def _headers(filename: str, size: int | None = None) -> dict:
    headers = {"Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename, safe='')}",
               "X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"}
    if size is not None:
        headers["Content-Length"] = str(size)
    return headers


def _spooled(spool, chunk: int = 1024 * 1024):
    try:
        for part in iter(lambda: spool.read(chunk), b""):
            yield part
    finally:
        spool.close()


@router.get("/flows/{flow_id}/nodes/{node_key}/reflections")
def get_reflections(flow_id: str, node_key: str, request: Request):
    def handle() -> dict:
        _card(request, flow_id, node_key)
        return _checked(flow_id, node_key, lambda: service.listing(flow_id, node_key))
    return legacy.run(request, handle)


@router.get("/flows/{flow_id}/nodes/{node_key}/reflections/summary")
def get_reflection_summary(flow_id: str, node_key: str, request: Request):
    def handle() -> dict:
        _card(request, flow_id, node_key)
        return _checked(flow_id, node_key, lambda: service.summary(flow_id, node_key))
    return legacy.run(request, handle)


@router.get("/flows/{flow_id}/nodes/{node_key}/reflections/zip")
def get_reflection_zip(flow_id: str, node_key: str, request: Request):
    def handle():
        _card(request, flow_id, node_key)
        name = f"reflections_{flow_id}_{node_key}.zip"
        spool = _checked(flow_id, node_key, lambda: service.card_zip(flow_id, node_key))
        return StreamingResponse(_spooled(spool), media_type="application/zip", headers=_headers(name))
    return _download(request, handle)


@router.get("/flows/{flow_id}/nodes/{node_key}/reflections/files/{file_id}")
def get_reflection_file(flow_id: str, node_key: str, file_id: int, request: Request):
    def handle() -> dict:
        _card(request, flow_id, node_key)
        return {"file": service.file_detail(_file(flow_id, node_key, file_id))}
    return legacy.run(request, handle)


@router.get("/flows/{flow_id}/nodes/{node_key}/reflections/files/{file_id}/{side}/download")
def download_reflection_file(flow_id: str, node_key: str, file_id: int, side: str, request: Request):
    def handle():
        _card(request, flow_id, node_key)
        if side not in ("before", "after"):
            raise legacy.invalid(request, [{"field": "path.side", "reason": "before_or_after"}])
        row = _file(flow_id, node_key, file_id)
        stream = service.file_stream(row, side)
        if stream is None:
            raise legacy.GraphApiError(404, "reflection_side_empty", {"file_id": file_id, "side": side},
                                       message="This side of the file has no content.")
        # the display name of the path's last segment (non UTF-8 bytes escaped); the file is the file_id's
        base = service.file_detail_name(row)
        stem, dot, ext = base.rpartition(".")
        name = f"{stem}.{side}.{ext}" if dot and stem else f"{base}.{side}"
        chunks, size = stream
        return StreamingResponse(chunks, media_type="application/octet-stream", headers=_headers(name, size))
    return _download(request, handle)
