"""FlowGate — TV/TVR status sets, files and aggregates of the process flow service.

Split out of ``process.py``, which re-exports every name defined here.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
from typing import Any

from flowgate.infra import db
from flowgate.workspace.document.core import header_lint as linter
from flowgate.workspace.document.workflow.process_constants import PREFIX_SUFFIX_MAX
from flowgate.workspace.document.workflow.process_helpers import _safe_filename, _slugify, document_write_ports


# ══════════════════════════════════════════════════════════════════
# TV / TVR service (T044) — implements D008, P001, L001, DB001
# ══════════════════════════════════════════════════════════════════

# L001 §2-1 TV status set
TV_STATUS_OPEN = "Open"
TV_STATUS_RUNNING = "Running"
TV_STATUS_PASS = "Pass"
TV_STATUS_FAIL = "Fail"
TV_STATUS_CLOSED = "Closed"
TV_STATUS_REJECT = "Reject"
TV_STATUS_DISCARDED = "discarded"

_TV_T_ALLOWED_STATUS = {"accepted", "monitoring", "done", "closed"}
_TV_PERMIT_SCENARIO_APPEND = {TV_STATUS_OPEN, TV_STATUS_RUNNING}
_TV_TVR_ELIGIBLE = {TV_STATUS_PASS, TV_STATUS_FAIL, TV_STATUS_CLOSED}
_TVR_APPROVABLE_STATUSES = {"draft", "open"}
_FOLLOWUP_VALUES = {"rerun_t", "tv_fix", "user_edit", "design_reopen"}

_TV_STATUS_TO_DOCUMENTS_STATUS = {
    TV_STATUS_OPEN: "open",
    TV_STATUS_RUNNING: "open",
    TV_STATUS_PASS: "open",
    TV_STATUS_FAIL: "open",
    TV_STATUS_CLOSED: "accepted",
    TV_STATUS_REJECT: "rejected",
    TV_STATUS_DISCARDED: "rejected",
}


def _tv_error(message: str, code: str = "validation", **extra) -> dict:
    payload = {"status": "error", "error": code, "message": message}
    payload.update(extra)
    return payload


def _parse_scenarios_json(raw: str | None) -> tuple[list[str], str | None]:
    """Convert scenarios_json input into a list of scenario titles."""
    raw = (raw or "").strip()
    if not raw:
        return [], None
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as e:
        return [], f"Failed to parse scenarios_json: {e}"
    if not isinstance(parsed, list):
        return [], "scenarios_json must be a list"
    titles: list[str] = []
    for item in parsed:
        if isinstance(item, str):
            title = item.strip()
        elif isinstance(item, dict):
            title = str(item.get("title") or "").strip()
        else:
            return [], "Each scenarios_json item must be a string or a {title:...} object"
        if not title:
            return [], "A scenarios_json item has an empty title"
        titles.append(title)
    return titles, None


def _parse_refs_csv(raw: str | None) -> list[str]:
    if not raw:
        return []
    return [t.strip() for t in raw.split(",") if t.strip()]


def _resolve_tv_clear_impl():
    """Return the clear-execution implementation.

    MVP: because actual test-environment control is manually separated outside
    this layer, the default implementation marks checked items as 'ok'. In test
    environments, you can inject a failure path by setting
    `process_service._clear_impl_override`.

    ``process.py`` re-exports ``_clear_impl_override`` by value, so a value set on
    the ``process`` module lands in that module's own slot. That slot is read
    first; this module's slot is the fallback. ``sys.modules`` is used instead of
    an import so that this module never imports ``process``.
    """
    process_module = sys.modules.get("flowgate.workspace.document.workflow.process")
    override = getattr(process_module, "_clear_impl_override", None)
    if override is not None:
        return override
    return _clear_impl_override


# Test hook: default is None (returns success). When set, use dict[str, str]
# or a callable.
# MEMO_023 Q-10: the server service layer owns clear execution.
_clear_impl_override: Any = None


def _run_clear(scope: dict) -> dict[str, str]:
    """Run clear according to the clear_scope flags and return the per-item results."""
    override = _resolve_tv_clear_impl()
    scopes: list[str] = []
    if scope.get("clear_db"):
        scopes.append("db")
    if scope.get("clear_fs"):
        scopes.append("fs")
    if scope.get("clear_cache"):
        scopes.append("cache")
    if scope.get("clear_logs"):
        scopes.append("logs")

    result: dict[str, str] = {}
    if callable(override):
        return dict(override(scopes))
    if isinstance(override, dict):
        for key in scopes:
            result[key] = str(override.get(key, "ok"))
        return result
    for key in scopes:
        result[key] = "ok"
    return result


def _tv_doc_to_number(tv_doc_id: str) -> int | None:
    return db.get_doc_seq_num(tv_doc_id, "TV")


def _tvr_doc_to_number(tvr_doc_id: str) -> int | None:
    return db.get_doc_seq_num(tvr_doc_id, "TVR")


def _t_doc_to_number(t_doc_id: str) -> int | None:
    return db.get_doc_seq_num(t_doc_id, "T")


def _sanitize_title(title: str) -> str:
    return (title or "").strip()[:linter.TITLE_MAX_LEN]


def _write_test_report_file(doc_id: str, content: str) -> str:
    """Write the TV/TVR document file under 90_test_reports/ and return the filename."""
    os.makedirs(db.TEST_REPORTS_DIR, exist_ok=True)
    slug = _slugify(doc_id)
    filename = f"{doc_id}_{slug}.md" if slug != _slugify("") else f"{doc_id}.md"
    path = os.path.join(db.TEST_REPORTS_DIR, filename)
    with document_write_ports.write_paths([path]), open(path, "w", encoding="utf-8") as f:
        f.write(content)
    return filename


def _read_test_report_file(filename: str) -> str | None:
    if not filename or not _safe_filename(filename):
        return None
    # Normal location
    primary = os.path.join(db.TEST_REPORTS_DIR, filename)
    if os.path.exists(primary):
        with open(primary, "r", encoding="utf-8") as f:
            return f.read()
    archived = os.path.join(db.TEST_REPORTS_ARCHIVE_DIR, filename)
    if os.path.exists(archived):
        with open(archived, "r", encoding="utf-8") as f:
            return f.read()
    return None


def _find_test_report_path(filename: str) -> str | None:
    if not filename or not _safe_filename(filename):
        return None
    for base in (db.TEST_REPORTS_DIR, db.TEST_REPORTS_ARCHIVE_DIR):
        path = os.path.join(base, filename)
        if os.path.exists(path):
            return path
    return None


def _move_test_report_to_archive(filename: str) -> str | None:
    """Move TV/TVR files from 90_test_reports → 98_archive/90_test_reports."""
    if not filename:
        return None
    src = os.path.join(db.TEST_REPORTS_DIR, filename)
    if not os.path.exists(src):
        return None
    os.makedirs(db.TEST_REPORTS_ARCHIVE_DIR, exist_ok=True)
    dst = os.path.join(db.TEST_REPORTS_ARCHIVE_DIR, filename)
    if os.path.exists(dst):
        stem, ext = os.path.splitext(filename)
        for suffix in range(2, PREFIX_SUFFIX_MAX + 2):
            candidate = f"{stem}_{suffix}{ext}"
            cand_path = os.path.join(db.TEST_REPORTS_ARCHIVE_DIR, candidate)
            if not os.path.exists(cand_path):
                dst = cand_path
                break
    document_write_ports.write_gate("paths", [src,dst], lambda: shutil.move(src, dst))
    return os.path.abspath(dst)


def _build_tv_file_content(
    *, doc_id: str, group_id: str, project: str, module: str,
    target_id: str, title: str, tv_type: str, pass_criteria: str,
    worker_tier: str | None, previous_tv: str | None, refs: list[str],
    clear_db: bool, clear_fs: bool, clear_cache: bool, clear_logs: bool,
    scenarios: list[str],
) -> str:
    lines = [
        "---",
        f"group_id: {group_id}",
        "type: TV",
        f"doc_id: {doc_id}",
        f"project: {project}",
        f"module: {module}",
        f"title: {title}",
        f"target_id: {target_id}",
        f"tv_type: {tv_type}",
        f"pass_criteria: {pass_criteria}",
        f"reviewer: PM",
    ]
    if worker_tier:
        lines.append(f"worker_tier: {worker_tier}")
    if previous_tv:
        lines.append(f"previous_tv: {previous_tv}")
    if refs:
        lines.append("refs:")
        for ref in refs:
            lines.append(f"  - {ref}")
    lines.append("clear_scope:")
    lines.append(f"  db: {'true' if clear_db else 'false'}")
    lines.append(f"  filesystem: {'true' if clear_fs else 'false'}")
    lines.append(f"  cache: {'true' if clear_cache else 'false'}")
    lines.append(f"  logs: {'true' if clear_logs else 'false'}")
    lines.append("---")
    lines.append("")
    lines.append("## Scenarios")
    lines.append("")
    if scenarios:
        for i, title in enumerate(scenarios, 1):
            lines.append(f"- [ ] S{i}. {title}")
            lines.append("  - Preconditions:")
            lines.append("  - Input:")
            lines.append("  - Expected Result:")
            lines.append("  - Expected Result (Error Cases):")
    else:
        lines.append("- [ ] (No scenarios provided)")
    lines.append("")
    return "\n".join(lines)


def _build_tvr_file_content(
    *, doc_id: str, group_id: str, project: str, module: str,
    target_id: str, title: str, summary_status: str,
    scenarios: list[dict],
    rejection_reason: str | None = None,
    rerun_t: str | None = None, previous_tvr: str | None = None,
    design_reopen_ds: str | None = None,
) -> str:
    lines = [
        "---",
        f"group_id: {group_id}",
        "type: TVR",
        f"doc_id: {doc_id}",
        f"project: {project}",
        f"module: {module}",
        f"title: {title}",
        f"target_id: {target_id}",
        f"summary_status: {summary_status}",
        f"approver: PM",
    ]
    if rejection_reason:
        lines.append(f"rejection_reason: {rejection_reason}")
    if rerun_t:
        lines.append(f"rerun_t: {rerun_t}")
    if previous_tvr:
        lines.append(f"previous_tvr: {previous_tvr}")
    if design_reopen_ds:
        lines.append(f"design_reopen_ds: {design_reopen_ds}")
    lines.append("---")
    lines.append("")
    lines.append("## Scenario Results")
    lines.append("")
    lines.append("| # | Scenario | Result | Notes |")
    lines.append("|---|---|---|---|")
    for s in scenarios:
        idx = s.get("scenario_idx")
        title = s.get("title", "")
        result = (s.get("result") or "-") or "-"
        note = (s.get("note") or "").replace("|", "\\|")
        if s.get("disabled"):
            result = "disabled"
            note = s.get("disabled_reason") or note
        lines.append(f"| S{idx} | {title} | {result} | {note} |")
    lines.append("")
    lines.append("## Overall Verdict")
    lines.append("")
    lines.append(f"- Status: {summary_status}")
    if rejection_reason:
        lines.append(f"- Reason for Rejection: {rejection_reason}")
    lines.append("")
    return "\n".join(lines)


def _compute_tv_aggregate(tv_doc_id: str) -> tuple[str, int, int]:
    """Aggregate scenarios → (tv_status, progress_done, progress_total).

    Apply the L001 §3 / §4-1 / MEMO_023 Q-08 rules together.
    """
    scenarios = [s for s in db.get_tv_scenarios(tv_doc_id) if not s.get("disabled")]
    total = len(scenarios)
    counts = {"pass": 0, "fail": 0, "skip": 0, "hold": 0, "none": 0}
    for s in scenarios:
        r = (s.get("result") or "").strip().lower()
        if r in counts:
            counts[r] += 1
        else:
            counts["none"] += 1
    done = counts["pass"] + counts["fail"] + counts["skip"] + counts["hold"]

    if counts["fail"] >= 1:
        return TV_STATUS_FAIL, done, total
    if counts["hold"] >= 1:
        return TV_STATUS_RUNNING, done, total
    if counts["none"] >= 1:
        return TV_STATUS_RUNNING, done, total
    if total >= 1 and counts["pass"] >= 1 and counts["fail"] == 0 and counts["hold"] == 0 and counts["none"] == 0:
        return TV_STATUS_PASS, done, total
    return TV_STATUS_RUNNING, done, total


def _sync_documents_status_from_tv(tv_doc_id: str, tv_status: str) -> None:
    """Map documents.status according to the tv_status value (DB001 §2-5)."""
    mapped = _TV_STATUS_TO_DOCUMENTS_STATUS.get(tv_status, "open")
    db.update_document_fields(tv_doc_id, status=mapped)


def _transition_tv_status(tv_doc_id: str, new_status: str,
                          done: int | None = None, total: int | None = None) -> None:
    db.update_tv_status(tv_doc_id, new_status, progress_done=done, progress_total=total)
    _sync_documents_status_from_tv(tv_doc_id, new_status)


def _apply_aggregate(tv_doc_id: str) -> tuple[str, int, int]:
    """After aggregation, apply state transitions only within the Running/Pass/Fail range."""
    tv_status_row = db.get_tv_status(tv_doc_id)
    current = (tv_status_row or {}).get("tv_status") or TV_STATUS_RUNNING
    new_status, done, total = _compute_tv_aggregate(tv_doc_id)

    # Allow automatic aggregation only in the Running stage.
    # Moves among Running/Pass/Fail are allowed.
    if current in {TV_STATUS_RUNNING, TV_STATUS_PASS, TV_STATUS_FAIL}:
        if current != new_status or (tv_status_row or {}).get("progress_done") != done \
           or (tv_status_row or {}).get("progress_total") != total:
            _transition_tv_status(tv_doc_id, new_status, done, total)
            if new_status in {TV_STATUS_PASS, TV_STATUS_FAIL}:
                db.insert_event(
                    tv_doc_id, "tv_aggregated",
                    note=f"done={done}/total={total} status={new_status}",
                )
    return new_status, done, total
