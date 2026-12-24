"""Attachment metadata queries.

Uses the same shape as the other DB submodules: SQLAlchemy Core statements run by
``get_store()._fetch_one/_fetch_all/_execute``.

This is the only persistent store for attachment metadata.
"""
from __future__ import annotations

from typing import Optional

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store, now_iso

_a = tables.attachments.c
_d = tables.documents.c


def registry_get(doc_id: str, filename: str) -> Optional[dict]:
    """Exact match, case included. Uses ux_attachments_doc_filename."""
    return get_store()._fetch_one(
        sa.select(tables.attachments).where(_a.doc_id == doc_id, _a.filename == filename)
    )


def registry_has(doc_id: str, filename: str) -> bool:
    """Cheap pre-exclusion during dedupe."""
    row = get_store()._fetch_one(
        sa.select(_a.id).where(_a.doc_id == doc_id, _a.filename == filename).limit(1)
    )
    return row is not None


def registry_count(doc_id: str, *, without_evidence: bool = False) -> int:
    """Count attachments for the per-document ceiling. ``without_evidence`` leaves test evidence rows out."""
    conditions = [_a.doc_id == doc_id]
    if without_evidence:
        conditions.append(sa.or_(_a.test_evidence.is_(None), _a.test_evidence == ""))
    row = get_store()._fetch_one(
        sa.select(sa.func.count().label("cnt")).select_from(tables.attachments).where(*conditions)
    )
    return int(row["cnt"]) if row else 0


def registry_list(doc_id: str) -> list[dict]:
    """list order: uploaded_at ASC, then filename ASC.

    That is exactly ``idx_attachments_doc_uploaded``'s column order, so the index returns
    the rows already sorted.
    """
    return get_store()._fetch_all(
        sa.select(tables.attachments).where(_a.doc_id == doc_id)
        .order_by(_a.uploaded_at.asc(), _a.filename.asc())
    )


def registry_insert(
    *,
    doc_id: str,
    original_filename: str,
    filename: str,
    file_path: str,
    size: int,
    content_type: str,
    content_sha256: str,
    uploaded_by: Optional[str],
    uploaded_at: Optional[str] = None,
    is_legacy_migrated: bool = False,
    test_evidence: Optional[str] = None,
    store=None,
) -> None:
    """Insert attachment metadata.

    ``store`` lets the upload service pass the connection it already opened a transaction
    on, so a whole request's rows commit or vanish together.
    """
    st = store or get_store()
    now = now_iso()
    st._execute(
        sa.insert(tables.attachments).values(
            doc_id=doc_id,
            original_filename=original_filename,
            filename=filename,
            file_path=file_path,
            size=int(size),
            content_type=content_type,
            content_sha256=content_sha256,
            uploaded_by=uploaded_by,
            uploaded_at=uploaded_at or now,
            is_legacy_migrated=1 if is_legacy_migrated else 0,
            created_at=now,
        )
    )

    if test_evidence is not None:
        st._execute(sa.update(tables.attachments).where(_a.doc_id == doc_id, _a.filename == filename)
                    .values(test_evidence=test_evidence))


def registry_replace(
    *,
    doc_id: str,
    filename: str,
    expected_sha256: str,
    original_filename: str,
    size: int,
    content_type: str,
    content_sha256: str,
    uploaded_by: Optional[str],
    uploaded_at: str,
    store=None,
) -> int:
    """Overwrite of an approved AI attachment request.

    The row keeps its name and path (the file was replaced in place); only the content
    columns change. A compare-and-set on the content hash the person saw, so a concurrent
    change of the same attachment makes this a no-op (0) instead of a lost update. Replacing
    the file with an identical one in the second of its upload still reports 1.
    """
    st = store or get_store()
    seen = (_a.doc_id == doc_id, _a.filename == filename, _a.content_sha256 == expected_sha256)
    return st._execute_matched(
        sa.update(tables.attachments).where(*seen)
        .values(original_filename=original_filename, size=int(size), content_type=content_type,
                content_sha256=content_sha256, uploaded_by=uploaded_by, uploaded_at=uploaded_at),
        sa.select(_a.id).where(*seen)
    )


def registry_set_test_evidence(doc_id: str, filename: str, test_evidence: str, uploaded_at: str) -> None:
    """A kept evidence file reused by a later upload: the tag takes the new attempt and ``uploaded_at`` the reuse."""
    get_store()._execute(sa.update(tables.attachments).where(_a.doc_id == doc_id, _a.filename == filename)
                         .values(test_evidence=test_evidence, uploaded_at=uploaded_at))


def registry_delete(doc_id: str, filename: str) -> None:
    """Delete an attachment registry row."""
    get_store()._execute(
        sa.delete(tables.attachments).where(_a.doc_id == doc_id, _a.filename == filename)
    )


def attachment_registry_paths(project_id: str) -> set[str]:
    """Return every registered attachment path in one project.

    The numbering scan joins this in so a registered attachment is an owned file rather
    than an orphan. Batch query, never on a hot path.
    """
    rows = get_store()._fetch_all(
        sa.select(_a.file_path).select_from(tables.attachments)
        .join(tables.documents, _d.doc_id == _a.doc_id).where(_d.project_id == project_id)
    )
    return {r["file_path"] for r in rows if r.get("file_path")}
