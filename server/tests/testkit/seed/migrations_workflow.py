"""Workflow sequence rows for the checks of migration 032 (``result_doc_id``) on the latest schema."""
from __future__ import annotations

STAMP = "2026-01-01T00:00:00Z"
PROJECT_ID = "p_wf"
PARENT_DOC = "wf-parent"
RESULT_DOCS = ("wf-first", "wf-second")


def _add_document(scratch, doc_id: str, seq: int) -> None:
    scratch.execute(
        "INSERT INTO documents (doc_id, project_id, module, type_code, seq, title, status, created_at, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [doc_id, PROJECT_ID, "none", "R", seq, "Result probe", "draft", STAMP, STAMP])


def seed_empty_items(scratch) -> None:
    """One sequence with three empty slots (items 1-3) and the documents that can become their results."""
    scratch.add_project(PROJECT_ID)
    for seq, doc_id in enumerate((PARENT_DOC, *RESULT_DOCS), start=1):
        _add_document(scratch, doc_id, seq)
    scratch.add_workflow_sequence(1, PARENT_DOC)
    for item_id in (1, 2, 3):
        scratch.add_workflow_item(item_id, 1, item_id)


def link_result(scratch, item_id: int, doc_id: str) -> None:
    scratch.execute("UPDATE workflow_sequence_items SET result_doc_id = ? WHERE id = ?", [doc_id, item_id])


def result_of(scratch, item_id: int):
    return scratch.query("SELECT result_doc_id FROM workflow_sequence_items WHERE id = ?",
                         [item_id])[0]["result_doc_id"]


def delete_document(scratch, doc_id: str) -> int:
    return scratch.execute("DELETE FROM documents WHERE doc_id = ?", [doc_id])
