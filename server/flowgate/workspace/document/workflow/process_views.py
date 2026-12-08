"""FlowGate — InBox/OutBox, group list and group detail views of the process flow service.

Split out of ``process.py``, which re-exports every name defined here.
"""
from __future__ import annotations

import os

from flowgate.infra import db
from flowgate.workspace.document.core import header_lint as linter
from flowgate.workspace.document.repository.document_type_labels import get_type_name
from flowgate.workspace.document.workflow.process_constants import (
    APPROVABLE_TYPES, DC_REVIEW_PRESETS, GROUP_ACTION_REASON_OPTIONS, GROUP_HISTORY_EXCLUDED_STATUSES,
    GROUP_HISTORY_EXCLUDED_TYPES, GROUP_NEXT_ACTION_FLOW, LOCATION_LABELS, REVIEW_REQUEST_TYPES,
    REVISION_REQUEST_TYPES, TYPE_ACTION_MESSAGES, TYPE_ACTIONS,
)
from flowgate.workspace.document.workflow.process_next_action import (
    _parse_template_headings, _resolve_group_next_action_context,
)
from flowgate.workspace.document.workflow.process_helpers import (
    _build_group_event_label, _build_next_action_label, _build_status_label, _can_close_group,
    _find_file_in_any_bucket, _find_file_location_in_any_bucket, _get_doc_memo_file, _get_group_action_reason_label,
    _get_reject_reason, _group_documents_with_actions, _parse_questions, _read_file_from_any_bucket,
    _resolve_storage_path, _split_header_and_body,
)
from flowgate.workspace.document.workflow.process_dc import _build_dc_approval_preview


# ── Path copy (generate clipboard text) ───────────────────────────────────────

def build_clipboard_text(file_path: str, locale: str = "en") -> dict:
    """Read the YAML header from a file path and generate a P-001 §3 handoff message."""
    # file_path may be an absolute path or /storage/... format — convert it to a real path
    real_path = _resolve_storage_path(file_path)
    if not real_path or not os.path.exists(real_path):
        return {"status": "error", "message": f"File not found: {file_path}"}

    # T028: normalize based on absolute paths
    # (prevent loss of backslashes or dots)
    real_path = os.path.abspath(real_path)

    with open(real_path, "r", encoding="utf-8") as f:
        content = f.read()

    header, _ = linter.parse_yaml_header(content)
    if not header:
        return {"status": "error", "message": "Failed to parse YAML header"}

    doc_type = header.get("type", "")
    group_id = header.get("group_id", "")
    title = header.get("title", "")
    type_label = get_type_name(doc_type, locale)
    action_msg = TYPE_ACTION_MESSAGES.get(doc_type, "The document has been delivered.")

    clipboard_text = (
        f"[FlowGate] {action_msg}\n"
        f"Group: {group_id}\n"
        f"Type: {doc_type} ({type_label})\n"
        f"Title: {title}\n"
        f"Path: {real_path}"
    )

    return {
        "status": "success",
        "clipboard_text": clipboard_text,
    }


# ── InBox query service ───────────────────────────────────────────────────────

def get_inbox_list(group_id: str | None = None, doc_type: str | None = None, locale: str = "en") -> dict:
    """Return the InBox document list grouped by group_id."""
    docs = db.get_inbox_process_documents(group_id=group_id, doc_type=doc_type)
    return _group_documents_with_actions(docs, is_inbox=True, locale=locale)


def get_outbox_list(group_id: str | None = None, group_status: str | None = None, locale: str = "en") -> dict:
    """Return the OutBox document list grouped by group_id."""
    docs = db.get_outbox_documents(group_id=group_id)
    return _group_documents_with_actions(docs, is_inbox=False, locale=locale)


