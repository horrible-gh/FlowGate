"""FlowGate — Answer form data of the process flow service.

Split out of ``process.py``, which re-exports every name defined here.
"""
from __future__ import annotations

from flowgate.infra import db
from flowgate.infra.storage import paths as storage_paths
from flowgate.workspace.document.workflow.process_helpers import _parse_questions, _split_header_and_body


def _read_document_file(doc: dict) -> str | None:
    """Read the body file the document row points at; None when there is none."""
    path = storage_paths.resolve_storage_path(doc.get("file_path") or "", doc.get("project_id"))
    return path.read_text(encoding="utf-8") if path else None


def get_answer_form_data(doc_pk: int) -> dict | None:
    """Return the response-form data for a Q document."""
    doc = db.get_document_by_pk(doc_pk)
    if doc is None:
        return None
    if doc["type"] != "Q":
        return None

    memo_file = db.get_created_memo_file(doc["doc_id"])
    content = _read_document_file(doc)

    questions: list[dict] = []
    if content:
        q_list = _parse_questions(content)
        for i, q_text in enumerate(q_list, 1):
            questions.append({"index": i, "text": q_text})

    if not questions and content:
        _, body = _split_header_and_body(content)
        questions.append({"index": 1, "text": body.strip()})

    return {
        "doc_id": doc["id"],
        "group_id": doc.get("group_id", ""),
        "filename": memo_file or "",
        "type": "Q",
        "type_label": "Question",
        "title": doc["title"],
        "questions": questions,
    }
