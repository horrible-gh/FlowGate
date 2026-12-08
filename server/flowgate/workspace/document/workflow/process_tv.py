"""FlowGate — TV operations of the process flow service.

Split out of ``process.py``, which re-exports every name defined here.
"""
from __future__ import annotations

import os

from flowgate.infra import db
from flowgate.workspace.document.core import header_lint as linter
from flowgate.workspace.document.workflow.process_helpers import document_write_ports
from flowgate.workspace.document.workflow.process_tv_support import (
    _apply_aggregate, _build_tv_file_content, _parse_scenarios_json, _run_clear, _sanitize_title, _t_doc_to_number,
    _transition_tv_status, _tv_error, _TV_PERMIT_SCENARIO_APPEND, _TV_T_ALLOWED_STATUS, _write_test_report_file,
    TV_STATUS_CLOSED, TV_STATUS_DISCARDED, TV_STATUS_FAIL, TV_STATUS_OPEN, TV_STATUS_PASS, TV_STATUS_RUNNING,
)
from flowgate.workspace.document.workflow.process_tvr import _maybe_archive_previous_set, create_tvr


# ── TV creation ───────────────────────────────────────────────────────────────

def create_tv(
    *,
    target_id: str,
    tv_type: str,
    title: str,
    project: str,
    module: str | None,
    refs: list[str] | None = None,
    clear_db: bool = True,
    clear_fs: bool = True,
    clear_cache: bool = False,
    clear_logs: bool = False,
    pass_criteria: str = "all",
    scenarios_json: str | None = None,
    previous_tv: str | None = None,
    worker_tier: str | None = None,
    author_type: str = "worker",
    requested_by: str | None = None,
) -> dict:
    """Create a new TV document (P001 §2-1)."""
    errors: list[str] = []
    target_id = (target_id or "").strip()
    tv_type = (tv_type or "").strip().lower()
    title = _sanitize_title(title)
    project = (project or "").strip()
    module = (module or "").strip()
    pass_criteria = (pass_criteria or "all").strip().lower()

    if not target_id:
        errors.append("target_id is required")
    if tv_type not in linter.VALID_TV_TYPES:
        errors.append(f"Invalid tv_type: {tv_type}")
    if not title:
        errors.append("title is required")
    if not project:
        errors.append("project is required")
    if pass_criteria not in linter.VALID_PASS_CRITERIA:
        errors.append(f"Invalid pass_criteria: {pass_criteria}")
    if errors:
        return _tv_error("; ".join(errors))

    # Verify the corresponding T (L001 §1, §3)
    t_doc = db.get_document_by_id(target_id)
    if t_doc is None or t_doc.get("type") != "T":
        return _tv_error(f"Corresponding T document not found: {target_id}",
                        code="target_not_found")
    t_status = (t_doc.get("status") or "").strip().lower()
    if t_status not in _TV_T_ALLOWED_STATUS:
        return _tv_error(
            f"The corresponding T is not in accepted/monitoring/done/closed status: {t_status}",
            code="target_state",
        )

    # Prevent duplicate active TVs (L001 §3)
    existing_active = db.get_active_tv_for_t(target_id)
    if existing_active:
        return _tv_error(
            f"This T already has an active TV: {existing_active.get('doc_id')}",
            code="invalid_transition",
        )

    # Parse scenarios
    titles, parse_err = _parse_scenarios_json(scenarios_json)
    if parse_err:
        return _tv_error(parse_err)

    # Reserve the TV doc_id (same number as T)
    t_num = _t_doc_to_number(target_id)
    if t_num is None:
        return _tv_error(f"Failed to parse T number: {target_id}")
    tv_doc_id = db.build_tv_doc_id(project, module, t_num)

    # Block if the same doc_id already exists (L001 §5-4: reusing the same number is forbidden)
    if db.get_document_by_id(tv_doc_id):
        return _tv_error(
            f"TV document ID is already in use: {tv_doc_id}. Proceed via the rerun-T path.",
            code="invalid_transition",
        )

    group_id = (t_doc.get("group_id") or "").strip()
    refs = refs or []

    content = _build_tv_file_content(
        doc_id=tv_doc_id, group_id=group_id, project=project,
        module=module or "", target_id=target_id, title=title,
        tv_type=tv_type, pass_criteria=pass_criteria,
        worker_tier=worker_tier, previous_tv=previous_tv, refs=refs,
        clear_db=clear_db, clear_fs=clear_fs,
        clear_cache=clear_cache, clear_logs=clear_logs,
        scenarios=titles,
    )
    filename = _write_test_report_file(tv_doc_id, content)

    # DB: document + tv_status + tv_scenarios + tv_clear_scope
    try:
        db.insert_document(
            doc_id=tv_doc_id, doc_type="TV",
            project=project, module=module or None, title=title,
            target_id=target_id, group_id=group_id or None,
            priority=(t_doc.get("priority") or "medium"),
            status="open",
        )
    except Exception:
        archive_path = os.path.join(db.TEST_REPORTS_DIR, filename)
        if os.path.exists(archive_path):
            document_write_ports.write_gate("paths", [archive_path], lambda: os.remove(archive_path))
        raise
    db.update_document_fields(
        tv_doc_id,
        tv_type=tv_type,
        pass_criteria=pass_criteria,
        worker_tier=worker_tier,
        author_type=author_type,
        requested_by=requested_by,
        previous_tv=previous_tv,
        seq_num=t_num,
    )
    db.insert_tv_status(tv_doc_id, tv_status=TV_STATUS_OPEN,
                        progress_done=0, progress_total=len(titles))
    db.insert_tv_clear_scope(
        tv_doc_id,
        clear_db=1 if clear_db else 0,
        clear_fs=1 if clear_fs else 0,
        clear_cache=1 if clear_cache else 0,
        clear_logs=1 if clear_logs else 0,
    )
    if titles:
        db.insert_tv_scenarios_bulk(tv_doc_id, titles, source="worker")
    db.insert_event(tv_doc_id, "created", memo_file=filename,
                    related_target_id=target_id)
    if group_id:
        db.update_group_updated_at(group_id)

    return {
        "status": "success",
        "tv_doc_id": tv_doc_id,
        "filename": filename,
        "group_id": group_id,
        "progress_total": len(titles),
    }


