"""FlowGate — Next-action context of the process flow service: requirement context and next-stage candidates.

Split out of ``process.py``, which re-exports every name defined here.
"""
from __future__ import annotations

import os
import re
from typing import Any

from flowgate.infra import db
from flowgate.workspace.document.workflow.process_constants import (
    _ALLOWED_PATH_PREFIXES, _get_next_label, _REPORT_TEMPLATE_MAP, _RULE_TEMPLATE_DIRS, GROUP_NEXT_ACTION_FLOW,
    GROUP_NEXT_ACTION_SOURCE_TYPES, GROUP_NEXT_ACTION_STAGE_BY_TYPE,
)


def _get_project_roots(project: str) -> tuple[str, str]:
    """Return docs_root and project_root for the project. Return empty strings when unset."""
    env_project_root = os.environ.get(f"FLOWGATE_PROJECT_ROOT_OVERRIDE_{project}", "")
    row = db.get_project_settings_by_project(project)
    if row:
        return str(row.get("docs_root") or ""), str(row.get("project_root") or env_project_root or "")
    for row in db.get_project_settings():
        if row.get("project") == project:
            return str(row.get("docs_root") or ""), str(row.get("project_root") or env_project_root or "")
    return "", str(env_project_root or "")


def _find_in_allowed_storage_buckets(basename: str) -> str:
    """Search allowed buckets under storage and return the absolute path (T051 fallback).

    Allowed buckets: inbox, accept, outbox, reject, _rule.
    Because transferred files gain a prefix in their name, check not only exact
    matches but also "_basename" suffix matches (the post-transfer filename pattern).
    Return an empty string when the file cannot be found.
    """
    if not basename:
        return ""
    allowed_dirs = [
        db.INBOX_DIR,
        db.ACCEPT_DIR,
        db.OUTBOX_DIR,
        db.REJECT_DIR,
        os.path.join(db.STORAGE_DIR, "_rule"),
    ]
    suffix = "_" + basename
    for bucket_dir in allowed_dirs:
        for dirpath, _dirs, filenames in os.walk(bucket_dir):
            for f in filenames:
                if f == basename or f.endswith(suffix):
                    return os.path.join(dirpath, f)
    return ""


def _to_docs_root_relative(filename: str, docs_root: str) -> str:
    """Convert a filename to a docs_root-relative path (T051/T052).

    1. When docs_root is set, search under docs_root and return a relative path
       that starts with an allowed prefix (_rule/accept/inbox/outbox/reject).
    2. If no location starting with an allowed prefix is found, search the
       allowed storage buckets instead (including suffix matching).
       - If the fallback absolute path is under docs_root and is an allowed
         prefix path, return it as a relative path (T052).
       - If it is not under docs_root, return the absolute path as-is.
    3. If it cannot be found anywhere, return an empty string. Never return a
       bare filename.
    """
    filename = (filename or "").strip()
    if not filename:
        return ""
    basename = os.path.basename(filename) or filename
    docs_root = (docs_root or "").strip()
    if docs_root:
        for dirpath, _dirs, filenames in os.walk(docs_root):
            if basename in filenames:
                found_abs = os.path.join(dirpath, basename)
                try:
                    rel = os.path.relpath(found_abs, docs_root)
                except ValueError:
                    continue
                first_component = rel.split(os.sep)[0]
                if first_component in _ALLOWED_PATH_PREFIXES:
                    return rel
                # Not an allowed prefix → keep searching
    # docs_root unset, or file not found in an allowed-prefix location
    # → fall back to allowed storage buckets
    fallback_abs = _find_in_allowed_storage_buckets(basename)
    # T052: if the fallback absolute path is under docs_root, validate the
    # allowed prefix and return a relative path
    if fallback_abs and docs_root:
        try:
            rel = os.path.relpath(fallback_abs, docs_root)
        except ValueError:
            return fallback_abs
        if not rel.startswith(".."):
            first_component = rel.split(os.sep)[0]
            if first_component in _ALLOWED_PATH_PREFIXES:
                return rel
    return fallback_abs


