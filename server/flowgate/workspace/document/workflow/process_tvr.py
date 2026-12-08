"""FlowGate — TVR operations, follow-ups and TV/TVR details of the process flow service.

Split out of ``process.py``, which re-exports every name defined here.
"""
from __future__ import annotations

import os
from datetime import datetime
from typing import Any

from flowgate.infra import db
from flowgate.workspace.document.core import header_lint as linter
from flowgate.workspace.project.numbering import service as numbering_service
from flowgate.workspace.document.workflow.process_helpers import _slugify, document_write_ports
from flowgate.workspace.document.workflow.process_migration import _resolve_unique_filename
from flowgate.workspace.document.workflow.process_tv_support import (
    _build_tvr_file_content, _find_test_report_path, _FOLLOWUP_VALUES, _move_test_report_to_archive,
    _sanitize_title, _transition_tv_status, _tv_doc_to_number, _tv_error, _TV_TVR_ELIGIBLE,
    _TVR_APPROVABLE_STATUSES, _write_test_report_file, TV_STATUS_CLOSED, TV_STATUS_FAIL, TV_STATUS_OPEN,
    TV_STATUS_PASS, TV_STATUS_REJECT, TV_STATUS_RUNNING,
)


# ── TVR creation ──────────────────────────────────────────────────────────────

def create_tvr(tv_doc_id: str, summary_status_override: str | None = None) -> dict:
    doc = db.get_document_by_id(tv_doc_id)
    if doc is None or doc.get("type") != "TV":
        return _tv_error("TV document not found", code="not_found")

    ts = db.get_tv_status(tv_doc_id)
    current = (ts or {}).get("tv_status") or TV_STATUS_OPEN
    if current not in _TV_TVR_ELIGIBLE and summary_status_override != TV_STATUS_CLOSED:
        return _tv_error(
            f"TVR can only be created in Pass/Fail/Closed status (current: {current})",
            code="invalid_transition",
        )

    # Check existing TVR (L001 §3: do not create a new one unless accepted; use the existing draft)
    existing = db.get_documents_by_target_id(tv_doc_id, types=("TVR",))
    for ex in existing:
        if ex.get("status") != "accepted":
            return {
                "status": "success",
                "tvr_doc_id": ex["doc_id"],
                "existing": True,
            }

    project = doc.get("project") or ""
    module = doc.get("module") or ""
    tv_num = _tv_doc_to_number(tv_doc_id)
    if tv_num is None:
        return _tv_error(f"Failed to parse TV number: {tv_doc_id}")
    tvr_doc_id = db.build_tvr_doc_id(project, module, tv_num)

    if db.get_document_by_id(tvr_doc_id):
        # A TVR with the same number already exists — defensive branch
        return _tv_error(
            f"TVR document ID is already in use: {tvr_doc_id}",
            code="invalid_transition",
        )

    summary_status = summary_status_override or current
    scenarios = db.get_tv_scenarios(tv_doc_id)
    title = f"{doc.get('title') or tv_doc_id} — TVR"
    title = _sanitize_title(title)

    content = _build_tvr_file_content(
        doc_id=tvr_doc_id,
        group_id=doc.get("group_id") or "",
        project=project, module=module,
        target_id=tv_doc_id, title=title,
        summary_status=summary_status,
        scenarios=scenarios,
    )
    filename = _write_test_report_file(tvr_doc_id, content)

    try:
        db.insert_document(
            doc_id=tvr_doc_id, doc_type="TVR",
            project=project, module=module or None, title=title,
            target_id=tv_doc_id, group_id=doc.get("group_id"),
            priority=(doc.get("priority") or "medium"),
            status="draft",
        )
    except Exception:
        p = os.path.join(db.TEST_REPORTS_DIR, filename)
        if os.path.exists(p):
            document_write_ports.write_gate("paths", [p], lambda: os.remove(p))
        raise
    db.update_document_fields(tvr_doc_id, seq_num=tv_num)
    db.insert_event(tvr_doc_id, "created", memo_file=filename,
                    related_target_id=tv_doc_id)

    group_id = (doc.get("group_id") or "").strip()
    if group_id:
        db.update_group_updated_at(group_id)

    return {
        "status": "success",
        "tvr_doc_id": tvr_doc_id,
        "filename": filename,
        "summary_status": summary_status,
    }