def get_inbox_detail(doc_pk: int, locale: str = "en") -> dict | None:
    """InBox document details (YAML header + body + actions by type)."""
    doc = db.get_document_by_pk(doc_pk)
    if doc is None:
        return None

    memo_file = db.get_created_memo_file(doc["doc_id"])
    resolved_path = _find_file_in_any_bucket(memo_file) if memo_file else None
    content = _read_file_from_any_bucket(memo_file) if memo_file else None

    header = None
    body = ""
    if content:
        header, body = _split_header_and_body(content)

    doc_type = doc["type"]
    actions = TYPE_ACTIONS.get(doc_type, [])

    return {
        "doc": doc,
        "doc_id": doc["id"],
        "group_id": doc.get("group_id", ""),
        "type": doc_type,
        "type_label": get_type_name(doc_type, locale),
        "title": doc["title"],
        "priority": doc.get("priority", ""),
        "status": doc.get("status", ""),
        "target_id": doc.get("target_id", ""),
        "next": doc.get("next", ""),
        "header": header,
        "body": body,
        "body_html": body,  # Markdown rendered by the template
        "actions": actions,
        "file_path": (
            os.path.abspath(resolved_path)
            if resolved_path else ""
        ),
        "template_sections": _parse_template_headings(doc_type) if doc_type in ("NR", "TR") else [],
        "dc_review_presets": DC_REVIEW_PRESETS if doc_type == "DC" else [],
        "dc_approval": _build_dc_approval_preview(doc) if doc_type == "DC" else {},
        "reject_reason": _get_reject_reason(doc["doc_id"]) if doc.get("status") == "rejected" else "",
    }


def get_answer_form_data(doc_pk: int) -> dict | None:
    """Return the response-form data for a Q document."""
    doc = db.get_document_by_pk(doc_pk)
    if doc is None:
        return None
    if doc["type"] != "Q":
        return None

    memo_file = db.get_created_memo_file(doc["doc_id"])
    content = _read_file_from_any_bucket(memo_file) if memo_file else None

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


# ── Group service ─────────────────────────────────────────────────────────────

def _compute_current_stage(doc_type: str, doc_status: str, locale: str = "en") -> str:
    """Compute the current processing stage or next expected action from the type + status combination."""
    if doc_type == "AC":
        return "Approved"
    if doc_type == "RJ":
        return "Rejected"

    if doc_status == "cancelled":
        return "Approval Cancelled"

    if doc_status in ("accepted", "closed"):
        if doc_type == "TR":
            return "Ready to Close Group"
        if doc_type == "NR":
            return "Investigation Report Completed"
        if doc_type == "N":
            return "Investigation in Progress"
        if doc_type == "T":
            return "Task in Progress"
        if doc_type == "DS":
            return "Instruction in Progress"
        if doc_type == "DC":
            return "Design Completed"
        if doc_type in ("D", "DB", "P", "L"):
            return "Review in Progress"
        if doc_type == "VR":
            return "Review Completed"
        return f"{get_type_name(doc_type, locale)} completed"

    if doc_status == "rejected":
        return f"{get_type_name(doc_type, locale)} Rejected"

    if doc_type == "Q":
        return "Awaiting Response"
    if doc_type == "N":
        return "Awaiting Investigation Approval"
    if doc_type == "T":
        return "Awaiting Task Approval"
    if doc_type == "DS":
        return "Awaiting Instruction Approval"
    if doc_type == "AR":
        return "Awaiting Approval Request"
    if doc_type == "DC":
        return "Awaiting Design-Completion Review"
    if doc_type in ("D", "DB", "P", "L"):
        return "Awaiting Review Request"
    if doc_type in ("NR", "TR"):
        return "Awaiting Review Request"
    if doc_type == "VR":
        return "Awaiting Review Approval"
    if doc_type == "M":
        return "Check Memo"
    if doc_type == "CH":
        return "Conversation"
    if doc_type == "R":
        return "Awaiting Drafting"

    actions = TYPE_ACTIONS.get(doc_type, [])
    if "answer" in actions:
        return "Awaiting Response"
    if "review_request" in actions:
        return "Awaiting Review Request"
    if "approve" in actions or "approve_batch" in actions:
        return "Awaiting Approval"

    return get_type_name(doc_type, locale)