def _build_reference_qa_items(requirement_doc_id: str, docs_root: str = "") -> list[dict]:
    """Flatten the linked Q/A context based on the requirement document."""
    requirement_doc_id = (requirement_doc_id or "").strip()
    if not requirement_doc_id:
        return []

    reference_qa: list[dict] = []
    q_docs = db.get_documents_by_target_id(requirement_doc_id, types=("Q",))
    for q_doc in q_docs:
        q_doc_id = str(q_doc.get("doc_id") or "").strip()
        raw_q_file = db.get_created_memo_file(q_doc_id) or ""
        reference_qa.append({
            "type": "Q",
            "doc_id": q_doc_id,
            "title": str(q_doc.get("title") or ""),
            "file": _to_docs_root_relative(raw_q_file, docs_root),
        })
        if not q_doc_id:
            continue
        a_docs = db.get_documents_by_target_id(q_doc_id, types=("A",))
        for a_doc in a_docs:
            a_doc_id = str(a_doc.get("doc_id") or "").strip()
            raw_a_file = db.get_created_memo_file(a_doc_id) or ""
            reference_qa.append({
                "type": "A",
                "doc_id": a_doc_id,
                "title": str(a_doc.get("title") or ""),
                "file": _to_docs_root_relative(raw_a_file, docs_root),
            })

    return reference_qa


def _resolve_requirement_context(source_doc: dict[str, Any] | None, docs_root: str = "") -> dict[str, Any]:
    """Follow the source document's target chain to find the requirement context."""
    source_doc = source_doc or {}
    current_target_id = str(source_doc.get("target_id") or "").strip()
    if not current_target_id:
        return {
            "requirement_doc_id": "",
            "requirement_title": "",
            "requirement_file": "",
            "reference_qa": [],
        }

    visited_doc_ids: set[str] = set()
    closest_parent_doc: dict[str, Any] | None = None
    requirement_doc: dict[str, Any] | None = None

    while current_target_id:
        if current_target_id in visited_doc_ids:
            return {
                "requirement_doc_id": "",
                "requirement_title": "",
                "requirement_file": "",
                "reference_qa": [],
            }
        visited_doc_ids.add(current_target_id)

        parent_doc = db.get_document_by_id(current_target_id)
        if parent_doc is None:
            return {
                "requirement_doc_id": "",
                "requirement_title": "",
                "requirement_file": "",
                "reference_qa": [],
            }

        if closest_parent_doc is None:
            closest_parent_doc = parent_doc

        if str(parent_doc.get("type") or "").strip() == "R":
            requirement_doc = parent_doc
            break

        current_target_id = str(parent_doc.get("target_id") or "").strip()

    requirement_doc = requirement_doc or closest_parent_doc
    requirement_doc_id = str((requirement_doc or {}).get("doc_id") or "")
    requirement_title = str((requirement_doc or {}).get("title") or "")
    raw_req_file = db.get_created_memo_file(requirement_doc_id) or "" if requirement_doc_id else ""
    requirement_file = _to_docs_root_relative(raw_req_file, docs_root)

    return {
        "requirement_doc_id": requirement_doc_id,
        "requirement_title": requirement_title,
        "requirement_file": requirement_file,
        "reference_qa": _build_reference_qa_items(requirement_doc_id, docs_root),
    }


def _build_next_action_context_fields(source_doc: dict[str, Any] | None, docs_root: str = "") -> dict[str, Any]:
    """Build the source/requirement context shared by next-action candidates."""
    source_doc = source_doc or {}
    source_doc_id = str(source_doc.get("doc_id") or "")
    source_title = str(source_doc.get("title") or "")
    raw_source_file = db.get_created_memo_file(source_doc_id) or "" if source_doc_id else ""
    source_file = _to_docs_root_relative(raw_source_file, docs_root)

    context = {
        "source_doc_id": source_doc_id,
        "source_title": source_title,
        "source_file": source_file,
        "requirement_doc_id": "",
        "requirement_title": "",
        "requirement_file": "",
        "reference_qa": [],
    }
    if not source_doc_id:
        return context

    context.update(_resolve_requirement_context(source_doc, docs_root))
    return context


def _build_next_action_candidates(
    candidate_types: list[str] | tuple[str, ...] | set[str],
    source_doc: dict[str, Any] | None,
    group_id: str,
    project: str,
    module: str,
    docs_root: str = "",
    project_root: str = "",
    locale: str = "en",
) -> list[dict]:
    """Convert the next-action type list into a common payload shape."""
    ordered_types: list[str] = []
    seen_types: set[str] = set()
    for raw_type in candidate_types:
        next_type = str(raw_type or "").strip()
        if not next_type or next_type in seen_types:
            continue
        seen_types.add(next_type)
        ordered_types.append(next_type)

    context_fields = _build_next_action_context_fields(source_doc, docs_root)
    return [
        {
            "type": next_type,
            "label": _get_next_label(next_type, locale),
            "group_id": group_id,
            "project": project,
            "module": module,
            "docs_root": docs_root,
            "project_root": project_root,
            **context_fields,
        }
        for next_type in ordered_types
    ]