# ── TVR approval ──────────────────────────────────────────────────────────────

def approve_tvr(tvr_doc_id: str) -> dict:
    tvr_doc = db.get_document_by_id(tvr_doc_id)
    if tvr_doc is None or tvr_doc.get("type") != "TVR":
        return _tv_error("TVR document not found", code="not_found")
    current_status = (tvr_doc.get("status") or "").strip().lower()
    if current_status not in _TVR_APPROVABLE_STATUSES:
        return _tv_error(
            f"Only TVRs in draft/open status can be approved (current: {current_status})",
            code="invalid_transition",
        )

    tv_doc_id = (tvr_doc.get("target_id") or "").strip()
    # Update TVR status
    db.update_document_fields(tvr_doc_id, status="accepted")

    db.insert_event(tvr_doc_id, "tvr_accepted",
                    related_doc_id=tvr_doc.get("doc_id"))

    # All linked TVRs are accepted → TV Closed
    tv_closed = False
    if tv_doc_id:
        siblings_refresh = db.get_documents_by_target_id(tv_doc_id, types=("TVR",))
        if siblings_refresh and all(
            (s.get("status") or "") == "accepted" for s in siblings_refresh
        ):
            ts = db.get_tv_status(tv_doc_id) or {}
            current_tv_status = ts.get("tv_status") or TV_STATUS_OPEN
            if current_tv_status in {TV_STATUS_PASS, TV_STATUS_FAIL, TV_STATUS_RUNNING}:
                _transition_tv_status(
                    tv_doc_id, TV_STATUS_CLOSED,
                    done=ts.get("progress_done", 0),
                    total=ts.get("progress_total", 0),
                )
                db.insert_event(tv_doc_id, "tv_closed",
                                note="tvr_accepted",
                                related_doc_id=tvr_doc.get("doc_id"))
                tv_closed = True

    # Archive
    if tv_closed and tv_doc_id:
        _maybe_archive_previous_set(tv_doc_id)

    group_id = (tvr_doc.get("group_id") or "").strip()
    if group_id:
        db.update_group_updated_at(group_id)

    return {
        "status": "success",
        "tvr_doc_id": tvr_doc.get("doc_id"),
        "tv_closed": tv_closed,
    }


def _resolve_tvr_id_for_update(tvr_doc: dict) -> str:
    return tvr_doc.get("doc_id") or ""


# ── TVR rejection and follow-up branching ─────────────────────────────────────

def reject_tvr(tvr_doc_id: str, rejection_reason: str, followup: str) -> dict:
    rejection_reason = (rejection_reason or "").strip()
    followup = (followup or "").strip().lower()
    if not rejection_reason:
        return _tv_error("rejection_reason is required")
    if followup not in _FOLLOWUP_VALUES:
        return _tv_error(
            f"Invalid followup: {followup} (allowed: {', '.join(sorted(_FOLLOWUP_VALUES))})"
        )

    tvr_doc = db.get_document_by_id(tvr_doc_id)
    if tvr_doc is None or tvr_doc.get("type") != "TVR":
        return _tv_error("TVR document not found", code="not_found")
    current_status = (tvr_doc.get("status") or "").strip().lower()
    if current_status not in _TVR_APPROVABLE_STATUSES:
        return _tv_error(
            f"Only TVRs in draft/open status can be rejected (current: {current_status})",
            code="invalid_transition",
        )

    tv_doc_id = (tvr_doc.get("target_id") or "").strip()
    tv_doc = db.get_document_by_id(tv_doc_id) if tv_doc_id else None

    # Update TVR status
    db.update_document_fields(tvr_doc_id, status="rejected")
    db.insert_event(
        tvr_doc_id, "tvr_rejected",
        reason=rejection_reason, note=f"followup={followup}",
    )

    result: dict[str, Any] = {
        "status": "success",
        "tvr_doc_id": tvr_doc_id,
        "followup": followup,
    }

    # Common path: transition TV → Reject
    # (Reject remains the default even outside the user_edit path)
    tv_status_before = None
    if tv_doc:
        ts = db.get_tv_status(tv_doc_id) or {}
        tv_status_before = ts.get("tv_status")
        _transition_tv_status(
            tv_doc_id, TV_STATUS_REJECT,
            done=ts.get("progress_done", 0),
            total=ts.get("progress_total", 0),
        )
        db.insert_event(tv_doc_id, "tv_reject",
                        related_doc_id=tvr_doc_id,
                        note=f"followup={followup}")

    if followup == "rerun_t" and tv_doc:
        rerun = _followup_rerun_t(tv_doc, tvr_doc)
        result.update(rerun)
    elif followup == "tv_fix" and tv_doc:
        # Keep the existing TV as Reject. Leave new TV numbering as a manual trigger.
        # Set the review_required flag
        db.set_review_required(tv_doc_id, True)
        db.insert_event(tv_doc_id, "tv_review_flagged",
                        note="followup=tv_fix")
        result["tv_fix"] = {"tv_doc_id": tv_doc_id, "note": "tv_fix path — new TV numbering is manual"}
    elif followup == "user_edit":
        # No file move and no new numbering. TV status was already changed to Reject above.
        result["user_edit"] = {"tv_doc_id": tv_doc_id, "note": "user_edit path — keep file"}
    elif followup == "design_reopen" and tv_doc:
        reopen = _followup_design_reopen(tv_doc, tvr_doc)
        result.update(reopen)

    group_id = (tvr_doc.get("group_id") or "").strip()
    if group_id:
        db.update_group_updated_at(group_id)

    if tv_status_before is not None:
        result["tv_status_before"] = tv_status_before
        result["tv_status"] = TV_STATUS_REJECT
    return result


