"""Document rows: legacy tree reads, linked results and per-group numbering.

Split out of ``documents``, which re-exports every name here on first use.
"""
from __future__ import annotations
import re
from typing import Optional
from flowgate.infra.db.connection import get_store
from flowgate.workspace.document.repository.documents_legacy import (
    _normalize_document_row,
    _read_target_id_from_memo_file,
    get_document_by_id,
    get_documents_by_target_id,
    get_pending_nr_tr_documents,
)


def get_latest_t_number_in_group(group_id: str) -> int:
    rows = get_store()._fetch_all(
        "SELECT doc_id FROM documents WHERE group_id = ? AND type_code = 'T'", [group_id]
    )
    max_n = 0
    for row in rows:
        m = re.match(r"^.+-T(\d+)$", row["doc_id"])
        if m:
            try:
                max_n = max(max_n, int(m.group(1)))
            except ValueError:
                continue
    return max_n


def get_latest_ds_in_group(group_id: str) -> Optional[dict]:
    return get_store()._fetch_one(
        "SELECT * FROM documents WHERE group_id = ? AND type_code = 'DS'"
        " ORDER BY id DESC LIMIT 1",
        [group_id],
    )


def get_latest_d_in_group(group_id: str) -> Optional[dict]:
    return get_store()._fetch_one(
        "SELECT * FROM documents WHERE group_id = ? AND type_code = 'D'"
        " ORDER BY id DESC LIMIT 1",
        [group_id],
    )


def get_docs_for_tree_by_group(group_id: str) -> list[dict]:
    return get_store()._fetch_all(
        "SELECT * FROM documents WHERE group_id = ? ORDER BY doc_id DESC", [group_id]
    )


# Columns the document tree actually renders (see process_service.get_group_tree:
# _build_doc_node and the group final-approved/discarded derivation). documents
# has ~30 columns including the meta JSON blob and commit_message; SELECT * pulled
# all of them for every document in the project on each tree load.
TREE_DOC_COLUMNS = (
    "doc_id, project_id, group_id, module, type_code, title,"
    " file_path, direction, doc_review_status,"
    " origin_provider_name, origin_ai_run_id,"
    " status, superseded_by"   # the final-approval mark counts live roots only
)


def get_docs_for_tree_by_project(project_id: str) -> list[dict]:
    """Return every tree document of a project in a single unordered query."""
    return get_store()._fetch_all(
        f"SELECT {TREE_DOC_COLUMNS} FROM documents WHERE project_id = ?",
        [project_id],
    )


def get_terminal_group_ids(project_id: str, store=None) -> set[str]:
    """Return terminal groups using the workflow-root/DC source of truth."""
    rows = (store or get_store())._fetch_all(
        "SELECT DISTINCT group_id FROM documents"
        " WHERE project_id = ? AND group_id IS NOT NULL AND ("
        " (type_code IN ('R', 'B') AND doc_review_status = 'wf_done')"
        " OR type_code = 'DC')",
        [project_id],
    )
    return {row["group_id"] for row in rows if row.get("group_id")}


def get_docs_for_hidden_tree(project_id: str, visible_group_ids: set[str]) -> list[dict]:
    """Fetch visible grouped documents plus legacy orphan documents.

    Queries are chunked below SQLite's bind limit and remain qmark/dialect portable.
    Crucially, terminal-group rows never cross the DB/Python boundary.
    """
    store = get_store()
    rows: list[dict] = []
    ordered_ids = sorted(visible_group_ids)
    for offset in range(0, len(ordered_ids), 500):
        chunk = ordered_ids[offset:offset + 500]
        placeholders = ",".join("?" for _ in chunk)
        rows.extend(store._fetch_all(
            f"SELECT {TREE_DOC_COLUMNS} FROM documents"
            f" WHERE project_id = ? AND group_id IN ({placeholders})",
            [project_id, *chunk],
        ))
    rows.extend(store._fetch_all(
        f"SELECT {TREE_DOC_COLUMNS} FROM documents d"
        " WHERE d.project_id = ? AND (d.group_id IS NULL OR NOT EXISTS ("
        " SELECT 1 FROM groups g WHERE g.group_id = d.group_id"
        " AND g.project_id = d.project_id AND g.deleted_at IS NULL))",
        [project_id],
    ))
    return rows


def get_tree_summary_rows(project_id: str) -> list[dict]:
    """Return only columns needed to reproduce the legacy overview aggregate."""
    return get_store()._fetch_all(
        "SELECT doc_id, group_id, module, type_code FROM documents WHERE project_id = ?",
        [project_id],
    )


