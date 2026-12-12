"""Document attachments — storage, registry and the six request paths.

Layout, in dependency order:

  constants — every number and policy table, one copy of each
  errors — attachment error envelope and exception
  naming — sanitize / extension policy / dedupe / Content-Disposition
  registry — attachment metadata queries
  locator — the single gate: where the room is, and is this row really ours
  service — upload, list, download, delete, read, copy
  legacy — the one-off move out of the old side tree
"""
from __future__ import annotations

from flowgate.workspace.document.attachments.errors import AttachmentError, error_response, unexpected  # noqa: F401
from flowgate.workspace.document.attachments.service import (  # noqa: F401
    acopy_to_source,
    adelete_attachment,
    alist_attachments,
    aread_attachment,
    aresolve_download,
    copy_to_source,
    delete_attachment,
    list_attachments,
    read_attachment,
    resolve_download,
    upload_attachments,
)

__all__ = [
    "AttachmentError",
    "unexpected",
    "error_response",
    "upload_attachments",
    "list_attachments",
    "alist_attachments",
    "resolve_download",
    "aresolve_download",
    "delete_attachment",
    "adelete_attachment",
    "read_attachment",
    "aread_attachment",
    "copy_to_source",
    "acopy_to_source",
]