def _followup_rerun_t(tv_doc: dict, tvr_doc: dict) -> dict:
    """rerun_t: create a new T draft + mark the original TV review_required + set state to Reject."""
    project = tv_doc.get("project") or ""
    module = tv_doc.get("module") or ""
    group_id = tv_doc.get("group_id") or ""
    tv_doc_id = tv_doc.get("doc_id") or ""
    tvr_doc_id = tvr_doc.get("doc_id") or ""
    previous_t = (tv_doc.get("target_id") or "").strip()

    # Reserve the new T number (reusing the existing numbering rules)
    seq = db.get_next_number(project, module, "T")
    new_t_num = seq
    new_t_doc_id = db.build_t_doc_id(project, module, new_t_num)
    new_title = f"Rerun T — {tv_doc.get('title') or tv_doc_id} (from {tvr_doc_id})"

    # Create the draft file in inbox/
    filename = _create_rerun_t_inbox_draft(
        new_t_doc_id=new_t_doc_id, project=project, module=module,
        group_id=group_id, title=new_title,
        previous_t=previous_t, triggered_by=tvr_doc_id,
        priority=(tv_doc.get("priority") or "medium"),
    )

    # DB registration: status=draft, direction marked
    db.insert_document(
        doc_id=new_t_doc_id, doc_type="T", project=project,
        module=module or None, title=new_title,
        target_id=previous_t or None,
        group_id=group_id or None,
        priority=(tv_doc.get("priority") or "medium"),
        status="draft", direction="inbox",
    )
    db.update_document_fields(
        new_t_doc_id,
        previous_t=previous_t or None,
        triggered_by=tvr_doc_id,
    )
    db.insert_event(new_t_doc_id, "t_created_rerun",
                    memo_file=filename,
                    related_doc_id=tvr_doc_id,
                    related_target_id=previous_t or None,
                    note=f"previous_t={previous_t} status=draft")

    # Original TV: review_required=true
    db.set_review_required(tv_doc_id, True)
    db.insert_event(tv_doc_id, "tv_review_flagged",
                    note="followup=rerun_t",
                    related_doc_id=new_t_doc_id)

    return {
        "rerun_t": {
            "new_t_doc_id": new_t_doc_id,
            "filename": filename,
            "previous_t": previous_t,
            "triggered_by": tvr_doc_id,
        }
    }