def get_linked_result_documents_map() -> dict[str, list[dict]]:
    """Group every NR/TR document by the target_id it references.

    Batch counterpart of get_linked_result_documents (the review: the
    brief/queue path called the single-target version once per open document —
    N+1 ①②③ — and *each* call already scanned all NR/TR rows and re-read the
    memo file of every row with an empty target_id). Building the whole map costs
    exactly one such scan, so one request goes from N scans to one.

    Row selection, ordering (d.id DESC within each bucket) and the memo-file
    fallback are unchanged; only the grouping is new.
    """
    rows = get_store()._fetch_all(
        "SELECT d.doc_id, d.type, d.status, d.title, d.created_at, d.target_id, e.memo_file"
        " FROM documents d"
        " LEFT JOIN events e ON e.doc_id = d.doc_id AND e.event_type = 'created'"
        " WHERE d.type IN ('NR', 'TR')"
        " ORDER BY d.id DESC"
    )
    linked_map: dict[str, list[dict]] = {}
    for row_dict in rows:
        stored_target_id = (row_dict.get("target_id") or "").strip()
        resolved_target_id = stored_target_id or _read_target_id_from_memo_file(
            row_dict.get("memo_file") or ""
        )
        if not resolved_target_id:
            continue
        linked_map.setdefault(resolved_target_id, []).append({
            "doc_id": row_dict["doc_id"],
            "type": row_dict["type"],
            "status": row_dict["status"],
            "title": row_dict["title"],
            "created_at": row_dict["created_at"],
            "target_id": resolved_target_id,
        })
    return linked_map


def get_linked_result_documents(target_id: str) -> list[dict]:
    """List NR/TR documents referencing target_id, preferring the DB value and falling back to file parsing."""
    return get_linked_result_documents_map().get(target_id, [])


def get_followup_type_map(types: tuple) -> dict[str, set]:
    """Return target_id -> set of follow-up type_codes, for the given types.

    Batch counterpart of get_documents_by_target_id() for the existence checks in
    detect_workflow_gaps/get_pending_nr_tr_documents (the review,
    N+1 ④): those callers only ask "does a follow-up of type X exist for this
    target?", which one DISTINCT query answers for every target at once.
    """
    result: dict[str, set] = {}
    if not types:
        return result
    placeholders = ",".join(["?"] * len(types))
    rows = get_store()._fetch_all(
        f"SELECT DISTINCT target_id, type_code FROM documents"
        f" WHERE type_code IN ({placeholders})"
        f"   AND target_id IS NOT NULL AND target_id != ''",
        list(types),
    )
    for row in rows:
        result.setdefault(row["target_id"], set()).add(row["type_code"])
    return result


def get_documents_by_ids(doc_ids: list) -> dict[str, dict]:
    """Return a doc_id -> document map for the given ids.

    Batch counterpart of get_document_by_id (the review, N+1 ⑤: the
    action queue resolved one document per conflict event). Chunked to stay under
    SQLite's historical 999 bind-variable limit.
    """
    result: dict[str, dict] = {}
    if not doc_ids:
        return result
    store = get_store()
    ids = list(dict.fromkeys(doc_ids))
    chunk_size = 900
    for i in range(0, len(ids), chunk_size):
        chunk = ids[i:i + chunk_size]
        placeholders = ",".join(["?"] * len(chunk))
        rows = store._fetch_all(
            f"SELECT * FROM documents WHERE doc_id IN ({placeholders})",
            chunk,
        )
        for row in rows:
            doc = _normalize_document_row(row)
            if doc:
                result[doc["doc_id"]] = doc
    return result


def group_root_wf_done(group_id: str) -> bool:
    """True when the group's workflow root (R/B) reached final approval.

    The single DB reading of "this group is over". git_service's finalize state and the
    ai-invoke stale-card cleanup both need it, and a service reaching into another
    service's private ``_group_root_wf_done`` is how the two drift apart — so the query
    lives here, next to the table it reads.
    """
    if not group_id:
        return False
    row = get_store()._fetch_one(
        "SELECT 1 AS hit FROM documents "
        "WHERE group_id = ? AND type_code IN ('R','B') AND doc_review_status = 'wf_done'",
        [group_id],
    )
    return row is not None


def groups_root_wf_done(group_ids: list) -> set:
    """Batch form of:func:`group_root_wf_done`: one IN query
    instead of one probe per group, for callers that judge a whole screen of groups."""
    if not group_ids:
        return set()
    placeholders = ", ".join("?" for _ in group_ids)
    rows = get_store()._fetch_all(
        "SELECT DISTINCT group_id FROM documents "
        f"WHERE group_id IN ({placeholders}) "
        "AND type_code IN ('R','B') AND doc_review_status = 'wf_done'",
        list(group_ids),
    )
    return {r["group_id"] for r in rows}


def has_open_result_for_target(target_id: str) -> tuple:
    linked = get_linked_result_documents(target_id)
    open_doc_ids = [d["doc_id"] for d in linked if d.get("status") == "open"]
    return len(open_doc_ids) > 0, open_doc_ids


# ── Numbering (DEPRECATED: non-atomic LIKE max+1; new code uses numbering_service) ────

def get_next_number(project: str, module: str, doc_type: str) -> int:
    prefix = f"{project}-{module}-{doc_type}"
    rows = get_store()._fetch_all(
        "SELECT doc_id FROM documents WHERE doc_id LIKE ?", [f"{prefix}%"]
    )
    if not rows:
        return 1
    max_num = 0
    for row in rows:
        suffix = row["doc_id"][len(prefix):]
        try:
            max_num = max(max_num, int(suffix))
        except ValueError:
            continue
    return max_num + 1


def get_next_doc_id(project: str, module: str, doc_type: str) -> str:
    num = get_next_number(project, module, doc_type)
    return f"{project}-{module}-{doc_type}{num:03d}"
