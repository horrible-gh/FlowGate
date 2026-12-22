"""Uploads to a Flow: the files of a multipart form that outgrow the memory go to the Flow's run folders.

FastAPI reads the form before a route's dependencies and handler, and Starlette's parser spools a large file to the
host's temp folder. A route of ``FlowUploadRoute`` marked with ``of_flow`` spools it in that Flow's ``tmp_root``
instead; a request of no known Flow is read as before, and one whose Flow has no folder to tell fails before its form is
read. The folders are gone once the handler has ended, also when it refused or failed.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Callable, Optional

import anyio
import anyio.to_thread
from fastapi.routing import APIRoute
from starlette.exceptions import HTTPException
from starlette.formparsers import MultiPartException, MultiPartParser
from starlette.requests import Request

from flowgate.delivery.gate import run_folders
from flowgate.infra.db.resilience import unavailable

_log = logging.getLogger(__name__)


def of_flow(find: Callable[[Request], Optional[dict]]):
    """Mark an upload endpoint: ``find(request)`` answers a stored row with the Flow's ``project_id`` and ``group_id``,
    or None. It runs in a worker thread, before the form is read."""
    def mark(endpoint):
        endpoint.upload_flow = find
        return endpoint
    return mark


def _tmp_root(request: Request, find: Callable[[Request], Optional[dict]]) -> Optional[Path]:
    """The ``tmp_root`` of the request's Flow, or None when it names no known Flow.

    Raises when the database cannot answer or the folder of a known Flow cannot be told: no other place is used.
    """
    try:
        flow = find(request)
    except Exception as exc:
        if unavailable(exc):
            raise
        _log.warning("the Flow of an upload could not be told: path=%s", request.url.path, exc_info=True)
        return None
    if not flow or not flow.get("group_id"):
        return None
    return run_folders.tmp_root(flow["project_id"], flow["group_id"])


def _is_multipart(request: Request) -> bool:
    return request.headers.get("content-type", "").split(";", 1)[0].strip().lower() == "multipart/form-data"


class _Parser(MultiPartParser):
    def __init__(self, headers, stream, root: Path, spools: list, **limits):
        super().__init__(headers, stream, **limits)
        self._root, self._spools = root, spools

    def on_headers_finished(self) -> None:
        super().on_headers_finished()
        upload = self._current_part.file
        if upload is not None:
            upload.file = run_folders.Spool(self._root, "upload", upload.file._max_size)
            self._spools.append(upload.file)


class _UploadRequest(Request):
    def __init__(self, request: Request, root: Path):
        super().__init__(request.scope, request.receive, request._send)
        self._root = root
        self.spools: list[run_folders.Spool] = []

    async def _get_form(self, **limits):
        if self._form is None:
            try:
                self._form = await _Parser(self.headers, self.stream(), self._root, self.spools, **limits).parse()
            except MultiPartException as exc:
                raise HTTPException(status_code=400, detail=exc.message) from exc
        return await super()._get_form(**limits)

    def close_spools(self) -> None:
        for spool in self.spools:
            spool.close()


class FlowUploadRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()
        find = getattr(self.endpoint, "upload_flow", None)
        if find is None:
            return handler

        async def answer(request: Request):
            root = await anyio.to_thread.run_sync(_tmp_root, request, find) if _is_multipart(request) else None
            if root is None:
                return await handler(request)
            upload = _UploadRequest(request, root)
            try:
                return await handler(upload)
            finally:
                if upload.spools:
                    with anyio.CancelScope(shield=True):
                        await anyio.to_thread.run_sync(upload.close_spools)
        return answer