def _create_rerun_t_inbox_draft(
    *, new_t_doc_id: str, project: str, module: str,
    group_id: str, title: str,
    previous_t: str, triggered_by: str, priority: str,
) -> str:
    os.makedirs(db.INBOX_DIR, exist_ok=True)
    filename = f"T_{_slugify(new_t_doc_id + '_' + title)}.md"
    filename = _resolve_unique_filename(db.INBOX_DIR, filename)
    safe_priority = priority if priority in linter.VALID_PRIORITIES else "medium"
    now = datetime.now().strftime("%Y-%m-%d %H:%M")

    lines = [
        "---",
        f"group_id: {group_id}",
        "type: T",
        f"doc_id: {new_t_doc_id}",
        f"project: {project}",
        f"module: {module}",
        f"title: {title}",
        f"priority: {safe_priority}",
        f"target_id: {previous_t}",
        f"previous_t: {previous_t}",
        f"triggered_by: {triggered_by}",
        "status: draft",
        "next: TR",
        "---",
        "",
        "## Background",
        "",
        f"- Previous T: {previous_t}",
        f"- Trigger: {triggered_by} (TVR rejected)",
        f"- Created At: {now}",
        "",
        "## Rework Scope",
        "",
        "- Review the rejection reason and specify the scope of the required changes.",
        "- If needed, also list items for strengthening the TV scenarios.",
        "",
    ]
    path = os.path.join(db.INBOX_DIR, filename)
    with document_write_ports.write_paths([path]), open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    return filename


def _followup_design_reopen(tv_doc: dict, tvr_doc: dict) -> dict:
    """design_reopen: create one DS draft + mark TV review_required + set state to Reject."""
    project = tv_doc.get("project") or ""
    module = tv_doc.get("module") or ""
    group_id = tv_doc.get("group_id") or ""
    tv_doc_id = tv_doc.get("doc_id") or ""
    tvr_doc_id = tvr_doc.get("doc_id") or ""

    # Look up existing DS / D
    prev_ds = db.get_latest_ds_in_group(group_id) if group_id else None
    prev_d = db.get_latest_d_in_group(group_id) if group_id else None
    previous_ds = (prev_ds or {}).get("doc_id") or ""
    target_d = (prev_d or {}).get("doc_id") or previous_ds

    # Reserve the DS number
    if not group_id:
        raise ValueError(f"DS numbering failed: group_id is missing (tv_doc={tv_doc_id})")
    ds_code = numbering_service.reserve_document(
        group_id, "DS", module=module or "none"
    )
    new_ds_doc_id = f"{group_id}.{ds_code}"
    new_title = f"Design Rework Request — {tv_doc.get('title') or tv_doc_id} (from {tvr_doc_id})"

    filename = _create_design_reopen_ds_draft(
        new_ds_doc_id=new_ds_doc_id, project=project, module=module,
        group_id=group_id, title=new_title,
        target_d=target_d, previous_ds=previous_ds, triggered_by=tvr_doc_id,
        priority=(tv_doc.get("priority") or "medium"),
    )

    db.insert_document(
        doc_id=new_ds_doc_id, doc_type="DS", project=project,
        module=module or None, title=new_title,
        target_id=target_d or None,
        group_id=group_id or None,
        priority=(tv_doc.get("priority") or "medium"),
        status="draft", direction="inbox",
    )
    db.update_document_fields(
        new_ds_doc_id,
        previous_ds=previous_ds or None,
        triggered_by=tvr_doc_id,
    )
    db.insert_event(new_ds_doc_id, "ds_created_reopen",
                    memo_file=filename,
                    related_doc_id=tvr_doc_id,
                    related_target_id=target_d or None,
                    note=f"previous_ds={previous_ds}")

    db.set_review_required(tv_doc_id, True)
    db.insert_event(tv_doc_id, "tv_review_flagged",
                    note="followup=design_reopen",
                    related_doc_id=new_ds_doc_id)

    return {
        "design_reopen": {
            "new_ds_doc_id": new_ds_doc_id,
            "filename": filename,
            "previous_ds": previous_ds,
            "target_d": target_d,
            "triggered_by": tvr_doc_id,
        }
    }


