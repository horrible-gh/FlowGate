"""questions CRUD — follows the sqloader.load pattern.

Inline SQL is prohibited. Only use SQL registered in queries.json.
"""
from __future__ import annotations

from typing import Optional

from flowgate.infra.db.connection import get_store


def get_by_q_id(q_id: str) -> Optional[dict]:
    """Return the questions row by q_id (text)."""
    store = get_store()
    return store._fetch_one(store._sql("questions.get_question_by_id"), [q_id])


def get_by_pk(pk: int) -> Optional[dict]:
    """Return the questions row by PK(id)."""
    store = get_store()
    return store._fetch_one(store._sql("questions.get_question_by_pk"), [pk])


def list_by_project(project_id: str) -> list[dict]:
    """List all Q records for the project (created_at DESC)."""
    store = get_store()
    return store._fetch_all(store._sql("questions.get_questions_by_project"), [project_id])


def list_by_project_status(project_id: str, status: str) -> list[dict]:
    """List Q records filtered by project + status (created_at DESC)."""
    store = get_store()
    return store._fetch_all(
        store._sql("questions.get_questions_by_project_status"), [project_id, status]
    )


def insert(
    q_id: str,
    project_id: Optional[str],
    title: str,
    created_by: str,
    pm_id: Optional[str],
    related_doc: Optional[str],
) -> None:
    """questions INSERT (status = pending)."""
    store = get_store()
    store._execute(
        store._sql("questions.insert_question"),
        [q_id, project_id, title, created_by, pm_id, related_doc],
    )


def get_next_count() -> int:
    """Return the current Q record count (for numbering calculation)."""
    store = get_store()
    row = store._fetch_one(store._sql("questions.get_next_q_number"), [])
    return row.get("count", 0) if row else 0


def update_status(q_id: str, status: str) -> None:
    """Update Q status (pending <-> done)."""
    store = get_store()
    store._execute(store._sql("questions.update_question_status"), [status, q_id])


# ── Document-bound container (Q/A/V) ───────────────────────

def get_container_by_doc(doc_id: str) -> Optional[dict]:
    """Return the questions container row bound to a document (doc_id), or None."""
    store = get_store()
    return store._fetch_one(store._sql("questions.get_container_by_doc"), [doc_id])


def list_open_doc_ids_by_groups(group_ids: list[str]) -> dict[str, list[str]]:
    """Return unanswered container document ids for every requested group in one read."""
    unique_group_ids = list(dict.fromkeys(group_ids))
    result = {group_id: [] for group_id in unique_group_ids}
    if not unique_group_ids:
        return result
    placeholders = ", ".join("?" for _ in unique_group_ids)
    sql = get_store()._sql("questions.list_open_doc_ids_by_groups").format(
        group_ids=placeholders,
    )
    rows = get_store()._fetch_all(sql, unique_group_ids)
    for row in rows:
        result[row["group_id"]].append(row["doc_id"])
    return result


def list_open_doc_ids_by_group(group_id: str) -> list[str]:
    """Single-group compatibility adapter over the batch unanswered-Q read."""
    return list_open_doc_ids_by_groups([group_id]).get(group_id, [])


def insert_container_for_doc(
    doc_id: str,
    project_id: Optional[str],
    title: str,
    created_by: str,
) -> None:
    """Create the per-document questions container (q_id := doc_id, status=pending).

    AI registration path passes created_by='u-system' (reserved system user).
    """
    store = get_store()
    store._execute(
        store._sql("questions.insert_container_for_doc"),
        [doc_id, doc_id, project_id, title, created_by],
    )


def list_open_items(
    project_id: Optional[str] = None, access: tuple[str, list] = ("", [])
) -> list[dict]:
    """List unanswered items across documents (aggregates 'open queries', the design).

    project_id=None → all projects; otherwise scoped to that project. ``access`` limits the
    rows to readable projects: an SQL condition on ``d.project_id``
    (``rbac.access.member_permission_clause``) with its parameters.
    Each row: {doc_id, seq, title, type_code} plus the document's project and Flow
    (project_id, project_name, group_id, group_title) and who asked (asker_kind,
    asker_ai_run_id). type_code is the host document's
    type (so the dashboard can open the real document, not a Q-tree viewer).

    Exclusions mirror the dashboard's terminal-group definition
    (services.dashboard_service._fetch_terminal_group_ids): a question is dropped
    when its GROUP has completed its workflow — i.e. the group's root R/B document
    reached doc_review_status='wf_done', or the group carries a DC discard record —
    or when the group is manually closed (status CLOSED/DISCARDED, closed_at set,
    or deleted_at set) or archived, itself or with the module it is in (it comes back
    when that is restored). Keying the wf_done exclusion off the group root rather than
    the individual host document is what suppresses questions that live on a
    non-root child doc (e.g. a T/N whose review is merely 'approved') inside an
    already-completed group. A root a later root of the other kind (R/B) took over is history
    and completes nothing.
    """
    clause, params = access
    store = get_store()
    return store._fetch_all(
        store._sql("questions.list_open_items_by_project").format(access_clause=clause),
        [project_id, project_id, *params],
    )