# ── Settings view ─────────────────────────────────────────────────────────────

def get_settings_view() -> dict:
    """Return the integrated data used by the Settings screen.

    Merge allowed_projects (project/module) with
    project_settings (docs_root/project_root) by project.
    """
    allowed_rows = db.get_allowed_projects()
    ps_rows = db.get_project_settings()

    allowed_project_names = {row["project"] for row in allowed_rows}
    ps_map: dict[str, dict] = {r["project"]: r for r in ps_rows}

    all_projects = sorted(allowed_project_names | set(ps_map.keys()))

    project_settings_view: list[dict] = []
    for p in all_projects:
        ps = ps_map.get(p, {})
        project_settings_view.append({
            "project": p,
            "docs_root": ps.get("docs_root", ""),
            "project_root": ps.get("project_root", ""),
            "updated_at": ps.get("updated_at", ""),
        })

    return {
        "project_settings_view": project_settings_view,
        "allowed_projects": allowed_rows,
    }


def get_group_list(status: str | None = None, locale: str = "en") -> dict:
    """Fetch the group list."""
    groups = db.get_all_groups(status=status)
    items: list[dict] = []
    for g in groups:
        gid = g["group_id"]
        docs = db.get_documents_by_group_id(
            gid,
            exclude_types=GROUP_HISTORY_EXCLUDED_TYPES,
            exclude_statuses=GROUP_HISTORY_EXCLUDED_STATUSES,
        )
        last_doc = docs[-1] if docs else None
        group_status = (g.get("status") or "").upper()
        current_stage = (
            _compute_current_stage(last_doc["type"], last_doc.get("status", ""), locale)
            if last_doc else "-"
        )
        if group_status == "CLOSED":
            current_stage = "Group Closed"
        elif group_status == "DISCARDED":
            current_stage = "Group Disposed"
        items.append({
            **g,
            "group_status": group_status,
            "last_action": {
                "type": last_doc["type"] if last_doc else "",
                "type_label": get_type_name(last_doc["type"], locale) if last_doc else "",
                "created_at": last_doc.get("created_at", "") if last_doc else "",
            },
            "current_stage": current_stage,
            "document_count": len(docs),
        })
    return {"groups": items}