# ── TV approval (Open → Running) ──────────────────────────────────────────────

def approve_tv(tv_doc_id: str) -> dict:
    doc = db.get_document_by_id(tv_doc_id)
    if doc is None or doc.get("type") != "TV":
        return _tv_error("TV document not found", code="not_found")

    ts = db.get_tv_status(tv_doc_id)
    current = (ts or {}).get("tv_status") or TV_STATUS_OPEN
    if current != TV_STATUS_OPEN:
        return _tv_error(
            f"Only TVs in Open status can be approved (current: {current})",
            code="invalid_transition", **{"from": current, "to": TV_STATUS_RUNNING},
        )

    # Environment lock (L001 §3, MEMO_023 Q-09)
    busy = db.get_running_tv_in_env(
        doc.get("project") or "", doc.get("module"),
        exclude_tv_doc_id=tv_doc_id,
    )
    if busy:
        db.insert_event(tv_doc_id, "tv_env_busy",
                        note=f"active_tv={busy.get('doc_id')}")
        return {
            "status": "error",
            "error": "env_busy",
            "active_tv": busy.get("doc_id"),
            "message": "Another TV is currently running",
            "http_status": 423,
        }

    _transition_tv_status(tv_doc_id, TV_STATUS_RUNNING,
                          done=(ts or {}).get("progress_done", 0),
                          total=(ts or {}).get("progress_total", 0))
    db.insert_event(tv_doc_id, "tv_approved")
    group_id = (doc.get("group_id") or "").strip()
    if group_id:
        db.update_group_updated_at(group_id)

    return {"status": "success", "tv_doc_id": tv_doc_id, "tv_status": TV_STATUS_RUNNING}


# ── Scenario result input ─────────────────────────────────────────────────────

def input_scenario_result(tv_doc_id: str, scenario_idx: int,
                          result: str, note: str | None = None) -> dict:
    doc = db.get_document_by_id(tv_doc_id)
    if doc is None or doc.get("type") != "TV":
        return _tv_error("TV document not found", code="not_found")

    result = (result or "").strip().lower()
    if result not in ("pass", "fail", "skip", "hold"):
        return _tv_error(f"Invalid result: {result}")

    if result in ("fail", "skip", "hold") and not (note or "").strip():
        return _tv_error(f"{result} result requires note (reason).")

    ts = db.get_tv_status(tv_doc_id)
    current = (ts or {}).get("tv_status") or TV_STATUS_OPEN
    if current != TV_STATUS_RUNNING:
        return _tv_error(
            f"Results can only be entered in Running status (current: {current})",
            code="invalid_transition",
        )

    scenarios = db.get_tv_scenarios(tv_doc_id)
    target = next((s for s in scenarios if s.get("scenario_idx") == scenario_idx), None)
    if target is None:
        return _tv_error(f"Scenario not found: idx={scenario_idx}", code="not_found")
    if target.get("disabled"):
        return _tv_error(f"Scenario is disabled: idx={scenario_idx}")

    db.update_tv_scenario_result(tv_doc_id, scenario_idx, result, note=note or None)
    db.insert_event(tv_doc_id, "tv_scenario_result",
                    note=f"S{scenario_idx} {result}: {(note or '').strip()[:80]}")

    new_status, done, total = _apply_aggregate(tv_doc_id)
    return {
        "status": "success",
        "tv_status": new_status,
        "progress": f"{done}/{total}",
        "scenario": {"id": scenario_idx, "result": result},
    }


