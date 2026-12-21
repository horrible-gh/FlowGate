"""Document, memo and bucket views, memo templates and the group numbering/inheritance/detection logic of the
legacy inbox service.

Split out of ``legacy_service.py``, which re-exports every name defined here.
"""
from __future__ import annotations

import os
from typing import Any
from datetime import datetime

from flowgate.infra import db
from flowgate.workspace.document.core import header_lint as linter
from flowgate.workspace.document.core.roots.live import conversion_mark
from flowgate.workspace.document.inbox.legacy_files import (
    BUCKET_DIRS,
    _bucket_dir,
    _extract_reason_from_sidecar,
    _list_bucket_files,
    _read_bucket_file,
    _safe_doc_id,
    _safe_filename,
    _split_header_and_body,
    document_write_ports,
    lint_inbox_file,
)


# ── Group Numbering/Inheritance Constants ────────────────────────────
_ROOT_TYPES: frozenset[str] = frozenset({"M", "N"})
_CHAIN_MAX_DEPTH: int = 20
_M_FOLLOWUP_TYPES: frozenset[str] = frozenset({"T", "D", "P", "L"})


def get_document_detail(doc_id: str) -> dict | None:
    """Return document details (document/events/links/source)."""
    if not _safe_doc_id(doc_id):
        return None

    doc = db.get_document_by_id(doc_id)
    if doc is None:
        return None

    events = db.get_events_by_doc_id(doc_id)
    linked_docs = db.get_linked_result_documents(doc_id)
    target_id = (doc.get("target_id") or "").strip()
    target_doc = db.get_document_by_id(target_id) if target_id else None

    source_memo = db.get_created_memo_file(doc_id)
    source_content: str | None = None
    source_bucket = ""
    if source_memo:
        doc_type = (doc.get("type") or "").strip()
        if doc_type in ("TV", "TVR"):
            # TV/TVR source files may be in 90_test_reports or the archive.
            for base, label in (
                (db.TEST_REPORTS_DIR, "test_reports"),
                (db.TEST_REPORTS_ARCHIVE_DIR, "test_reports_archive"),
            ):
                candidate = os.path.join(base, source_memo)
                if os.path.exists(candidate):
                    try:
                        with open(candidate, "r", encoding="utf-8") as f:
                            source_content = f.read()
                        source_bucket = label
                        break
                    except OSError:
                        source_content = None
        else:
            source_content = _read_bucket_file("processed", source_memo)
            if source_content is not None:
                source_bucket = "processed"
    source_header, source_body = _split_header_and_body(source_content or "") if source_content else (None, "")

    # ── Group Chain ─────────────────────────────────────
    group_id = (doc.get("group_id") or "").strip() or None
    chain: dict | None = None
    chain_unavailable_reason: str | None = None
    if group_id:
        chain_docs = db.get_documents_by_group_id(group_id)
        chain_nodes, chain_tree_warnings = build_chain_tree(chain_docs, doc_id)
        gap_warnings = detect_gaps(group_id)
        chain = {
            "group_id": group_id,
            "nodes": chain_nodes,
            "gap_warnings": gap_warnings,
            "chain_warnings": chain_tree_warnings,
        }
    else:
        chain_unavailable_reason = "no group_id"

    # ── TV/TVR-specific Data ──────────────────────────────────────
    tv_extra: dict = {}
    doc_type = (doc.get("type") or "").strip()
    if doc_type == "TV":
        tv_extra["tv_status_row"] = db.get_tv_status(doc_id)
        tv_extra["tv_scenarios"] = db.get_tv_scenarios(doc_id)
        tv_extra["tv_clear_scope"] = db.get_tv_clear_scope(doc_id)
        # TVR link list
        tvr_docs = db.get_documents_by_target_id(doc_id, types=("TVR",))
        tv_extra["tvr_docs"] = list(tvr_docs)
    elif doc_type == "TVR":
        target_tv_id = (doc.get("target_id") or "").strip()
        if target_tv_id:
            tv_extra["target_tv_doc"] = db.get_document_by_id(target_tv_id)
            tv_extra["target_tv_status_row"] = db.get_tv_status(target_tv_id)
            tv_extra["target_tv_scenarios"] = db.get_tv_scenarios(target_tv_id)
        else:
            tv_extra["target_tv_doc"] = None
            tv_extra["target_tv_status_row"] = None
            tv_extra["target_tv_scenarios"] = []

    return {
        "doc": doc,
        "events": events,
        "linked_documents": linked_docs,
        "target_document": target_doc,
        "chain": chain,
        "chain_unavailable_reason": chain_unavailable_reason,
        "source": {
            "bucket": source_bucket,
            "filename": source_memo or "",
            "header": source_header,
            "body": source_body,
            "raw": source_content or "",
        },
        **tv_extra,
    }