def _find_latest_source_doc_for_stage(
    docs: list[dict[str, Any]],
    current_action_type: str,
) -> dict[str, Any] | None:
    """Find the representative document to use as source context for the current action stage."""
    preferred_types = GROUP_NEXT_ACTION_SOURCE_TYPES.get(current_action_type, ())
    for preferred_type in preferred_types:
        for doc in reversed(docs):
            if str(doc.get("type") or "").strip() == preferred_type:
                return doc

    for doc in reversed(docs):
        normalized_type = GROUP_NEXT_ACTION_STAGE_BY_TYPE.get(str(doc.get("type") or "").strip())
        if normalized_type == current_action_type:
            return doc
    return None


def _resolve_group_next_action_context(
    docs: list[dict],
    group_id: str,
    project: str,
    module: str,
    locale: str = "en",
) -> dict[str, Any]:
    """Compute the current-action context and candidate list for the group detail panel."""
    current_action_type = ""
    for doc in reversed(docs):
        normalized_type = GROUP_NEXT_ACTION_STAGE_BY_TYPE.get(str(doc.get("type") or "").strip())
        if normalized_type:
            current_action_type = normalized_type
            break

    source_doc = _find_latest_source_doc_for_stage(docs, current_action_type)
    next_action_candidates: list[dict] = []
    if current_action_type == "DC":
        next_action_candidates = _collect_next_stage_candidates(source_doc, group_id, project, module, locale)
    elif current_action_type:
        existing_types = {
            str(doc.get("type") or "").strip()
            for doc in docs
            if str(doc.get("type") or "").strip()
        }
        candidate_types = [
            next_type
            for next_type in GROUP_NEXT_ACTION_FLOW.get(current_action_type, ())
            if next_type not in existing_types
        ]
        docs_root, project_root = _get_project_roots(project)
        next_action_candidates = _build_next_action_candidates(
            candidate_types,
            source_doc,
            group_id,
            project,
            module,
            docs_root=docs_root,
            project_root=project_root,
            locale=locale,
        )

    selected_next_action_type = ""
    preferred_type = str((source_doc or {}).get("next") or "").strip()
    candidate_type_set = {candidate["type"] for candidate in next_action_candidates}
    if preferred_type in candidate_type_set:
        selected_next_action_type = preferred_type

    if not selected_next_action_type and next_action_candidates:
        selected_next_action_type = str(next_action_candidates[0].get("type") or "")

    return {
        "current_action_type": current_action_type,
        "next_action_candidates": next_action_candidates,
        "selected_next_action_type": selected_next_action_type,
    }


def _collect_next_stage_candidates(
    source_doc: dict[str, Any] | None,
    group_id: str,
    project: str,
    module: str,
    locale: str = "en",
) -> list[dict]:
    """Collect the list of next-step candidates for the group.

    Returns:
        list of {
            "type": str,
            "label": str,
            "group_id": str,
            "project": str,
            "module": str,
            "source_doc_id": str,
            "source_title": str,
            "source_file": str,
            "requirement_doc_id": str,
            "requirement_title": str,
            "requirement_file": str,
            "reference_qa": list[dict],
        }
        Return [] when there are no candidates.
    """
    try:
        docs = db.get_documents_by_group_id(group_id)
        ds_docs = [
            d
            for d in docs
            if str(d.get("type") or "").strip() == "DS" and d.get("status") == "accepted"
        ]

        candidate_types: set[str] = set()
        if ds_docs:
            for ds_doc in ds_docs:
                next_val = str(ds_doc.get("next") or "").strip()
                if not next_val:
                    next_val = "N"
                candidate_types.add(next_val)
        else:
            candidate_types = {"N"}

        existing_types = {
            str(d.get("type") or "").strip()
            for d in docs
            if str(d.get("type") or "").strip()
        }
        candidate_types -= existing_types
        docs_root, project_root = _get_project_roots(project)
        return _build_next_action_candidates(
            sorted(candidate_types),
            source_doc,
            group_id,
            project,
            module,
            docs_root=docs_root,
            project_root=project_root,
            locale=locale,
        )
    except Exception:
        return []


def _parse_template_headings(doc_type: str) -> list[str]:
    """Extract the list of ## headings from an NR/TR template file."""
    template_name = _REPORT_TEMPLATE_MAP.get(doc_type)
    if not template_name:
        return []
    template_path = ""
    for d in _RULE_TEMPLATE_DIRS:
        candidate = os.path.join(d, template_name)
        if os.path.isfile(candidate):
            template_path = candidate
            break
    if not template_path:
        return []
    with open(template_path, "r", encoding="utf-8") as f:
        content = f.read()
    headings: list[str] = []
    for line in content.splitlines():
        m = re.match(r"^##\s+(.+)$", line)
        if m:
            headings.append(m.group(1).strip())
    return headings