# ── hold → skip transition ────────────────────────────────────────────────────

def hold_to_skip(tv_doc_id: str, scenario_idx: int, reason: str) -> dict:
    reason = (reason or "").strip()
    if not reason:
        return _tv_error("reason is required")
    doc = db.get_document_by_id(tv_doc_id)
    if doc is None or doc.get("type") != "TV":
        return _tv_error("TV document not found", code="not_found")

    ts = db.get_tv_status(tv_doc_id)
    current = (ts or {}).get("tv_status") or TV_STATUS_OPEN
    if current != TV_STATUS_RUNNING:
        return _tv_error(
            f"hold→skip transitions are only allowed in Running status (current: {current})",
            code="invalid_transition",
        )

    scenarios = db.get_tv_scenarios(tv_doc_id)
    target = next((s for s in scenarios if s.get("scenario_idx") == scenario_idx), None)
    if target is None:
        return _tv_error(f"Scenario not found: idx={scenario_idx}",
                        code="not_found")
    if (target.get("result") or "").lower() != "hold":
        return _tv_error(f"Not in hold status: idx={scenario_idx}",
                        code="invalid_transition")

    db.update_tv_scenario_hold_to_skip(tv_doc_id, scenario_idx, reason)
    db.insert_event(tv_doc_id, "tv_scenario_hold_to_skip",
                    note=f"idx={scenario_idx} reason={reason[:80]}")
    new_status, done, total = _apply_aggregate(tv_doc_id)
    return {
        "status": "success",
        "tv_status": new_status,
        "progress": f"{done}/{total}",
    }


# ── Add scenario ──────────────────────────────────────────────────────────────

def append_scenario(tv_doc_id: str, title: str,
                    precondition: str = "", input_text: str = "",
                    expected: str = "") -> dict:
    title = (title or "").strip()
    if not title:
        return _tv_error("title is required")
    doc = db.get_document_by_id(tv_doc_id)
    if doc is None or doc.get("type") != "TV":
        return _tv_error("TV document not found", code="not_found")

    ts = db.get_tv_status(tv_doc_id)
    current = (ts or {}).get("tv_status") or TV_STATUS_OPEN
    if current not in _TV_PERMIT_SCENARIO_APPEND:
        return _tv_error(
            f"Scenarios can only be added in Open/Running status (current: {current})",
            code="invalid_transition",
        )

    new_idx = db.append_tv_scenario(tv_doc_id, title, source="user")
    db.insert_event(tv_doc_id, "tv_scenario_appended",
                    note=f"idx={new_idx} source=user")

    # Update progress_total and aggregate
    new_status, done, total = _apply_aggregate(tv_doc_id)
    # Open state must not become Running due to aggregation —
    # _apply_aggregate handles only Running.
    if current == TV_STATUS_OPEN:
        total = len([s for s in db.get_tv_scenarios(tv_doc_id) if not s.get("disabled")])
        db.update_tv_status(tv_doc_id, TV_STATUS_OPEN,
                            progress_done=0, progress_total=total)

    return {
        "status": "success",
        "scenario_idx": new_idx,
        "tv_status": (db.get_tv_status(tv_doc_id) or {}).get("tv_status"),
        "progress_total": total,
    }


# ── TV execution (run / clear) ────────────────────────────────────────────────