def get_memo_detail(bucket: str, filename: str) -> dict | None:
    """Return the original memo content (header/body/related info) in a bucket."""
    if bucket not in BUCKET_DIRS:
        return None
    if not _safe_filename(filename):
        return None

    content = _read_bucket_file(bucket, filename)
    if content is None:
        return None

    header, body = _split_header_and_body(content)
    doc_id = None
    related_events: list[dict] = []
    target_id = (header or {}).get("target_id") if header else None

    if bucket == "processed":
        docs = db.get_all_documents()
        for d in docs:
            if db.get_created_memo_file(d["doc_id"]) == filename:
                doc_id = d["doc_id"]
                related_events = db.get_events_by_doc_id(doc_id)
                break

    reason = _extract_reason_from_sidecar(bucket, filename) if bucket in ("error", "conflict") else {
        "reason": "",
        "note": "",
        "related_target_id": "",
    }

    return {
        "bucket": bucket,
        "filename": filename,
        "header": header,
        "body": body,
        "raw": content,
        "doc_id": doc_id,
        "target_id": target_id,
        "related_events": related_events,
        "reason": reason,
    }


def get_filtered_documents(filters: dict[str, str]) -> dict:
    """Build document filter/search results and option candidates."""
    project = (filters.get("project") or "").strip()
    doc_type = (filters.get("type") or "").strip()
    status = (filters.get("status") or "").strip()
    owner = (filters.get("owner") or "").strip()
    priority = (filters.get("priority") or "").strip().lower()
    query = (filters.get("q") or "").strip()
    view = (filters.get("view") or "").strip()

    owner_missing = owner == "__missing__"
    if owner_missing:
        owner = ""

    docs = db.get_documents_filtered(
        project=project or None,
        doc_type=doc_type or None,
        status=status or None,
        owner=owner or None,
        priority=priority or None,
        query=query or None,
    )

    if owner_missing:
        docs = [d for d in docs if not (d.get("owner") or "").strip()]

    if view == "n_without_t":
        filtered_docs: list[dict] = []
        for d in docs:
            if d.get("type") != "N":
                continue
            followers = db.get_documents_by_target_id(d.get("doc_id", ""), types=("T",))
            if not followers:
                filtered_docs.append(d)
        docs = filtered_docs
    elif view == "high_priority":
        docs = [d for d in docs if (d.get("priority") or "").lower() in ("high", "urgent")]

    all_docs = db.get_all_documents()
    options = {
        "project": sorted({(d.get("project") or "") for d in all_docs if d.get("project")}),
        "type": sorted({(d.get("type") or "") for d in all_docs if d.get("type")}),
        "status": sorted({(d.get("status") or "") for d in all_docs if d.get("status")}),
        "owner": sorted({(d.get("owner") or "") for d in all_docs if d.get("owner")}),
        "priority": sorted({(d.get("priority") or "") for d in all_docs if d.get("priority")}),
    }

    return {
        "filters": {
            "project": project,
            "type": doc_type,
            "status": status,
            "owner": owner,
            "priority": priority,
            "q": query,
            "view": view,
        },
        "documents": docs,
        "count": len(docs),
        "options": options,
    }


