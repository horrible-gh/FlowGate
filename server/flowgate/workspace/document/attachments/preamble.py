"""Shared preamble of the attachment paths: the document load, the mutation guard and the attachment object.

Split out of ``service.py``, which re-exports every name defined here.
"""
from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import Optional

from fastapi import HTTPException

from flowgate.workspace.document.attachments.constants import (
    ATTACH_DEFAULT_CONTENT_TYPE,
)

from flowgate.workspace.document.attachments.errors import AttachmentError

_O_BINARY = getattr(os, "O_BINARY", 0)


def _now_rfc3339() -> str:
    """RFC 3339 UTC."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ── shared preamble ─────────────────────────────────────────────────────────────

def load_document(doc_id: str) -> dict:
    """Load the document or raise 404 DOCUMENT_NOT_FOUND."""
    from flowgate.workspace.document.core import service as document_service

    doc = document_service.get_document(doc_id)
    if doc is None:
        raise AttachmentError(
            404, "DOCUMENT_NOT_FOUND", "Document was not found.", doc_id=doc_id
        )
    return doc


# Attachment writes are refused on an existing TR2 (see ``assert_mutable``).
_TR2_RETIRED_OPERATIONS = ("attachment upload", "attachment delete")


def assert_mutable(doc: dict, actor: Optional[dict], operation: str) -> None:
    """Enforce the shared document mutation guards.

    ``_reject_if_group_disposed`` and ``assert_group_mutation_allowed`` are the guards the
    current upload already runs; this only re-labels their failures into the
    ``DOCUMENT_NOT_MUTABLE`` envelope so every attachment error has one shape.
    Imported lazily -- ``documents.py`` imports this module, so a module-level import here
    would close the cycle.

    ``actor`` is a worker token record when this is called from the worker copy route
    (a raw source-tree mutation the same way /remote/write is) and a Console user row from
    every other caller. The two shapes need different ``MutationPrincipal`` kinds: a worker
    token maps to ``worker_principal`` so it is recognised as the SAME actor the group AI
    lease already belongs to, and ``human_principal`` only ever produces ``kind="human"``.
    Without this branch a worker mid-run -- which always holds an active lease on its own
    group -- would fail its own lease's ownership check and see every copy answer 409
    DOCUMENT_NOT_MUTABLE / group_ai_running, even though the request came from the very
    principal the lease was issued to.
    """
    from flowgate.delivery.report.tr2 import retirement
    if operation in _TR2_RETIRED_OPERATIONS and retirement.is_retired_report(doc):
        # An existing TR2 is read-only -- no attachment is added to or removed from it
        # (REST and RPC upload, delete). Copying one of its attachments out stays allowed.
        raise AttachmentError(
            retirement.http_status(), retirement.RETIRED_CODE,
            "TR2 apply proposals are retired; existing TR2 documents are read-only",
            doc_id=(doc or {}).get("doc_id"), reason=retirement.RETIRED_CODE,
        )
    from fastapi import HTTPException

    from flowgate.workspace.document.core import routes as _documents
    from flowgate.workspace.document.core.mutation_policy import (
        MutationPolicyError,
        assert_group_mutation_allowed,
        human_principal,
        worker_principal,
    )

    not_mutable = lambda reason: AttachmentError(  # noqa: E731
        409,
        "DOCUMENT_NOT_MUTABLE",
        "Attachments cannot be changed in the current group state.",
        doc_id=doc.get("doc_id"),
        reason=reason,
    )

    try:
        _documents._reject_if_group_disposed(doc)
    except HTTPException as exc:
        reason = exc.detail.get("code") if isinstance(exc.detail, dict) else "group_disposed"
        raise not_mutable(reason)

    is_worker_token = bool(actor) and "token_id" in actor and "action_scope" in actor
    principal = worker_principal(actor) if is_worker_token else human_principal(actor)
    try:
        assert_group_mutation_allowed(
            doc.get("group_id"), principal, operation
        )
    except MutationPolicyError:
        raise not_mutable("group_ai_running")


def _attachment_object(row: dict) -> dict:
    """the one attachment object every JSON API returns."""
    return {
        "doc_id": row.get("doc_id"),
        "original_filename": row.get("original_filename"),
        "filename": row.get("filename"),
        "size": int(row.get("size") or 0),
        "content_type": row.get("content_type") or ATTACH_DEFAULT_CONTENT_TYPE,
        "content_sha256": row.get("content_sha256"),
        "path": row.get("file_path"),
        "path_base": "storage",
        "uploaded_by": row.get("uploaded_by"),
        "uploaded_at": row.get("uploaded_at"),
    }