def get_group_detail(group_id: str, locale: str = "en") -> dict | None:
    """Group details (document history + whether it can be closed)."""
    group = db.get_group(group_id)
    if group is None:
        return None

    group_status = (group.get("status") or "").upper()
    can_document_actions = group_status == "OPEN"
    docs = db.get_documents_by_group_id(
        group_id,
        exclude_types=GROUP_HISTORY_EXCLUDED_TYPES,
        exclude_statuses=GROUP_HISTORY_EXCLUDED_STATUSES,
    )
    can_close, close_reason = _can_close_group(group_id, docs)
    # fix: group-level events now live in the dedicated group_events table
    # (FK → groups) instead of the document-scoped events table. See migration 048.
    group_events = [
        {
            **event,
            "event_label": _build_group_event_label(event.get("event_type", "")),
            "reason_label": _get_group_action_reason_label(event.get("reason", "")),
        }
        for event in db.get_group_events(group_id)
        if event.get("event_type") in {"group_closed", "group_disposed"}
    ]

    doc_items: list[dict] = []
    for i, d in enumerate(docs, 1):
        # T032: for A type, include answer_generated when looking up memo_file
        memo_file = _get_doc_memo_file(d)
        resolved_path = None
        location_key = "missing"
        if memo_file:
            resolved_path, location_key = _find_file_location_in_any_bucket(memo_file)
        file_path = ""
        if resolved_path:
            try:
                file_path = os.path.abspath(resolved_path)
            except ValueError:
                file_path = ""

        doc_type = d["type"]
        doc_status = d.get("status", "")
        is_actionable = can_document_actions and doc_status == "open"
        status_label = _build_status_label(doc_status, location_key)
        next_action = _build_next_action_label(doc_type, doc_status, locale)
        # T034: flag indicating that D type follows the DC approval path
        is_d_apply_excluded = doc_type in ("D", "DB", "P", "L")
        doc_items.append({
            "seq": i,
            "id": d["id"],
            "doc_id": d["doc_id"],
            "type": doc_type,
            "type_label": get_type_name(doc_type, locale),
            "title": d["title"],
            "status": doc_status,
            "status_label": status_label,
            "created_at": d.get("created_at", ""),
            "file_path": file_path,
            "location": location_key,
            "location_label": LOCATION_LABELS.get(location_key, location_key),
            "next_action": next_action,
            "is_approvable": is_actionable and doc_type in APPROVABLE_TYPES,
            "is_rejectable": is_actionable and doc_type in APPROVABLE_TYPES,
            "is_review_requestable": is_actionable and doc_type in REVIEW_REQUEST_TYPES,
            "is_revision_requestable": is_actionable and doc_type in REVISION_REQUEST_TYPES,
            "is_resumable": can_document_actions and doc_status == "rejected" and doc_type in APPROVABLE_TYPES,
            "is_dc": doc_type == "DC",
            "is_d_apply_excluded": is_d_apply_excluded,  # T034
            "template_sections": _parse_template_headings(doc_type) if doc_type in ("NR", "TR") else [],
            "dc_review_presets": DC_REVIEW_PRESETS if doc_type == "DC" else [],
            "dc_approval": _build_dc_approval_preview(d) if doc_type == "DC" else {},
            "reject_reason": _get_reject_reason(d["doc_id"]) if doc_status == "rejected" else "",
        })

    next_action_context = _resolve_group_next_action_context(
        docs,
        group_id,
        str(group.get("project_id") or ""),
        str(group.get("module") or ""),
        locale,
    )
    next_action_flow_rows = [
        {
            "current": current_type,
            "next": list(next_types),
            "is_active": current_type == next_action_context["current_action_type"],
        }
        for current_type, next_types in GROUP_NEXT_ACTION_FLOW.items()
    ]

    return {
        **group,
        "documents": doc_items,
        "group_events": group_events,
        "can_close": can_close,
        "close_reason": close_reason,
        "group_action_reason_options": GROUP_ACTION_REASON_OPTIONS,
        "can_terminal_action": group_status == "OPEN",
        "can_document_actions": can_document_actions,
        "tv_tvr_sets": _build_tv_tvr_sets(docs),
        "next_action_candidates": next_action_context["next_action_candidates"],
        "next_action_candidate_types": [
            item["type"] for item in next_action_context["next_action_candidates"]
        ],
        "selected_next_action_type": next_action_context["selected_next_action_type"],
        "current_action_type": next_action_context["current_action_type"],
        "next_action_flow_rows": next_action_flow_rows,
    }


def _build_tv_tvr_sets(docs: list[dict]) -> list[dict]:
    """Build the list of TV/TVR sets keyed by T from the group document list (D008 §Task 2).

    Returns: [
        {
            "t_doc_id": str,
            "t_title": str,
            "t_status": str,
            "tv": [<TV doc + tv_status field>],
            "tvr": [<TVR doc>],
        }, ...
    ]
    Ordered by latest T first (id DESC).
    """
    t_docs = [d for d in docs if d.get("type") == "T"]
    t_docs_sorted = sorted(t_docs, key=lambda d: d.get("id") or 0, reverse=True)
    sets: list[dict] = []
    for t in t_docs_sorted:
        chain = db.get_tv_tvr_chain(t["doc_id"])
        sets.append({
            "t_doc_id": t["doc_id"],
            "t_title": t.get("title") or "",
            "t_status": t.get("status") or "",
            "tv": chain.get("tv", []),
            "tvr": chain.get("tvr", []),
        })
    return sets