def get_quick_filter_views() -> list[dict]:
    """Return frequently-used filter links and their counts."""
    all_docs = db.get_all_documents()
    open_docs = [d for d in all_docs if d.get("status") == "open"]
    high_priority = [d for d in all_docs if (d.get("priority") or "").lower() in ("high", "urgent")]
    unassigned_open = [d for d in open_docs if not (d.get("owner") or "").strip()]

    open_n = [d for d in open_docs if d.get("type") == "N"]
    n_without_t = []
    for doc in open_n:
        linked = db.get_documents_by_target_id(doc.get("doc_id", ""), types=("T",))
        if not linked:
            n_without_t.append(doc)

    return [
        {
            "name": "open",
            "label": "Open Documents",
            "query": "status=open",
            "count": len(open_docs),
        },
        {
            "name": "high_priority",
            "label": "High/Urgent",
            "query": "view=high_priority",
            "count": len(high_priority),
        },
        {
            "name": "owner_missing",
            "label": "No Owner (open)",
            "query": "status=open&owner=__missing__",
            "count": len(unassigned_open),
        },
        {
            "name": "n_without_t",
            "label": "N without follow-up T",
            "query": "status=open&type=N&view=n_without_t",
            "count": len(n_without_t),
        },
    ]


def get_file_browser_view(bucket: str) -> dict:
    """Return a file browser view for processed/error/conflict."""
    if bucket not in ("processed", "error", "conflict"):
        return {"bucket": bucket, "files": [], "total": 0}

    files: list[dict] = []
    for filename in _list_bucket_files(bucket):
        path = os.path.join(_bucket_dir(bucket) or "", filename)
        info = {
            "filename": filename,
            "size": os.path.getsize(path) if os.path.exists(path) else 0,
            "updated_at": datetime.fromtimestamp(os.path.getmtime(path)).isoformat() if os.path.exists(path) else "",
        }
        if bucket in ("error", "conflict"):
            info.update(_extract_reason_from_sidecar(bucket, filename))
        files.append(info)

    return {
        "bucket": bucket,
        "files": files,
        "total": len(files),
    }