def run_tv(tv_doc_id: str, mode: str = "full",
           scenario_ids: list[int] | None = None,
           clear_before_run: bool = True) -> dict:
    doc = db.get_document_by_id(tv_doc_id)
    if doc is None or doc.get("type") != "TV":
        return _tv_error("TV document not found", code="not_found")

    ts = db.get_tv_status(tv_doc_id)
    current = (ts or {}).get("tv_status") or TV_STATUS_OPEN
    if current != TV_STATUS_RUNNING:
        return _tv_error(
            f"Execution is only allowed in Running status (current: {current})",
            code="invalid_transition",
        )

    mode = (mode or "full").strip().lower()
    if mode not in ("full", "partial"):
        return _tv_error(f"Invalid mode: {mode}")
    if mode == "partial" and not scenario_ids:
        return _tv_error("scenario_ids are required in partial mode")

    # Re-check the environment lock
    busy = db.get_running_tv_in_env(
        doc.get("project") or "", doc.get("module"),
        exclude_tv_doc_id=tv_doc_id,
    )
    if busy:
        db.insert_event(tv_doc_id, "tv_env_busy",
                        note=f"active_tv={busy.get('doc_id')}")
        return {
            "status": "error",
            "error": "env_busy",
            "active_tv": busy.get("doc_id"),
            "message": "Another TV is currently running",
            "http_status": 423,
        }

    clear_result: dict[str, str] = {}
    scenarios_started = True
    if clear_before_run:
        scope = db.get_tv_clear_scope(tv_doc_id) or {}
        db.insert_event(tv_doc_id, "tv_clear_started",
                        note=f"scope={','.join(k for k in ('clear_db','clear_fs','clear_cache','clear_logs') if scope.get(k))}")
        clear_result = _run_clear(scope)
        if any(v != "ok" for v in clear_result.values()):
            # Clear failed — no automatic rollback; keep Running
            db.insert_event(
                tv_doc_id, "tv_clear_failed",
                note=",".join(f"{k}={v}" for k, v in clear_result.items()),
            )
            return {
                "status": "success",  # Request accepted; expose failure via result flags
                "tv_status": current,
                "clear_result": clear_result,
                "scenarios_started": False,
                "retry_endpoint": f"/flow_gate/tv/{tv_doc_id}/clear/retry",
            }

    # Actual scenario execution is manual and external. The server only keeps the state as Running.
    return {
        "status": "success",
        "tv_status": current,
        "mode": mode,
        "scenario_ids": list(scenario_ids or []),
        "clear_result": clear_result,
        "scenarios_started": scenarios_started,
    }


def retry_clear(tv_doc_id: str) -> dict:
    doc = db.get_document_by_id(tv_doc_id)
    if doc is None or doc.get("type") != "TV":
        return _tv_error("TV document not found", code="not_found")

    ts = db.get_tv_status(tv_doc_id)
    current = (ts or {}).get("tv_status") or TV_STATUS_OPEN
    if current != TV_STATUS_RUNNING:
        return _tv_error(
            f"Clear retry is only allowed in Running status (current: {current})",
            code="invalid_transition",
        )

    scope = db.get_tv_clear_scope(tv_doc_id) or {}
    db.insert_event(tv_doc_id, "tv_clear_retried",
                    note=f"scope={','.join(k for k in ('clear_db','clear_fs','clear_cache','clear_logs') if scope.get(k))}")
    clear_result = _run_clear(scope)
    if any(v != "ok" for v in clear_result.values()):
        db.insert_event(
            tv_doc_id, "tv_clear_failed",
            note=",".join(f"{k}={v}" for k, v in clear_result.items()),
        )
    return {
        "status": "success",
        "tv_status": current,
        "clear_result": clear_result,
    }


# ── Force-stop TV ─────────────────────────────────────────────────────────────

def close_tv_force(tv_doc_id: str, reason: str, create_tvr: bool = False) -> dict:
    reason = (reason or "").strip()
    if not reason:
        return _tv_error("reason is required")
    doc = db.get_document_by_id(tv_doc_id)
    if doc is None or doc.get("type") != "TV":
        return _tv_error("TV document not found", code="not_found")

    ts = db.get_tv_status(tv_doc_id)
    current = (ts or {}).get("tv_status") or TV_STATUS_OPEN
    # L001 §4-1: allow transitions such as Open→discarded, Running→Closed, etc.
    if current == TV_STATUS_OPEN:
        # Not-yet-executed state → mark as discarded
        _transition_tv_status(tv_doc_id, TV_STATUS_DISCARDED,
                              done=(ts or {}).get("progress_done", 0),
                              total=(ts or {}).get("progress_total", 0))
        db.insert_event(tv_doc_id, "tv_discarded", reason=reason)
        return {"status": "success", "tv_status": TV_STATUS_DISCARDED}

    if current not in {TV_STATUS_RUNNING, TV_STATUS_PASS, TV_STATUS_FAIL}:
        return _tv_error(
            f"Force close is only allowed in Running/Pass/Fail status (current: {current})",
            code="invalid_transition",
        )

    _transition_tv_status(tv_doc_id, TV_STATUS_CLOSED,
                          done=(ts or {}).get("progress_done", 0),
                          total=(ts or {}).get("progress_total", 0))
    db.insert_event(tv_doc_id, "tv_closed", reason=reason, note="forced")

    tvr_doc_id = None
    if create_tvr:
        tvr_res = create_tvr(tv_doc_id, summary_status_override=TV_STATUS_CLOSED)
        if tvr_res.get("status") == "success":
            tvr_doc_id = tvr_res.get("tvr_doc_id")

    # Archive: move the previous set if one exists
    _maybe_archive_previous_set(tv_doc_id)

    group_id = (doc.get("group_id") or "").strip()
    if group_id:
        db.update_group_updated_at(group_id)

    return {
        "status": "success",
        "tv_status": TV_STATUS_CLOSED,
        "tvr_doc_id": tvr_doc_id,
    }
