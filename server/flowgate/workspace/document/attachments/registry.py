"""Attachment metadata queries.

Uses the same shape as the other DB submodules
(``get_store()._fetch_one/_fetch_all/_execute`` with ``?`` placeholders), so the dialect
translator rewrites these for MySQL/PostgreSQL exactly as it does everywhere else.

This is the only persistent store for attachment metadata.
"""
from __future__ import annotations

from typing import Optional

from flowgate.infra.db.connection import get_store, now_iso


def registry_get(doc_id: str, filename: str) -> Optional[dict]:
    """Exact match, case included. Uses ux_attachments_doc_filename."""
    return get_store()._fetch_one(
        "SELECT * FROM attachments WHERE doc_id = ? AND filename = ?",
        [doc_id, filename],
    )


def registry_has(doc_id: str, filename: str) -> bool:
    """Cheap pre-exclusion during dedupe."""
    row = get_store()._fetch_one(
        "SELECT 1 AS present FROM attachments WHERE doc_id = ? AND filename = ? LIMIT 1",
        [doc_id, filename],
    )
    return row is not None


def registry_has_same(doc_id: str, content_sha256: str) -> bool:
    """Makes re-running the legacy migration idempotent."""
    row = get_store()._fetch_one(
        "SELECT 1 AS present FROM attachments WHERE doc_id = ? AND content_sha256 = ? LIMIT 1",
        [doc_id, content_sha256],
    )
    return row is not None


def registry_count(doc_id: str, *, without_evidence: bool = False) -> int:
    """Count attachments for the per-document ceiling. ``without_evidence`` leaves test evidence rows out."""
    sql = "SELECT COUNT(*) AS cnt FROM attachments WHERE doc_id = ?"
    if without_evidence:
        sql += " AND (test_evidence IS NULL OR test_evidence = '')"
    row = get_store()._fetch_one(sql, [doc_id])
    return int(row["cnt"]) if row else 0


def registry_list(doc_id: str) -> list[dict]:
    """list order: uploaded_at ASC, then filename ASC.

    That is exactly ``idx_attachments_doc_uploaded``'s column order, so the index returns
    the rows already sorted.
    """
    return get_store()._fetch_all(
        "SELECT * FROM attachments WHERE doc_id = ? ORDER BY uploaded_at ASC, filename ASC",
        [doc_id],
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
        "INSERT INTO attachments "
        "(doc_id, original_filename, filename, file_path, size, content_type, "
        " content_sha256, uploaded_by, uploaded_at, is_legacy_migrated, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            doc_id,
            original_filename,
            filename,
            file_path,
            int(size),
            content_type,
            content_sha256,
            uploaded_by,
            uploaded_at or now,
            1 if is_legacy_migrated else 0,
            now,
        ],
    )

    if test_evidence is not None:
        st._execute("UPDATE attachments SET test_evidence = ? WHERE doc_id = ? AND filename = ?",
                    [test_evidence, doc_id, filename])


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
    change of the same attachment makes this a no-op (0) instead of a lost update.
    """
    st = store or get_store()
    return st._execute_affected(
        "UPDATE attachments SET original_filename = ?, size = ?, content_type = ?, content_sha256 = ?, "
        "uploaded_by = ?, uploaded_at = ? WHERE doc_id = ? AND filename = ? AND content_sha256 = ?",
        [original_filename, int(size), content_type, content_sha256, uploaded_by, uploaded_at,
         doc_id, filename, expected_sha256],
    )


def registry_set_test_evidence(doc_id: str, filename: str, test_evidence: str, uploaded_at: str) -> None:
    """A kept evidence file reused by a later upload: the tag takes the new attempt and ``uploaded_at`` the reuse."""
    get_store()._execute("UPDATE attachments SET test_evidence = ?, uploaded_at = ? WHERE doc_id = ? AND filename = ?",
                         [test_evidence, uploaded_at, doc_id, filename])


def registry_delete(doc_id: str, filename: str) -> None:
    """Delete an attachment registry row."""
    get_store()._execute(
        "DELETE FROM attachments WHERE doc_id = ? AND filename = ?", [doc_id, filename]
    )


def attachment_registry_paths(project_id: str) -> set[str]:
    """Return every registered attachment path in one project.

    The numbering scan joins this in so a registered attachment is an owned file rather
    than an orphan. Batch query, never on a hot path.
    """
    rows = get_store()._fetch_all(
        "SELECT a.file_path AS file_path FROM attachments a "
        "JOIN documents d ON d.doc_id = a.doc_id WHERE d.project_id = ?",
        [project_id],
    )
    return {r["file_path"] for r in rows if r.get("file_path")}