def _parse_iso_datetime_safe(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        return datetime.fromisoformat(raw)
    except ValueError:
        return None


def get_operational_stats() -> dict:
    """Return operational summary statistics (open/closed/rejected/conflict/recent/project)."""
    docs = db.get_all_documents()
    now = datetime.now()

    status_counts = {
        "open": sum(1 for d in docs if d.get("status") == "open"),
        "closed": sum(1 for d in docs if d.get("status") == "closed"),
        "rejected": sum(1 for d in docs if d.get("status") == "rejected"),
    }
    status_counts["conflict"] = len(_list_bucket_files("conflict"))

    recent_24h = 0
    for ev in db.get_recent_events(500):
        if ev.get("event_type") != "created":
            continue
        created_at = _parse_iso_datetime_safe(ev.get("created_at"))
        if created_at is None:
            continue
        if (now - created_at).total_seconds() <= 86400:
            recent_24h += 1

    by_project: dict[str, dict] = {}
    for d in docs:
        project = d.get("project") or "(unknown)"
        bucket = by_project.setdefault(
            project,
            {"total": 0, "open": 0, "closed": 0, "rejected": 0},
        )
        bucket["total"] += 1
        status = d.get("status")
        if status in ("open", "closed", "rejected"):
            bucket[status] += 1

    return {
        "status_counts": status_counts,
        "recent_created_24h": recent_24h,
        "projects": by_project,
        "updated_at": now.isoformat(),
    }


def get_conflict_comparison(filename: str) -> dict:
    """Return the comparison basis (target/related document differences) for a conflict file."""
    content = _read_bucket_file("conflict", filename)
    if content is None:
        return {
            "filename": filename,
            "exists": False,
            "reason": {},
            "incoming": None,
            "target_document": None,
            "open_result_documents": [],
            "comparison": {},
        }

    header, body = _split_header_and_body(content)
    reason = _extract_reason_from_sidecar("conflict", filename)
    target_id = (header or {}).get("target_id") or reason.get("related_target_id") or ""
    target_doc = db.get_document_by_id(target_id) if target_id else None
    open_results = db.get_documents_by_target_id(target_id, types=("NR", "TR"), statuses=("open",)) if target_id else []

    comparison = {
        "incoming_type": (header or {}).get("type", ""),
        "incoming_project": (header or {}).get("project", ""),
        "incoming_title": (header or {}).get("title", ""),
        "target_status": (target_doc or {}).get("status", ""),
        "target_title": (target_doc or {}).get("title", ""),
        "open_result_doc_ids": [d.get("doc_id") for d in open_results],
    }

    return {
        "filename": filename,
        "exists": True,
        "reason": reason,
        "incoming": {
            "header": header,
            "body": body,
            "raw": content,
        },
        "target_document": target_doc,
        "open_result_documents": open_results,
        "comparison": comparison,
    }


def build_memo_template(
    doc_type: str,
    project: str,
    title: str,
    module: str = "",
    target_id: str = "",
    owner: str = "",
    priority: str = "",
    due_date: str = "",
    body: str = "",
) -> dict:
    """Build a YAML header draft text for the web compose helper."""
    lines = ["---", f"type: {doc_type}", f"project: {project}"]
    if module.strip():
        lines.append(f"module: {module.strip()}")
    if target_id.strip():
        lines.append(f"target_id: {target_id.strip()}")
    if owner.strip():
        lines.append(f"owner: {owner.strip()}")
    if priority.strip():
        lines.append(f"priority: {priority.strip().lower()}")
    if due_date.strip():
        lines.append(f"due_date: {due_date.strip()}")
    lines.append(f"title: {title}")
    lines.append("---")
    lines.append("")
    lines.append(body or "(Write body here)")

    draft = "\n".join(lines).strip() + "\n"
    header, errors = linter.lint_file_content(draft, db.get_allowed_projects())
    return {
        "draft": draft,
        "header": header,
        "valid": len(errors) == 0,
        "errors": errors,
    }


def save_memo_template_to_inbox(filename: str, content: str) -> dict:
    """Save the compose helper result to inbox."""
    if not _safe_filename(filename):
        return {"success": False, "message": "Invalid filename"}
    if not filename.endswith(".md"):
        return {"success": False, "message": "Only .md files can be saved"}

    os.makedirs(db.INBOX_DIR, exist_ok=True)
    path = os.path.join(db.INBOX_DIR, filename)
    with document_write_ports.write_paths([path]), open(path, "w", encoding="utf-8") as f:
        f.write(content)
    lint_result = lint_inbox_file(filename)
    return {
        "success": True,
        "filename": filename,
        "valid": lint_result["valid"],
        "errors": lint_result["errors"],
    }


def envelope(kind: str, data: Any) -> dict:
    """Consistent JSON response wrapper."""
    return {
        "ok": True,
        "kind": kind,
        "generated_at": datetime.now().isoformat(),
        "data": data,
    }


# ── Group Numbering/Inheritance/Detection Logic (L001) ───────────────

def _assign_group_id(
    doc_type: str,
    target_id: str | None,
    project: str,
    module: str | None,
) -> tuple[str | None, list[str]]:
    """Issue or inherit a group_id.

    Returns:
        (group_id, gap_warnings) — group_id may be None
    Raises:
        ValueError: Numbering sequence upper limit exceeded
    """
    warnings: list[str] = []

    if not target_id:
        if doc_type in _ROOT_TYPES:
            group_id = db.issue_group_id(project, module or "")  # propagate ValueError
            return group_id, warnings
        else:
            warnings.append(f"Not a root type + no target_id — group not assigned ({doc_type})")
            return None, warnings

    parent = db.get_document_by_id(target_id)
    if parent is None:
        warnings.append(f"Parent document not found — {target_id}")
        return None, warnings

    parent_group_id = (parent.get("group_id") or "").strip() or None
    if not parent_group_id:
        warnings.append(f"Parent group_id missing — {target_id}")
        return None, warnings

    return parent_group_id, warnings


def detect_gaps(group_id: str) -> list[str]:
    """Return the list of workflow gap warnings within the group."""
    docs = db.get_documents_by_group_id(group_id)
    warnings: list[str] = []

    # G-01: No TR for T
    for doc in docs:
        if doc.get("type") == "T":
            tr_exists = any(
                d.get("type") == "TR" and d.get("target_id") == doc["doc_id"]
                for d in docs
            )
            if not tr_exists:
                warnings.append(f"TR not registered — no TR for {doc['doc_id']}")

    # G-02: No NR for N
    for doc in docs:
        if doc.get("type") == "N":
            nr_exists = any(
                d.get("type") == "NR" and d.get("target_id") == doc["doc_id"]
                for d in docs
            )
            if not nr_exists:
                warnings.append(f"NR not registered — no NR for {doc['doc_id']}")

    # G-03: No follow-up document for M
    for doc in docs:
        if doc.get("type") == "M":
            followup_exists = any(
                d.get("target_id") == doc["doc_id"] and d.get("type") in _M_FOLLOWUP_TYPES
                for d in docs
            )
            if not followup_exists:
                warnings.append(f"No follow-up document — no follow-up for {doc['doc_id']}")

    # G-04: Only root exists
    if len(docs) == 1:
        warnings.append("No follow-up document — only root document in group")

    return warnings


def build_chain_tree(
    docs: list[dict],
    current_doc_id: str,
) -> tuple[list[dict], list[str]]:
    """Return BFS-ordered chain node list.

    a document made by a succession conversion (``meta.converted_from``) is no
    root candidate; its tree parent is the document it succeeded, so the chain keeps one root.
    """
    warnings: list[str] = []
    if not docs:
        return [], warnings

    doc_ids = {d["doc_id"] for d in docs}

    def tree_parent(d: dict) -> str:
        parent = (d.get("target_id") or "").strip()
        if parent:
            return parent
        return str((conversion_mark(d, "converted_from") or {}).get("doc_id") or "").strip()

    # 1. Find root
    root_candidates = [d for d in docs if not tree_parent(d)]
    if not root_candidates:
        root_candidates = [
            d for d in docs
            if tree_parent(d) not in doc_ids
        ]
    if not root_candidates:
        root_candidates = sorted(docs, key=lambda d: d.get("created_at") or "")

    if len(root_candidates) > 1:
        warnings.append("Multiple roots detected")
        root_candidates = sorted(root_candidates, key=lambda d: d.get("created_at") or "")
    root = root_candidates[0]

    # 2. Build children map (created_at ASC)
    children_map: dict[str, list[dict]] = {}
    for doc in docs:
        pid = tree_parent(doc)
        children_map.setdefault(pid, []).append(doc)
    for children in children_map.values():
        children.sort(key=lambda d: d.get("created_at") or "")

    # 3. BFS traversal
    result: list[dict] = []
    queue = [root]
    depth = 0
    visited: set[str] = set()

    while queue:
        depth += 1
        if depth > _CHAIN_MAX_DEPTH:
            warnings.append("Chain view depth limit exceeded — some nodes omitted")
            break
        next_queue: list[dict] = []
        for node in queue:
            nid = node["doc_id"]
            if nid in visited:
                continue
            visited.add(nid)
            result.append({
                "doc_id": nid,
                "type": node.get("type", ""),
                "parent_id": tree_parent(node) or None,
                "title": node.get("title", ""),
                "status": node.get("status", ""),
                "is_current": nid == current_doc_id,
            })
            next_queue.extend(children_map.get(nid, []))
        queue = next_queue

    return result, warnings
