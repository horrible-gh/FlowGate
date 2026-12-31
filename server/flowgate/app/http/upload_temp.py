"""Where the app's default multipart parser keeps a file that outgrows the memory: the server's temp folder.

Every multipart request is parsed (``input_validation``), also one for a route that takes no file, and Starlette's
parser spools a large file to the host's temp folder. ``install`` replaces the parser ``Request.form`` uses with one
that keeps it as an unnamed file in ``temp_root.upload_folder()``, and closes those files when the request ends:
FastAPI leaves the form of a route without a file argument open. A route of ``FlowUploadRoute`` whose Flow is known
brings its own parser and is not affected.

This relies on names inside Starlette and ``tempfile``; the tests of the upload routes fail when they change.
"""
from __future__ import annotations

import logging
import tempfile
from contextvars import ContextVar
from typing import Optional

import starlette.requests
from fastapi import HTTPException
from starlette.formparsers import MultiPartParser

from flowgate.infra.storage import temp_root

_log = logging.getLogger(__name__)

# The files of the current request; set by ``CloseUploads``.
_spools: ContextVar[Optional[list]] = ContextVar("upload_spools", default=None)


class UploadSpool(tempfile.SpooledTemporaryFile):
    """A file kept in memory up to ``max_size``, then in the upload folder of this server."""

    def rollover(self) -> None:
        if not self._rolled and not self.closed:
            try:
                self._TemporaryFileArgs["dir"] = str(temp_root.upload_folder())
                super().rollover()
            except OSError as exc:
                _log.error("an uploaded file could not be kept in the temp folder", exc_info=True)
                # an HTTPException: FastAPI answers any other error of a form as a malformed body (400).
                raise HTTPException(status_code=500, detail="TEMP_FOLDER_UNAVAILABLE") from exc


class UploadParser(MultiPartParser):
    def on_headers_finished(self) -> None:
        super().on_headers_finished()
        upload = self._current_part.file
        if upload is not None:
            upload.file = UploadSpool(max_size=upload.file._max_size)
            spools = _spools.get()
            if spools is not None:
                spools.append(upload.file)


class CloseUploads:
    """ASGI middleware: close the files of the request's form when the request has ended, however it ended."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        spools: list = []
        token = _spools.set(spools)
        try:
            await self.app(scope, receive, send)
        finally:
            _spools.reset(token)
            for spool in spools:
                spool.close()


def install(app) -> None:
    """Make ``Request.form`` read multipart forms with ``UploadParser``; called once when the app is assembled."""
    starlette.requests.MultiPartParser = UploadParser
    app.add_middleware(CloseUploads)