def _create_design_reopen_ds_draft(
    *, new_ds_doc_id: str, project: str, module: str,
    group_id: str, title: str,
    target_d: str, previous_ds: str, triggered_by: str, priority: str,
) -> str:
    """Save the DS draft created by design_reopen.

    The default save location is `_documents/FlowGate/10_requirements/`.
    At the same time, because DS is not connected to the existing intake
    pipeline, it leaves no copy in `inbox/` and exists only as a memo for
    design re-review. (Automatic D/P/L/DB bundle creation is out of scope.)
    """
    os.makedirs(db.DESIGN_REOPEN_DIR, exist_ok=True)
    filename = f"{new_ds_doc_id}_{_slugify(title)}.md"
    safe_priority = priority if priority in linter.VALID_PRIORITIES else "medium"
    now = datetime.now().strftime("%Y-%m-%d %H:%M")

    lines = [
        "---",
        f"group_id: {group_id}",
        "type: DS",
        f"doc_id: {new_ds_doc_id}",
        f"project: {project}",
        f"module: {module}",
        f"title: {title}",
        f"priority: {safe_priority}",
        f"target_id: {target_d}",
        f"previous_ds: {previous_ds}",
        f"triggered_by: {triggered_by}",
        "status: draft",
        "next: D",
        "---",
        "",
        "## Background",
        "",
        f"- Cause: TVR rejection (design_reopen) — {triggered_by}",
        f"- Previous DS: {previous_ds}",
        f"- Target D: {target_d}",
        f"- Created At: {now}",
        "",
        "## Redesign Scope",
        "",
        "- Identify which areas among D / P / L / DB require changes.",
        "- Automatic numbering covers one DS only; D/P/L/DB proceed separately.",
        "",
    ]
    path = os.path.join(db.DESIGN_REOPEN_DIR, filename)
    with document_write_ports.write_paths([path]), open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    return filename


# ── Archive (DB001 §6) ────────────────────────────────────────────────────────

def _maybe_archive_previous_set(current_tv_doc_id: str) -> None:
    """When the current TV reaches Closed, move the previous set to the archive if one exists."""
    current = db.get_document_by_id(current_tv_doc_id)
    if current is None:
        return
    target_id = (current.get("target_id") or "").strip()
    if not target_id:
        return
    previous = db.get_previous_active_tv(target_id, current_tv_doc_id)
    if previous is None:
        return

    prev_tv_id = previous.get("doc_id") or ""
    prev_memo = db.get_created_memo_file(prev_tv_id)
    if prev_memo:
        _move_test_report_to_archive(prev_memo)
    # Move linked TVRs together as well
    prev_tvrs = db.get_documents_by_target_id(prev_tv_id, types=("TVR",))
    for tvr in prev_tvrs:
        tvr_memo = db.get_created_memo_file(tvr.get("doc_id") or "")
        if tvr_memo:
            _move_test_report_to_archive(tvr_memo)

    db.set_superseded_by(prev_tv_id, current_tv_doc_id)
    db.insert_event(prev_tv_id, "tv_superseded",
                    note=f"by={current_tv_doc_id}")


# ── Detail lookup (including TV/TVR-specific file paths) ─────────────────────

def get_tv_detail(tv_doc_id: str) -> dict | None:
    doc = db.get_document_by_id(tv_doc_id)
    if doc is None or doc.get("type") != "TV":
        return None
    ts = db.get_tv_status(tv_doc_id) or {}
    scenarios = db.get_tv_scenarios(tv_doc_id)
    clear_scope = db.get_tv_clear_scope(tv_doc_id) or {}
    tvrs = db.get_documents_by_target_id(tv_doc_id, types=("TVR",))
    events = db.get_events_by_doc_id(tv_doc_id)
    memo_file = db.get_created_memo_file(tv_doc_id)
    file_path = _find_test_report_path(memo_file) if memo_file else None
    return {
        "doc": doc,
        "tv_status": ts,
        "scenarios": scenarios,
        "clear_scope": clear_scope,
        "tvrs": tvrs,
        "events": events,
        "filename": memo_file,
        "file_path": os.path.abspath(file_path) if file_path else "",
    }


def get_tvr_detail(tvr_doc_id: str) -> dict | None:
    doc = db.get_document_by_id(tvr_doc_id)
    if doc is None or doc.get("type") != "TVR":
        return None
    tv_doc_id = (doc.get("target_id") or "").strip()
    tv_doc = db.get_document_by_id(tv_doc_id) if tv_doc_id else None
    events = db.get_events_by_doc_id(tvr_doc_id)
    memo_file = db.get_created_memo_file(tvr_doc_id)
    file_path = _find_test_report_path(memo_file) if memo_file else None
    return {
        "doc": doc,
        "tv_doc": tv_doc,
        "events": events,
        "filename": memo_file,
        "file_path": os.path.abspath(file_path) if file_path else "",
    }
