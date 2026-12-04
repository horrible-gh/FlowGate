"""Remote TS test execution service."""
from __future__ import annotations
from flowgate.ai.prompt import terminal_prompt
from flowgate.flow.graph.ports import card_document_ports as document_write_ports

import contextlib
import json
import logging
import os
import re
import socket
import subprocess
import threading
import time
import uuid
from pathlib import Path
from typing import Optional

from fastapi import HTTPException

from flowgate.workspace.document.workflow import process as process_service
from flowgate.workspace.document.repository import documents as db_docs
from flowgate.workspace.project.repository import groups as db_groups
from flowgate.delivery.verify.repository import ts_runs as db_test_runs
from flowgate.infra.db.connection import now_iso
from flowgate.workspace.project.numbering import id_formatter
from flowgate.workspace.project.numbering import service as numbering_service
from flowgate.account.identity.rbac.permission import has_permission
from flowgate.account.identity.tokens import service as token_service
from flowgate.delivery.verify.runs import command as test_command_service, spec as test_spec_service
from flowgate.ai.providers import engine_recipe as engine_recipe_service
from flowgate.infra.process import process_runner
from flowgate.infra.storage import filesystem as storage_fs
from flowgate.infra.storage import paths as storage_paths
from flowgate.workspace.project.settings.command_template import (
    UnresolvedVariableError,
    no_mask,
    output_mask,
    resolve_for_run,
)

logger = logging.getLogger(__name__)


CASE_TIMEOUT_SEC = 600
RUN_TIMEOUT_SEC = 3600
OUTPUT_TAIL_CHARS = 4000
MAX_CASES_PER_TS = 50
RUNNER_POLL_SEC = 5
CASE_EXIT_PASS = 0
SETUP_STEP_TIMEOUT_SEC = 600
TEARDOWN_STEP_TIMEOUT_SEC = 600
# once a cancel is accepted, teardown still runs
# best-effort (it may undo setup side effects) but must not hold the run in
# 'cancelling' for the full normal budget — that would defeat the "cancel immediately" promise.
CANCEL_TEARDOWN_STEP_TIMEOUT_SEC = 30
CANCEL_TEARDOWN_BUDGET_SEC = 60
WAIT_TIMEOUT_SEC = 60
WAIT_POLL_SEC = 0.5
MAX_SETUP_STEPS = 20
MAX_TEARDOWN_STEPS = 20
MAX_SERVICES = 5
TSR_CASE_EXCERPT_CHARS = 1000
MAX_CODE_REWORK_CYCLES = 3

_admission_lock = threading.RLock()


class _ActiveRun:
    """In-memory handle for a run currently executing (flowgate.default.0358 T0004).

    Nothing outside this module reaches into these fields directly; process_runner's
    kill_process_tree is always called through the module helpers below so cancel and
    the executing worker never race on ``proc``/``service_procs`` without the per-entry
    lock held.
    """

    __slots__ = ("run_id", "cancel_event", "lock", "proc", "service_procs", "control")

    def __init__(self, run_id: str) -> None:
        self.run_id = run_id
        self.cancel_event = threading.Event()
        self.lock = threading.Lock()
        self.proc: Optional[subprocess.Popen] = None
        self.service_procs: set = set()
        # a spec run's Case process, owned by the shared execution layer
        # (tr_self_check_executor.ProcessControl: Job Object / supervised group).
        self.control = None


_active_runs: dict[str, _ActiveRun] = {}
_active_runs_meta_lock = threading.Lock()

# Per-run_id lock serializing "decide the terminal status, then write it" between a
# cancel request and the worker's own natural-completion commit (risk 2).
# FlowGateStore._execute reports no affected-row count, so a bare
# UPDATE ... WHERE status=? cannot tell a CAS winner from a loser on its own — this
# lock is what makes the DB CAS calls in this module actually exclusive, the same
# idiom numbering_service._get_lock uses for document numbering.
_run_locks: dict[str, threading.Lock] = {}
_run_locks_meta_lock = threading.Lock()


def _get_run_lock(run_id: str) -> threading.Lock:
    with _run_locks_meta_lock:
        lock = _run_locks.get(run_id)
        if lock is None:
            lock = threading.Lock()
            _run_locks[run_id] = lock
        return lock


def _register_active_run(run_id: str) -> _ActiveRun:
    """Get-or-create so a cancel arriving before the worker registers (and vice
    versa) both land on the same entry instead of one clobbering the other."""
    with _active_runs_meta_lock:
        entry = _active_runs.get(run_id)
        if entry is None:
            entry = _ActiveRun(run_id)
            _active_runs[run_id] = entry
        return entry


def _unregister_active_run(run_id: str) -> None:
    with _active_runs_meta_lock:
        _active_runs.pop(run_id, None)


def _get_active_run(run_id: str) -> Optional[_ActiveRun]:
    with _active_runs_meta_lock:
        return _active_runs.get(run_id)


def _set_current_proc(active: _ActiveRun, proc: subprocess.Popen) -> None:
    """Attach the just-spawned proc as the one a cancel should kill.

    If cancel already fired before this call (registration-vs-cancel race, T item 1),
    kill the proc we just created immediately instead of leaving it live and untracked.
    """
    with active.lock:
        if active.cancel_event.is_set():
            should_kill = True
        else:
            active.proc = proc
            should_kill = False
    if should_kill:
        _kill_process_tree(proc)


def _clear_current_proc(active: _ActiveRun, proc: subprocess.Popen) -> None:
    with active.lock:
        if active.proc is proc:
            active.proc = None


def _set_current_control(active: _ActiveRun, control) -> None:
    """``_set_current_proc`` for a process the shared execution layer owns."""
    with active.lock:
        if active.cancel_event.is_set():
            should_cancel = True
        else:
            active.control = control
            should_cancel = False
    if should_cancel:
        control.cancel()


def _clear_current_control(active: _ActiveRun, control) -> None:
    with active.lock:
        if active.control is control:
            active.control = None


def _add_service_proc(active: _ActiveRun, proc: subprocess.Popen) -> None:
    with active.lock:
        if active.cancel_event.is_set():
            should_kill = True
        else:
            active.service_procs.add(proc)
            should_kill = False
    if should_kill:
        _kill_process_tree(proc)


def _remove_service_proc(active: _ActiveRun, proc: subprocess.Popen) -> None:
    with active.lock:
        active.service_procs.discard(proc)


def is_cancel_requested(run_id: str) -> bool:
    entry = _get_active_run(run_id)
    return bool(entry and entry.cancel_event.is_set())


class TestCaseParseError(ValueError):
    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail


# English aliases for the TS grammar. The parser accepts both names below and
# normalises field names through the aliases, so downstream logic keeps using the Korean canonical keys.
TEST_CASES_SECTION_NAMES = ("테스트 케이스", "Test Cases")
SETUP_SECTION_NAMES = ("테스트 준비", "Setup")
TEARDOWN_SECTION_NAMES = ("테스트 정리", "Teardown")

_FIELD_ALIASES = {
    "expect": "기대",
    "expected": "기대",
    "start": "기동",
    "wait": "대기",
}
_DISPLAY_FIELD = {"기대": "expect", "기동": "start", "대기": "wait"}

# the `assert` field key is never translated (like `cmd`),
# so it is not part of _FIELD_ALIASES/_DISPLAY_FIELD above.
_ASSERT_MODES = (
    "exit_code",
    "stdout_equals",
    "stdout_contains",
    "stdout_not_contains",
    "json_equals",
    "json_subset",
)


def _validate_assert_field(case_no: str, raw: str) -> None:
    """Validate an `assert: <mode>:<spec>` field at parse time (§1).

    Mode-name validity, the exit_code `:<N>` grammar, and JSON-literal syntax are
    checked here — dotted-path resolution and JSON stdout parsing depend on the
    command's actual output, so those stay a grading-time mismatch (§2's
    _evaluate_case_assertion), not a 422.
    """
    mode, sep, spec = raw.partition(":")
    mode = mode.strip()
    if mode not in _ASSERT_MODES:
        raise TestCaseParseError(
            "invalid_case_block", f"{case_no}: unknown assert mode '{mode}'"
        )
    if mode == "exit_code":
        if not sep:
            raise TestCaseParseError(
                "invalid_case_block",
                f"{case_no}: assert exit_code requires <mode>:<N>",
            )
        try:
            int(spec.strip())
        except ValueError as exc:
            raise TestCaseParseError(
                "invalid_case_block",
                f"{case_no}: assert exit_code value is not an integer: {spec.strip()!r}",
            ) from exc
    if mode == "json_equals":
        if "=" not in spec:
            raise TestCaseParseError(
                "invalid_case_block",
                f"{case_no}: assert json_equals requires <path>=<value>",
            )
        _, _, value_part = spec.partition("=")
        try:
            json.loads(value_part)
        except ValueError as exc:
            raise TestCaseParseError(
                "invalid_case_block",
                f"{case_no}: assert json_equals value is not valid JSON: {exc}",
            ) from exc
    elif mode == "json_subset":
        try:
            parsed = json.loads(spec)
        except ValueError as exc:
            raise TestCaseParseError(
                "invalid_case_block",
                f"{case_no}: assert json_subset value is not valid JSON: {exc}",
            ) from exc
        if not isinstance(parsed, dict):
            raise TestCaseParseError(
                "invalid_case_block",
                f"{case_no}: assert json_subset value must be a JSON object",
            )


def _normalize_field(field: str) -> str:
    return _FIELD_ALIASES.get(field.strip().lower(), field.strip())


def parse_test_cases(content: str) -> list[dict]:
    lines = (content or "").splitlines()
    headings = {f"## {name}" for name in TEST_CASES_SECTION_NAMES}
    section_start: Optional[int] = None
    for idx, line in enumerate(lines):
        if line.strip() in headings:
            section_start = idx + 1
            break
    if section_start is None:
        raise TestCaseParseError(
            "no_test_cases",
            "No '## Test Cases' section or zero valid case blocks.",
        )

    section: list[str] = []
    for line in lines[section_start:]:
        if line.startswith("## ") and not line.startswith("### "):
            break
        section.append(line)

    blocks: list[tuple[str, list[str]]] = []
    title: Optional[str] = None
    body: list[str] = []
    for line in section:
        if line.startswith("### "):
            if title is not None:
                blocks.append((title, body))
            title = line[4:].strip()
            body = []
        elif title is not None:
            body.append(line)
    if title is not None:
        blocks.append((title, body))

    if not blocks:
        raise TestCaseParseError(
            "no_test_cases",
            "No '## Test Cases' section or zero valid case blocks.",
        )
    if len(blocks) > MAX_CASES_PER_TS:
        raise TestCaseParseError(
            "invalid_case_block", f"case count exceeds {MAX_CASES_PER_TS}"
        )

    cases: list[dict] = []
    seen: set[str] = set()
    heading_re = re.compile(r"^(TC-\d+):\s*(.+)$")
    field_re = re.compile(r"^-\s*([^:]+):\s*(.*)$")
    for heading, block_lines in blocks:
        match = heading_re.match(heading)
        if match is None:
            raise TestCaseParseError(
                "invalid_case_block",
                f"{heading}: heading must be '### TC-{{n}}: {{title}}'",
            )
        case_no, case_title = match.group(1), match.group(2).strip()
        if case_no in seen:
            raise TestCaseParseError(
                "invalid_case_block", f"{case_no}: duplicate case number"
            )
        seen.add(case_no)

        fields: dict[str, str] = {}
        for line in block_lines:
            m = field_re.match(line.strip())
            if m:
                fields[_normalize_field(m.group(1))] = m.group(2).strip()
        cmd = _strip_wrapping_backticks(fields.get("cmd", "")).strip()
        expect = fields.get("기대", "").strip()
        if not cmd:
            raise TestCaseParseError(
                "invalid_case_block", f"{case_no}: required field 'cmd' missing"
            )
        if "\n" in cmd or "\r" in cmd:
            raise TestCaseParseError(
                "invalid_case_block", f"{case_no}: cmd must be a single line"
            )
        if not expect:
            raise TestCaseParseError(
                "invalid_case_block", f"{case_no}: required field 'expect' missing"
            )
        assert_raw = fields.get("assert", "").strip()
        if assert_raw:
            _validate_assert_field(case_no, assert_raw)
        cases.append(
            {
                "kind": "case",
                "case_no": case_no,
                "title": case_title,
                "cmd": cmd,
                "expect": expect,
                "assert_mode": assert_raw or None,
            }
        )
    return cases


def parse_test_plan(content: str) -> dict:
    return {
        "setup": _parse_step_section(
            content,
            SETUP_SECTION_NAMES,
            allowed={"cmd": "setup", "기동": "service", "대기": "wait"},
            prefix="SETUP",
            max_steps=MAX_SETUP_STEPS,
        ),
        "cases": parse_test_cases(content),
        "teardown": _parse_step_section(
            content,
            TEARDOWN_SECTION_NAMES,
            allowed={"cmd": "teardown"},
            prefix="CLEAN",
            max_steps=MAX_TEARDOWN_STEPS,
        ),
    }


def _parse_step_section(
    content: str,
    section_names: tuple[str, ...],
    *,
    allowed: dict[str, str],
    prefix: str,
    max_steps: int,
) -> list[dict]:
    section = _extract_h2_section(content, section_names)
    if section is None:
        return []

    # Error output is locale-neutral English. Parser aliases may remain Korean
    # internally, but must never leak into an en/ja API response.
    section_name = section_names[-1]
    allowed_display = "/".join(_DISPLAY_FIELD.get(k, k) for k in allowed)
    field_re = re.compile(r"^-\s*([^:]+):\s*(.*)$")
    steps: list[dict] = []
    service_count = 0
    for idx, raw in enumerate(section, start=1):
        line = raw.strip()
        if not line:
            continue
        if not line.startswith("-"):
            continue
        m = field_re.match(line)
        if m is None:
            raise TestCaseParseError(
                "invalid_case_block",
                f"{section_name}: step {len(steps) + 1} has no recognized field "
                f"(allowed: {allowed_display})",
            )
        field = _normalize_field(m.group(1))
        if field not in allowed:
            if section_name == "Teardown":
                detail = "Teardown: only 'cmd' is allowed"
            else:
                detail = (
                    f"{section_name}: step {len(steps) + 1} has no recognized field "
                    f"(allowed: {allowed_display})"
                )
            raise TestCaseParseError("invalid_case_block", detail)
        value = _strip_wrapping_backticks(m.group(2).strip()).strip()
        if not value:
            display_field = _DISPLAY_FIELD.get(field, field)
            raise TestCaseParseError(
                "invalid_case_block",
                f"{section_name}: step {len(steps) + 1} has empty '{display_field}'",
            )
        if "\n" in value or "\r" in value:
            raise TestCaseParseError(
                "invalid_case_block",
                f"{section_name}: step {len(steps) + 1} must be a single line",
            )
        kind = allowed[field]
        if kind == "service":
            service_count += 1
            if service_count > MAX_SERVICES:
                raise TestCaseParseError(
                    "invalid_case_block", f"{section_name}: service count exceeds {MAX_SERVICES}"
                )
        steps.append(
            {
                "kind": kind,
                "case_no": f"{prefix}-{len(steps) + 1}",
                "title": "",
                "cmd": value,
                "expect": "",
            }
        )
        if len(steps) > max_steps:
            raise TestCaseParseError(
                "invalid_case_block", f"{section_name}: step count exceeds {max_steps}"
            )
    return steps


def _extract_h2_section(content: str, section_names: tuple[str, ...]) -> Optional[list[str]]:
    lines = (content or "").splitlines()
    start: Optional[int] = None
    headers = {f"## {name}" for name in section_names}
    for idx, line in enumerate(lines):
        if line.strip() in headers:
            start = idx + 1
            break
    if start is None:
        return None
    section: list[str] = []
    for line in lines[start:]:
        if line.startswith("## ") and not line.startswith("### "):
            break
        section.append(line)
    return section


def _strip_wrapping_backticks(value: str) -> str:
    if len(value) >= 2 and value[0] == "`" and value[-1] == "`":
        return value[1:-1]
    return value


def _read_doc_content(doc: dict) -> str:
    path = storage_paths.resolve_storage_path(
        doc.get("file_path") or "",
        doc.get("project_id"),
        branch=(doc.get("branch") or "main"),
    )
    if path is None:
        return ""
    return path.read_text(encoding="utf-8")


def _read_doc_content_or_empty(doc: dict) -> str:
    """Contract probe read: an unreadable body is "no marker" (legacy), so every legacy
    admission error keeps surfacing from exactly the step that reported it before."""
    try:
        return _read_doc_content(doc)
    except Exception:  # noqa: BLE001 — a probe; the legacy path re-reads and reports
        return ""


def ts_contract_version(doc: dict) -> Optional[int]:
    """The explicit contract a TS document declares (1 = legacy executable, 2 = spec)."""
    return test_spec_service.detect_contract_version(_read_doc_content_or_empty(doc))


def _http_error(status_code: int, code: str, **payload) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"error": code, **payload})


# The modes whose results are entered rather than produced by a server run: an AI worker's
# check (ai), a person's (manual) and an outside record (external).
RESULT_ENTRY_MODES = frozenset({"ai", "manual", "external"})


def _automated_case_keys(cases: list[dict]) -> set[str]:
    return {test_spec_service.case_id_key(case["case_id"]) for case in cases
            if case.get("execution_mode") not in RESULT_ENTRY_MODES}


def result_entry_case_ids(cases: list[dict]) -> list[str]:
    """All cases accept result entry; PASS is checked against server evidence."""
    return [case["case_id"] for case in cases]


def refuse_server_run_results(cases: list[dict], normalized: list[dict]) -> tuple[list[dict], list[dict]]:
    """Keep entries for evidence validation before persistence."""
    return normalized, []


def validate_and_create_run(
    *,
    doc_id: str,
    runner_id: str,
    triggered_via: str,
    locale: str = "ko",
) -> dict:
    doc = db_docs.get_by_id(doc_id)
    if doc is None:
        raise _http_error(404, "doc_not_found", doc_id=doc_id)
    if process_service.is_group_disposed(doc.get("group_id")):
        raise _http_error(409, "group_disposed", doc_id=doc_id)
    if (doc.get("type_code") or "").upper() != "TS":
        raise _http_error(
            422,
            "no_test_cases",
            doc_id=doc_id,
            detail="document type is not TS",
        )
    # the executable runner only ever sees a legacy TS. The contract
    # marker is read BEFORE the legacy parser, so a specification TS can never be half-parsed
    # as an executable one — it is refused here with the route that does accept it.
    _reject_non_legacy_contract(doc_id, _read_doc_content_or_empty(doc))
    _require_ts_admissible(doc, doc_id)
    return _admit_legacy_run(doc, doc_id, runner_id=runner_id, triggered_via=triggered_via,
                             locale=locale)


def _reject_non_legacy_contract(doc_id: str, content: str) -> None:
    contract = test_spec_service.detect_contract_version(content)
    if contract == test_spec_service.CONTRACT_LEGACY:
        return
    if contract == test_spec_service.CONTRACT_SPEC:
        raise _http_error(
            422,
            "spec_ts_not_executable",
            doc_id=doc_id,
            contract_version=contract,
            detail=(
                "This TS is a test specification (test_contract_version: 2). Use the "
                "test-spec Case/full execution endpoints, or submit ai/manual/external results "
                "through POST /documents/test-results. The legacy executable endpoint "
                "accepts contract 1 only."
            ),
        )
    raise _http_error(
        422,
        "unsupported_contract",
        doc_id=doc_id,
        contract_version=contract,
        detail=f"test_contract_version={contract!r} is not supported by this server.",
    )


def _require_ts_admissible(doc: dict, doc_id: str) -> None:
    """Approval gate for legacy executable TS documents only."""
    review_status = doc.get("doc_review_status")
    if review_status != "approved":
        # Re-run affordance: an approved TS that has
        # actually run moves to doc_review_status="pending_review" while its result awaits
        # review. If that result is rejected and the author revises the TS, the status becomes
        # "revised" and must remain re-runnable so the fixed command can produce fresh results.
        # A prior run bound to this doc proves approval was already cleared once when the first
        # run was admitted. Every other non-approved state (draft/rejected/…) still 409s. The
        # group_disposed (above) and run_in_progress (below) guards are unaffected.
        rerun_ok = review_status in {"pending_review", "revised"} and bool(
            db_test_runs.list_by_doc(doc_id)
        )
        if not rerun_ok:
            raise _http_error(
                409,
                "doc_not_approved",
                doc_id=doc_id,
                doc_review_status=review_status,
            )


def _admit_legacy_run(
    doc: dict, doc_id: str, *, runner_id: str, triggered_via: str, locale: str
) -> dict:
    # Fail fast at admission: without a source mirror the async worker can only
    # die with src_root_missing, which surfaces late and pathless (0152 outage).
    # : pass group_id so a git-integrated group resolves to its own
    # worktree (the work branch), not base(main). Must match _execute_run_inner's
    # resolution below — if the guard and the worker disagree on the folder, the
    # admission check passes against one tree while tests run in another.
    src_root_path = storage_paths.resolve_project_src_root(
        doc.get("project_id"),
        doc.get("branch") or "main",
        group_id=doc.get("group_id"),
    )
    if src_root_path is None or not src_root_path.is_dir():
        raise _http_error(
            422,
            "src_root_missing",
            doc_id=doc_id,
            detail=(
                f"project source mirror not found at {src_root_path}"
                if src_root_path is not None
                else "project row or project_name missing for src_root resolution"
            ),
        )

    content = _read_doc_content(doc)
    try:
        plan = parse_test_plan(content)
    except TestCaseParseError as exc:
        raise _http_error(422, exc.code, doc_id=doc_id, detail=exc.detail) from exc

    with _admission_lock:
        pending = db_test_runs.get_pending_failure_origin(doc_id)
        if pending is not None:
            raise _http_error(
                409, "failure_origin_pending", doc_id=doc_id, run_id=pending["run_id"]
            )
        running = db_test_runs.get_running_by_doc(doc_id)
        if running is not None:
            raise _http_error(
                409, "run_in_progress", doc_id=doc_id, run_id=running["run_id"]
            )
        run = db_test_runs.insert_run(
            doc_id=doc_id,
            revision_no=doc.get("revision_no") or 0,
            triggered_via=triggered_via,
            runner_id=runner_id,
            setup=plan["setup"],
            cases=plan["cases"],
            teardown=plan["teardown"],
            locale=locale,
        )

    _emit_started(doc, run)
    return _run_response(run)


def _run_response(run: dict) -> dict:
    return {
        "ok": True,
        "run_id": run["run_id"],
        "doc_id": run["doc_id"],
        "revision_no": run.get("revision_no"),
        "status": run.get("status"),
        "case_total": run.get("case_total"),
        "setup_total": run.get("setup_total") or 0,
        "teardown_total": run.get("teardown_total") or 0,
        "started_at": run.get("started_at"),
        "message": f"Test run {run['run_id']} started ({run.get('case_total', 0)} cases).",
    }


def request_cancel(run_id: str) -> dict:
    """Accept a user cancel for run_id.

    Returns {"run_id", "status"} where status is one of:
      - 'cancelled'  — either a not-yet-picked-up run terminated immediately, or the
        run had already reached a terminal state (idempotent replay).
      - 'cancelling' — a worker-owned run's kill was dispatched; final DB row lands
        once the executing worker reaches its own cancellation checkpoint.

    Never raises for an already-finished run (idempotent, matches the AI-invoke
    cancel_run contract at ai_invoke_service.py:2045). Raises 404 only when the
    run_id itself is unknown.
    """
    run = db_test_runs.get_run(run_id)
    if run is None:
        raise _http_error(404, "run_not_found", run_id=run_id)

    lock = _get_run_lock(run_id)
    with lock:
        run = db_test_runs.get_run(run_id) or run
        status = run.get("status")
        if status in {"passed", "failed", "cancelled"}:
            return {"run_id": run_id, "status": status}
        if status == "cancelling":
            return {"run_id": run_id, "status": "cancelling"}

        # status == "running": accept the cancel. CAS first so a racing worker that
        # is mid-pickup sees the row leave 'running' before it can act on it.
        db_test_runs.cas_running_to_cancelling(run_id)
        entry = _register_active_run(run_id)
        entry.cancel_event.set()
        with entry.lock:
            proc = entry.proc
            service_procs = list(entry.service_procs)
            control = entry.control
        for target in [proc, *service_procs]:
            if target is not None:
                _kill_process_tree(target)
        if control is not None:
            control.cancel()

        if run.get("picked_at") is None:
            # No worker owns this row — there is no process to wait on, so finalize
            # now instead of leaving it in 'cancelling' for a pickup that, since the
            # worker's SELECT only matches status='running', will never come.
            db_test_runs.cas_cancelling_to_cancelled(run_id, error="cancelled_by_user")
            finished = db_test_runs.get_run(run_id) or run
            doc = db_docs.get_by_id(finished.get("doc_id"))
            if doc is not None:
                _emit_finished(doc, finished, None)
            _unregister_active_run(run_id)
            return {"run_id": run_id, "status": "cancelled"}

        return {"run_id": run_id, "status": "cancelling"}


def execution_time_settings(doc: dict, cases: Optional[list] = None) -> dict:
    """TS execution budget only; never used while writing a scenario.

    One worker handles all cases. Its budget is seconds per judgement multiplied
    by the fixed count or by the current non-automatic case count (minimum one).
    Review and restart counts remain independent.

    ``auto_case_timeout_sec`` is no longer a card setting: a code case carries its own
    ``timeout_sec``. The value a card stored before is still read here, only for a case
    saved without its own limit.
    """
    from flowgate.flow.card.documents import repository as documents
    from flowgate.flow.card.settings import fields, repository as settings, run_defaults
    stored = {}
    if doc.get("group_id"):
        keys = {row["node_key"] for row in documents.rows(doc["group_id"])
                if row.get("doc_id") == doc.get("doc_id") and row.get("slot") == "scenario"}
        if len(keys) > 1:
            raise RuntimeError("test_card_settings_ambiguous")
        if keys:
            stored = settings.values(doc["group_id"], next(iter(keys)))
    mode = stored.get("ai_judge_mode", "case_count")
    fixed = stored.get("ai_judge_runs", 5)
    fixed = fixed if type(fixed) is int and fixed >= 1 else 5
    if cases is None:
        if ts_contract_version(doc) == test_spec_service.CONTRACT_SPEC:
            _, parsed = load_spec_ts(doc["doc_id"])
            cases = parsed["cases"]
        else:
            cases = []
    runs = fixed if mode == "fixed" else max(1, sum(c.get("execution_mode") != "automated" for c in cases))
    # The card's value, else the runner's own default, else the system's.
    default = run_defaults.for_flow(doc.get("group_id"))["ai_judge_run_sec"]
    seconds = fields.seconds_value(stored, "ai_judge_run_sec", default)
    return {"auto_case_timeout_sec": fields.seconds_value(stored, "auto_case_timeout_sec",
                                                          test_spec_service.CASE_TIMEOUT_DEFAULT),
            "ai_judge_mode": mode, "ai_judge_run_sec": seconds, "ai_judge_runs": runs,
            "ai_judge_timeout_sec": seconds * runs}


def automatic_case_timeout(doc: dict) -> int:
    """The limit of a case without its own ``timeout_sec``: its card's earlier value, else the default."""
    return execution_time_settings(doc, cases=[])["auto_case_timeout_sec"]


def issue_test_run_request(
    *,
    doc_id: str,
    issued_to: str,
    api_base_url: str,
    continuation_target_seq: Optional[int] = None,
    continuation_review_mode: bool = False,
    continuation_instruction_mode: Optional[str] = None,
    locale: Optional[str] = None,
    continuous: bool = False,
    # the AI run this token belongs to, so the group lease that run holds
    # recognises the worker as its own owner.
    ai_run_id: Optional[str] = None,
    # TS is never a member of the auto-approve item_seq set (it is excluded
    # from INSTRUCTION_AUTO_TYPES entirely), so this has no bearing on THIS TSR hand-off's own
    # behavior — it is threaded through purely so the chain's selection keeps riding every
    # continuation token, including this one, without a silent drop at the TSR hop.
    continuation_auto_approve_item_seqs: Optional[list] = None,
) -> dict:
    """Issue a test_run-scoped token + execution mention for an approved TS.

    Two callers ('s two entrances): the manned delegation route
    (POST /documents/test-run-request — ordinary token, continuation fields NULL) and
    the unmanned chain (advance_workflow's TSR-head wiring, the earlier change — the token
    inherits the chain's continuation fields, and those persisted fields are how
    _maybe_chain_auto_approve_tsr later recognizes a chain run).
    """
    doc = db_docs.get_by_id(doc_id)
    if doc is None:
        raise LookupError(f"doc_not_found:{doc_id}")
    group_id = doc.get("group_id")
    if not group_id:
        raise ValueError(f"group_not_found:{doc_id}")
    issue = token_service.issue(
        project=doc.get("project_id") or "",
        group_id=group_id,
        action_scope="test_run",
        doc_ref=doc_id,
        issued_to=issued_to,
        continuation_target_seq=continuation_target_seq if continuous else None,
        continuation_review_mode=bool(continuous and continuation_review_mode),
        continuation_instruction_mode=continuation_instruction_mode if continuous else None,
        continuation_locale=locale if continuous else None,
        ai_run_id=ai_run_id,
        continuation_auto_approve_item_seqs=(
            continuation_auto_approve_item_seqs if continuous else None
        ),
    )
    mention = _build_test_run_mention(
        doc=doc,
        api_base_url=api_base_url,
        raw_token=issue["raw_token"],
        continuous=continuous,
        locale=locale,
        specification=ts_contract_version(doc) == test_spec_service.CONTRACT_SPEC,
    )
    return {
        "doc_ref": doc_id,
        "action_scope": "test_run",
        "group_id": group_id,
        "token": issue["raw_token"],
        "token_id": issue["token_id"],
        "expires_at": issue["expires_at"],
        "scratch_dir": issue["scratch_dir"],
        "mention": terminal_prompt.finalize(mention),
    }


def _build_test_run_mention(
    *,
    doc: dict,
    api_base_url: str,
    raw_token: str,
    continuous: bool = False,
    locale: Optional[str] = None,
    specification: bool = False,
    ref_doc_ids: Optional[list] = None,
) -> str:
    """F116-4: ``ref_doc_ids`` (a Graph card right after a join card: the result documents of the lines it joined) are
    listed after the TS in the reference section; none keeps the mention byte for byte."""
    if specification:
        return _build_spec_result_mention(
            doc=doc, api_base_url=api_base_url, raw_token=raw_token,
            continuous=continuous, locale=locale, ref_doc_ids=ref_doc_ids,
        )
    continuous_block = ""
    hand_off_note = ""
    if continuous:
        # Reuse the exact unmanned-chain directive every other chain mention carries so
        # the worker reads an identical framing on the test-run hop (the earlier change).
        from flowgate.ai.prompt.mention.service import _CONTINUOUS_TEXT

        chain_text = _CONTINUOUS_TEXT.get(locale or "ko", _CONTINUOUS_TEXT["ko"])
        continuous_block = f"## Continuous work\n---\n{chain_text}\n\n"
        hand_off_note = (
            "\nThis POST is your LAST step on this chain: FlowGate executes the TS "
            "server-side, and on all-green it auto-assembles AND auto-approves the TSR. "
            "Do NOT write the TSR yourself. If the run fails, a human resumes the chain.\n"
        )
    return (
        terminal_prompt.prepare("## Document information\n"
        "---\n"
        f"project: {doc.get('project_id')}\n"
        f"module: {doc.get('module') or 'none'}\n"
        f"group: {doc.get('group_id')}\n"
        "type: TS\n"
        f"title: {doc.get('title') or ''}\n\n"
        f"{continuous_block}"
        "## Test execution request\n"
        "---\n"
        "Run the approved TS document through FlowGate. Do not edit the document in this step.\n"
        f"{hand_off_note}\n"
        f"{_reference_section(api_base_url, doc['doc_id'], ref_doc_ids)}"
        "## Artifact registration\n"
        "---\n"
        f"POST {api_base_url}/inbox\n"
        f"Authorization: Bearer {raw_token}\n\n"
        "{\n"
        '  "action": "test_run",\n'
        f'  "project": "{doc.get("project_id")}",\n'
        f'  "doc_id": "{doc["doc_id"]}"\n'
        "}\n", kind='test_run', locale=locale)
    )


def _reference_section(api_base_url: str, doc_id: str, ref_doc_ids: Optional[list] = None) -> str:
    """The test-run mention's reference section: the TS, then ``ref_doc_ids`` (F116-4) each once."""
    refs = [d for d in dict.fromkeys(ref_doc_ids or []) if d and d != doc_id]
    if not refs:
        return f"## Reference document\n---\nGET {api_base_url}/document/{doc_id}\n\n"
    listed = "".join(f"GET {api_base_url}/document/{d}\n" for d in (doc_id, *refs))
    return f"## Reference documents\n---\n{listed}\n"


def _build_spec_result_mention(
    *,
    doc: dict,
    api_base_url: str,
    raw_token: str,
    continuous: bool = False,
    locale: Optional[str] = None,
    ref_doc_ids: Optional[list] = None,
) -> str:
    """Hand-off for a specification TS: ai/manual/external result entry only.

    had the worker run the automated Cases in its own environment and submit
    them. Since 0632/0684 the server runs them: their official result comes from
    a server run only and the inbox refuses them. This token therefore carries only the
    Cases whose results are entered -- ai, manual and external ones. An ``ai`` Case (AI 확인)
    is the worker's own check: it verifies the Case and records the verdict with its evidence,
    which is how an AI-checked Case gets its result. An automated Case no server
    runner exists for is not entered either; it stays NOT_RUN. POSTing without results hands
    the step to the server run instead.
    """
    cases = test_spec_service.parse_spec(_read_doc_content_or_empty(doc))["cases"]
    entry_ids = {case["case_id"] for case in cases if test_spec_service.case_check(case)[0] != "code"}
    entry_cases = [case for case in cases if case["case_id"] in entry_ids]
    server_cases = [case for case in cases if case["case_id"] not in entry_ids]
    continuous_block = ""
    chain_note = ""
    if continuous:
        from flowgate.ai.prompt.mention.service import _CONTINUOUS_TEXT

        chain_text = _CONTINUOUS_TEXT.get(locale or "ko", _CONTINUOUS_TEXT["ko"])
        continuous_block = f"## Continuous work\n---\n{chain_text}\n\n"
        chain_note = (
            "This POST is your LAST step on this chain hop. On overall PASS the TSR is "
            "assembled and approved by the server and the chain resumes with a fresh worker "
            "if the target lies beyond the TSR; on FAIL/BLOCKED/NOT_RUN the chain stops for "
            "failure-origin review or a human. Do NOT write the TSR yourself.\n"
        )

    def _case_line(case: dict) -> str:
        required = "required" if case.get("required") else "optional"
        return (f"- {case['case_id']} ({case.get('execution_mode')}, {required}): "
                f"{case.get('title') or ''}")

    entry_block = "\n".join(_case_line(case) for case in entry_cases) or "- (none)"
    server_block = "\n".join(_case_line(case) for case in server_cases) or "- (none)"
    project = doc.get("project_id")
    return (
        terminal_prompt.prepare("## Document information\n"
        "---\n"
        f"project: {project}\n"
        f"module: {doc.get('module') or 'none'}\n"
        f"group: {doc.get('group_id')}\n"
        "type: TS (test specification, test_contract_version: 2)\n"
        f"title: {doc.get('title') or ''}\n\n"
        f"{continuous_block}"
        "## Server assembled report contract\n"
        "Do NOT write or upload TSR markdown. Record results and evidence per case; the server assembles the report.\n"
        "A 409 report_server_generated is expected for any attempted TSR write: do not ask a question about it. "
        "Continue with the result API below and let the server assemble the report.\n"
        "Resolve open case remarks first, then execute unrun cases. Wait for all server runs to finish before ending.\n"
        f"GET {api_base_url}/documents/{doc['doc_id']}/test-spec/remarks\n"
        f"POST {api_base_url}/documents/test-results\n"
        "Use the same Bearer and {doc_id, results: [{case_id, status, actual}], overall_comment} for incremental "
        "result entry. This API keeps the token usable for later cases and regenerates TSR after each submission. "
        "Completion means all case results are recorded and the server report is assembled, not a document submission.\n\n"
        "## AI/manual/external result entry\n"
        "---\n"
        "Read the approved TS. Verify ONLY the Cases listed under \"Cases you record\" and "
        "submit one result per Case ID. The EXPECTED result comes from the requirement, never "
        "from the current implementation.\n"
        "- `ai` Cases (AI check) are verified by you: follow the procedure against the actual "
        "behaviour or source, compare it with the expected result and check points, and attach "
        "the evidence you observed (log, structured output, file, url, screenshot).\n"
        "- Submit PASS/FAIL only for what you actually verified; otherwise BLOCKED (with the "
        "reason) or NOT_RUN.\n"
        "- A prose report alone is not a result submission. Record every Case you own via "
        "the results array below, with actual observations and evidence; use BLOCKED or "
        "NOT_RUN when verification could not be completed.\n"
        "- Never report PASS for a case you did not verify, and never weaken an expected "
        "result to match the actual one. Do not edit the TS in this step.\n"
        "- The automated Cases are NOT yours: their official result comes from the FlowGate "
        "server run only. A submitted result for one of them is refused "
        "(`refused_results`); the rest of the submission still records. An automated Case "
        "the server has no runner for stays NOT_RUN -- do not submit it either.\n"
        "- POST without `results`/`junit_xml` to hand this step to the server run of the "
        "automated Cases instead (the TS approval already queued it).\n"
        f"{chain_note}\n"
        "## Code case execution\n"
        f"POST {api_base_url}/documents/{doc['doc_id']}/test-spec/cases/<case_id>/run\n"
        "Use this card execution Bearer and an empty body for each code case. "
        "Only this TS is authorized. The server attaches the exit summary; PASS requires exit 0.\n\n"
        "## Evidence files\n"
        f"GET {api_base_url}/documents/{doc['doc_id']}/test-spec/evidence?case_id=<case_id>\n"
        f"POST {api_base_url}/documents/{doc['doc_id']}/test-spec/cases/<case_id>/evidence\n"
        "Use the same Bearer. Multipart fields: file, kind (input/log/output), attempt (from GET). "
        "Upload each file separately; use the returned fg-attachment link. Manual PASS requires "
        "an output attachment in the current attempt. Text and URL claims do not satisfy it.\n\n"
        "Cases you record:\n"
        f"{entry_block}\n\n"
        "Automated Cases -- server run only (do not submit):\n"
        f"{server_block}\n\n"
        f"{_reference_section(api_base_url, doc['doc_id'], ref_doc_ids)}"
        "## Artifact registration\n"
        "---\n"
        f"POST {api_base_url}/inbox\n"
        f"Authorization: Bearer {raw_token}\n\n"
        "{\n"
        '  "action": "test_run",\n'
        f'  "project": "{project}",\n'
        f'  "doc_id": "{doc["doc_id"]}",\n'
        '  "results": [\n'
        '    {"case_id": "TC-001", "status": "PASS|FAIL|BLOCKED|NOT_RUN", '
        '"actual": "<observed result>",\n'
        '     "evidence": [{"kind": "log|text|structured|file|url|screenshot", '
        '"value": "<evidence>"}], "defect_ref": "<optional>"}\n'
        "  ],\n"
        '  "junit_xml": "<optional: a JUnit XML report for the Cases you record>"\n'
        "}\n", kind='test_spec', locale=locale)
    )


def shape_run(run: dict, *, include_cases: bool = False) -> dict:
    from flowgate.ai.invoke.engine.provenance import to_api_payload

    failure_origin_provider = to_api_payload({
        "ai_run_id": run.get("failure_origin_ai_run_id"),
        "actual_provider_id": run.get("failure_origin_actual_provider_id"),
        "actual_provider_name": run.get("failure_origin_actual_provider_name"),
    })
    out = {
        "run_id": run.get("run_id"),
        "revision_no": run.get("revision_no"),
        "status": run.get("status"),
        "triggered_via": run.get("triggered_via"),
        "runner_id": run.get("runner_id"),
        "case_total": run.get("case_total"),
        "case_passed": run.get("case_passed"),
        "case_failed": run.get("case_failed"),
        "error": run.get("error"),
        "tsr_doc_id": run.get("tsr_doc_id"),
        "failure_origin": run.get("failure_origin"),
        "failure_origin_comment": run.get("failure_origin_comment"),
        "failure_origin_provider": failure_origin_provider,
        "code_rework_cycle": count_code_rework_cycles(run.get("doc_id"))
        if run.get("failure_origin") else None,
        # expose the recorded execution root so a "ran in main" report
        # can be checked against the run itself, not just the assembled TSR.
        "source_root": run.get("source_root"),
        "source_root_kind": run.get("source_root_kind"),
        "port": run.get("port"),
        "started_at": run.get("started_at"),
        "finished_at": run.get("finished_at"),
        "created_at": run.get("created_at"),
        # NULL/absent for every legacy executable run; 2 for a specification-TS
        # result record, whose verdict is `overall` (server-computed) — never `status` alone.
        "contract_version": run.get("contract_version"),
        "overall": run.get("overall"),
    }
    if run.get("contract_version") == test_spec_service.CONTRACT_SPEC:
        meta = test_spec_service.load_result_meta(run.get("result_meta"))
        out["gate_passed"] = run.get("overall") == "PASS"
        out["summary"] = {
            key: meta.get(key)
            for key in ("counts", "required_counts", "optional_counts")
        }
        out["unmapped"] = meta.get("unmapped") or []
        out["conflicts"] = meta.get("conflicts") or []
        out["source_identity"] = meta.get("source_identity") or {}
        out["result_sources"] = meta.get("result_sources") or []
        out["basis_id"] = meta.get("basis_id")
        out["test_basis"] = meta.get("test_basis")
        out["run_kind"] = meta.get("run_kind")
        out["execution_root"] = meta.get("execution_root")
        if meta.get("run_kind") == "spec_execution":
            # queued/preparing/executing/finalizing/finished, how it was admitted
            # (approval or request) and why it did not run when it was refused.
            out["phase"] = meta.get("phase")
            out["admission"] = meta.get("admission")
            out["selected_case_ids"] = meta.get("selected_case_ids") or []
            out["reported_case_ids"] = meta.get("reported_case_ids") or []
            out["prepare_refused"] = meta.get("prepare_refused")
            out["worktree_wait"] = meta.get("worktree_wait")
    if include_cases:
        items = [_shape_case_item(case) for case in db_test_runs.list_cases(run["run_id"])]
        out["setup"] = [item for item in items if item["kind"] in {"setup", "service", "wait"}]
        out["cases"] = [item for item in items if item["kind"] == "case"]
        out["teardown"] = [item for item in items if item["kind"] == "teardown"]
    return out


def _shape_case_item(case: dict) -> dict:
    shaped = {
        "step_no": case.get("case_no"),
        "kind": case.get("kind") or "case",
        "case_no": case.get("case_no"),
        "case_title": case.get("case_title"),
        "cmd": case.get("cmd"),
        "expect": case.get("expect"),
        "result": case.get("result"),
        "exit_code": case.get("exit_code"),
        "duration_ms": case.get("duration_ms"),
        "output_tail": case.get("output_tail"),
        "finished_at": case.get("finished_at"),
        # exposed as-is (already human-readable strings
        # produced by _evaluate_case_assertion); NULL for legacy (assert-less) cases.
        "assert_mode": case.get("assert_mode"),
        "actual": case.get("actual"),
        "comparison_result": case.get("comparison_result"),
    }
    if case.get("case_status") is not None:
        # a specification-TS case — the four-state verdict plus its evidence.
        row = test_spec_service.stored_case_to_row(case)
        shaped["case_status"] = row["status"]
        for key in (
            "category", "requirement", "required", "precondition", "input", "procedure",
            "check_points", "automation_ref", "run_command", "evidence", "defect_ref",
            "execution_mode",
            "checked_by", "checked_at", "note", "source_name", "source_identity",
            "result_origin", "mapping_conflict", "result_count", "carried_from_run_id",
            "content", "check", "checker", "result", "skip_reason", "result_by",
        ):
            shaped[key] = row.get(key)
    return shaped


def load_test_run_embed(doc_id: str) -> tuple[Optional[dict], list[dict]]:
    try:
        runs = db_test_runs.list_by_doc(doc_id) or db_test_runs.list_by_tsr_doc(doc_id)  # F134: a report (TSR) is read with the runs that wrote it
    except Exception:
        return None, []
    history = [shape_run(row, include_cases=False) for row in runs]
    latest = shape_run(runs[0], include_cases=True) if runs else None
    return latest, history


def load_group_test_run(group_id: Optional[str]) -> dict:
    """Group-wide "a test is running right now" signal for the document detail payload.

    The per-document ``test_run`` embed above only ever describes the
    document being fetched, so a sibling document's action bar had no way to know a run
    was in flight and stayed fully clickable. This block is computed from the group the
    fetched document belongs to, exactly like the workflow head fields next to it, so
    every tab of the group receives the same answer.

    a query failure returns ``active=None``, not ``active=False``. The
    client (DocHeader.vue's ``groupTestRunActive``) only treats a strict boolean as an
    answer and otherwise reports "unconfirmed", which MainPanel then fail-closes to locked.
    Answering ``False`` here was indistinguishable from "confirmed: no run in this group" —
    a transient DB error mid-run would unlock every sibling document's action bar for as
    long as the error persisted, defeating the whole point of this display-only extra.
    """
    try:
        row = db_test_runs.get_active_by_group(group_id or "")
    except Exception:  # noqa: BLE001 - a display-only extra must never break document GET
        return {"active": None, "run_id": None, "doc_id": None, "status": None}
    if not row:
        return {"active": False, "run_id": None, "doc_id": None, "status": None}
    return {
        "active": True,
        "run_id": row.get("run_id"),
        "doc_id": row.get("doc_id"),
        "status": row.get("status"),
    }


# ── Specification TS: result intake, TSR test report, gate ─────────────────


def load_spec_ts(doc_id: str) -> tuple[dict, dict]:
    """Resolve a TS that may receive results, or raise the precise 4xx.

    The executable runner and this intake are the two sides of the contract boundary:
    a legacy TS is refused here exactly as a specification TS is refused by
    ``validate_and_create_run``.
    """
    doc = db_docs.get_by_id(doc_id)
    if doc is None:
        raise _http_error(404, "doc_not_found", doc_id=doc_id)
    if process_service.is_group_disposed(doc.get("group_id")):
        raise _http_error(409, "group_disposed", doc_id=doc_id)
    if (doc.get("type_code") or "").upper() != "TS":
        raise _http_error(422, "no_test_cases", doc_id=doc_id, detail="document type is not TS")
    content = _read_doc_content_or_empty(doc)
    contract = test_spec_service.detect_contract_version(content)
    if contract == test_spec_service.CONTRACT_LEGACY:
        raise _http_error(
            422,
            "legacy_ts_requires_execution",
            doc_id=doc_id,
            contract_version=contract,
            detail=(
                "This TS has no test_contract_version marker, so it is a legacy executable "
                "TS: start a server test run instead of submitting results."
            ),
        )
    if contract != test_spec_service.CONTRACT_SPEC:
        raise _http_error(
            422, "unsupported_contract", doc_id=doc_id, contract_version=contract,
            detail=f"test_contract_version={contract!r} is not supported by this server.",
        )
    parsed = test_spec_service.parse_spec(content)
    if parsed["errors"]:
        raise _http_error(
            422, "invalid_spec", doc_id=doc_id,
            detail="; ".join(err["message"] for err in parsed["errors"][:10]),
            errors=parsed["errors"],
        )
    return doc, parsed


def record_spec_results(
    *,
    doc_id: str,
    runner_id: str,
    triggered_via: str,
    results=None,
    junit_xml: Optional[str] = None,
    source_identity: Optional[dict] = None,
    replace: bool = False,
    locale: str = "ko",
    chain_context: Optional[dict] = None,
    submitted_overall=None,
    execution_run_id: Optional[str] = None,
    execution_basis: Optional[dict] = None,
    execution_cases: Optional[list[dict]] = None,
    execution_live: Optional[dict] = None,
    overall_comment: Optional[str] = None,
) -> dict:
    """Validate and store one result submission for a valid specification TS (card approval follows results).

    Results arrive as an explicit payload (manual/external/AI-scratch/CI) and/or a JUnit
    XML report, and are mapped onto the TS by explicit Case ID. Unless ``replace`` is set,
    cases this submission does not mention keep the verdict (and evidence) of the previous
    submission for the same TS revision — manual results can follow the automated ones.

    Any ``overall`` a caller sends is ignored: the verdict is computed here from the
    required cases and the ignored claim is kept in result_meta for audit.

    every result is recorded under the Basis of the source it was
    made on. A server run passes the Basis it executed (``execution_basis``) and the live
    state it measured after executing (``execution_live``); a manual/external submission
    measures the live source once, here, before the admission lock. A TS whose Group has
    no worktree has nothing to measure and is recorded without a Basis.
    """
    doc, parsed = load_spec_ts(doc_id)
    from flowgate.delivery.verify.runs import basis as test_basis_service
    if execution_cases is not None:
        parsed = {**parsed, "cases": execution_cases}
    judged = None
    if execution_basis is not None:
        basis = execution_basis
        if execution_live is not None:
            judged = test_basis_service.judge(basis, execution_live)
    else:
        reference = db_test_runs.latest_spec_run(doc_id, doc.get("revision_no") or 0)
        reference_basis = test_spec_service.load_result_meta((reference or {}).get("result_meta")).get("test_basis")
        live_state = test_basis_service.run_live_state(doc, reference_basis, parsed["cases"])
        if live_state["live"] is None and not live_state["no_worktree"]:
            raise _http_error(409, "basis_unavailable", doc_id=doc_id,
                              basis_state=live_state["state"], reasons=live_state["reasons"])
        basis = live_state["live"]
        if basis is not None:
            probe = basis.get("probe") or {}
            basis = {key: value for key, value in basis.items() if key != "probe"}
            basis["binding"] = {"git_revision": probe.get("source_revision"),
                                "source_dirty": probe.get("source_dirty"),
                                "measured_at": now_iso(), "submission": triggered_via,
                                "project_id": doc.get("project_id"),
                                "group_id": doc.get("group_id")}
        if basis is not None and reference_basis:
            # Manual cases following an attempt's code cases keep the same source context.
            inherited = reference_basis.get("binding") or {}
            for key in ("execution_token_id", "group_basis_id"):
                if inherited.get(key):
                    basis["binding"][key] = inherited[key]
        judged = test_basis_service.judge(basis, live_state)
    if basis:
        # server authority outranks a caller's claim
        source_identity = test_basis_service.source_identity(basis)
    # F81: approved reports remain editable; result changes are handled on regeneration.
    now = now_iso()
    normalized: list[dict] = []
    sources: list[str] = []
    try:
        if results not in (None, []):
            normalized.extend(test_spec_service.normalize_results(
                results, submitted_by=runner_id, now=now,
                default_source_identity=source_identity,
                default_origin="manual" if triggered_via == "ui" else "payload",
                # who recorded it: a person on the screen, otherwise the AI worker.
                actor_kind="human" if triggered_via == "ui" else "ai",
            ))
            sources.append("results")
        if junit_xml:
            normalized.extend(test_spec_service.parse_junit_xml(
                junit_xml, submitted_by=runner_id, now=now,
                default_source_identity=source_identity,
            ))
            sources.append("junit_xml")
    except test_spec_service.SpecResultError as exc:
        raise _http_error(422, exc.code, doc_id=doc_id, detail=exc.detail,
                          errors=exc.errors) from exc
    # A person's own entry on the screen is recorded under the authenticated user;
    # a server execution (even one started from the UI) is not a human self-check.
    human_entry = triggered_via == "ui" and execution_basis is None
    if human_entry:
        recorder = test_spec_service.human_result_by(runner_id, at=now)
        for row in normalized:
            row.update(result_by=dict(recorder), origin="manual", checked_by=runner_id)
    refused: list[dict] = []
    if execution_basis is None:
        # the official result of a Case the server runs comes from a
        # server run only -- never from a person's or a worker's own environment.
        normalized, refused = refuse_server_run_results(parsed["cases"], normalized)
        if refused and not normalized:
            raise _http_error(
                422, "automated_results_server_only", doc_id=doc_id,
                detail=("Results for automated Cases are produced by the server run only. "
                        "Start a run of the TS instead; submit results for ai/manual/external "
                        "Cases only."),
                refused_results=refused,
                entry_case_ids=result_entry_case_ids(parsed["cases"]),
            )
    from flowgate.delivery.verify.runs import evidence as test_evidence_service
    if not normalized:
        raise _http_error(
            422, "spec_results_required", doc_id=doc_id,
            detail="Submit at least one result (results[] and/or junit_xml).",
        )

    revision_no = doc.get("revision_no") or 0
    with _admission_lock:
        # Human self-check entries do not claim a server execution or its evidence.
        # Server executions (including UI-started runs) and tokens keep PASS checks.
        if not human_entry:
            test_evidence_service.validate_passes(doc, parsed["cases"], normalized, execution_run_id)
        pending = db_test_runs.get_pending_failure_origin(doc_id)
        if pending is not None:
            raise _http_error(
                409, "failure_origin_pending", doc_id=doc_id, run_id=pending["run_id"]
            )
        running = db_test_runs.get_running_by_doc(doc_id)
        if running is not None and running["run_id"] != execution_run_id:
            raise _http_error(409, "run_in_progress", doc_id=doc_id, run_id=running["run_id"])
        previous_run = None if replace else (
            db_test_runs.latest_spec_result(doc_id, revision_no, basis["basis_id"])
            if basis else db_test_runs.latest_spec_run(doc_id, revision_no)
        )
        previous: dict = {}
        # F134: the execution's own run is no earlier record -- a result kept from it is not "carried from" itself.
        carried_from = (previous_run or {}).get("run_id")
        if carried_from and carried_from == execution_run_id:
            carried_from = None
        if previous_run is not None:
            for stored in db_test_runs.list_cases(previous_run["run_id"]):
                if stored.get("case_status") is None:
                    continue
                row = test_spec_service.stored_case_to_row(stored)
                if row.get("result_origin") == "missing":
                    continue  # nothing was ever recorded for it — stays NOT_RUN
                previous[test_spec_service.case_id_key(row["case_id"])] = {
                    **row,
                    "carried_from_run_id": row.get("carried_from_run_id") or carried_from,
                }
        mapped = test_spec_service.map_results(
            parsed["cases"], normalized, previous=previous,
            previous_run_id=carried_from,
        )
        summary = test_spec_service.compute_overall(mapped["cases"])
        if mapped["unmapped"] and summary["overall"] == "PASS":
            summary = {**summary, "overall": "BLOCKED", "gate_passed": False}
        overall = summary["overall"]
        if any(row.get("status") == "FAIL" for row in normalized):
            from flowgate.delivery.verify.runs.card_changes import reopen
            reopen(doc)
        meta = {
            "counts": summary["counts"],
            "required_counts": summary["required_counts"],
            "optional_counts": summary["optional_counts"],
            "gate_passed": summary["gate_passed"],
            "unmapped": mapped["unmapped"],
            "conflicts": mapped["conflicts"],
            "source_identity": test_spec_service.normalize_source_identity(source_identity),
            "result_sources": sources,
            "submitted_by": runner_id,
            "submission_channel": triggered_via,
            "replace": bool(replace),
            "previous_run_id": (previous_run or {}).get("run_id"),
            "basis_id": (basis or {}).get("basis_id"),
            "test_basis": basis,
            # the server run this record came from (absent for an entry), and the
            # results this submission was not allowed to record.
            "execution_run_id": execution_run_id,
            "refused_results": refused,
        }
        if judged is not None:
            # The live source as measured for this record; finalize uses it, not a re-measure.
            meta["live_verdict"] = {"state": judged["state"], "reasons": judged["reasons"],
                                    "live_basis_id": judged["live_basis_id"]}
        if submitted_overall not in (None, ""):
            meta["ignored_submitted_overall"] = str(submitted_overall)[:32]
        if chain_context:
            meta["chain"] = chain_context
        if overall_comment is None:
            comment_run = previous_run or db_test_runs.latest_spec_run(doc_id)
            overall_comment = test_spec_service.load_result_meta((comment_run or {}).get("result_meta")).get("overall_comment")
        if overall_comment and str(overall_comment).strip():
            # F81: the AI's few lines over the whole run, shown under the scenario list.
            meta["overall_comment"] = str(overall_comment).strip()[:4000]
        run = db_test_runs.insert_spec_run(
            doc_id=doc_id,
            revision_no=revision_no,
            triggered_via=triggered_via,
            runner_id=runner_id,
            rows=mapped["cases"],
            status="passed" if overall == "PASS" else "failed",
            overall=overall,
            result_meta=json.dumps(meta, ensure_ascii=False),
            case_passed=summary["counts"]["pass"],
            case_failed=summary["counts"]["fail"],
            error=test_spec_service.gate_error_code(overall),
            locale=locale,
            case_meta=[test_spec_service.case_row_to_meta(row) for row in mapped["cases"]],
        )
    return {"doc": doc, "run": run, "summary": summary, "mapped": mapped, "refused": refused}


def save_overall_comment(*, doc_id: str, overall_comment: str) -> dict:
    """F81-24: store only the report's overall comment on the TS's newest result record.

    The report window sends ``{doc_id, results: [], overall_comment}`` with no result. That is
    not a result submission: no Basis is measured, nothing is mapped, no gate is applied and
    no new record is written. Verdict, counts and card state stay as they are; only
    ``result_meta.overall_comment`` of ``latest_spec_run`` changes, and the report is rebuilt
    through the existing regeneration path so the report view shows the new comment.
    """
    text = str(overall_comment or "").strip()
    if not text:
        raise _http_error(
            422, "spec_results_required", doc_id=doc_id,
            detail="Submit at least one result (results[] and/or junit_xml).",
        )
    doc = db_docs.get_by_id(doc_id)
    if doc is None:
        raise _http_error(404, "doc_not_found", doc_id=doc_id)
    if process_service.is_group_disposed(doc.get("group_id")):
        raise _http_error(409, "group_disposed", doc_id=doc_id)
    if (doc.get("type_code") or "").upper() != "TS":
        raise _http_error(422, "no_test_cases", doc_id=doc_id, detail="document type is not TS")
    with _admission_lock:
        latest = db_test_runs.latest_spec_run(doc_id)
        if latest is None:
            raise _http_error(
                409, "overall_comment_no_run", doc_id=doc_id,
                detail="This TS has no result record yet. Record a result before the overall comment.",
            )
        meta = test_spec_service.load_result_meta(latest.get("result_meta"))
        meta["overall_comment"] = text[:4000]
        db_test_runs.set_run_result_meta(latest["run_id"], json.dumps(meta, ensure_ascii=False))
    tsr_doc_id = None
    report_error = None
    try:
        from flowgate.delivery.verify.runs.card_changes import regenerate
        tsr_doc_id = regenerate(doc)
    except Exception as exc:  # noqa: BLE001 -- the comment is saved; the report view reads the record
        logger.warning("TSR regeneration deferred after overall comment save: %s: %s",
                       doc_id, exc, exc_info=True)
        report_error = "report_regeneration_deferred"
    return {
        "ok": True,
        "doc_id": doc_id,
        "run_id": latest["run_id"],
        "overall_comment": meta["overall_comment"],
        "tsr_doc_id": tsr_doc_id,
        "report_error": report_error,
    }


def finalize_spec_results(doc: dict, run: dict, *, locale: str = "ko") -> dict:
    """Assemble/refresh the TSR for a recorded submission and apply the gate.

    TSR existence and the test gate are separate facts: the report is written
    for every submission, PASS or not; only an overall PASS lets the TSR be approved and
    the workflow move on. FAIL goes to failure-origin review on an unmanned chain; BLOCKED
    and NOT_RUN are holds for a human.

    (finalizing): the result stays recorded under the Basis it was made
    on. Its live verdict (measured when it was recorded, else measured here, outside the
    admission lock) decides the rest: valid applies the gate; stale (the source moved after
    execution) or unverifiable still rewrites the report -- marked not valid for the current
    source -- but opens no gate, resumes no chain and leaves a stop notice for a human.
    """
    from flowgate.delivery.verify.runs import basis as test_basis_service
    run_id = run["run_id"]
    tsr_doc_id: Optional[str] = None
    report_error: Optional[str] = None
    meta = test_spec_service.load_result_meta(run.get("result_meta"))
    judged = meta.get("live_verdict")
    if judged is None:
        run_basis = meta.get("test_basis") or (
            {"basis_id": meta["basis_id"]} if meta.get("basis_id") else None)
        measured = test_basis_service.verdict(db_docs.get_by_id(doc["doc_id"]), run_basis)
        judged = {"state": measured["state"], "reasons": measured["reasons"],
                  "live_basis_id": measured["live_basis_id"]}
        meta["live_verdict"] = judged
        db_test_runs.set_run_result_meta(run_id, json.dumps(meta, ensure_ascii=False))
        run = {**run, "result_meta": json.dumps(meta, ensure_ascii=False)}
    valid = judged["state"] == test_basis_service.VALID
    if not process_service.is_group_disposed(doc.get("group_id")):
        with _admission_lock:
            try:
                tsr_doc_id = assemble_tsr(
                    doc, run, db_test_runs.list_cases(run_id), locale=locale, run_chain=False
                )
                db_test_runs.set_run_tsr_doc(run_id, tsr_doc_id)
            except Exception as exc:  # noqa: BLE001 — recorded as a distinct terminal error
                logger.warning("TSR assembly failed for %s: %s", run_id, exc, exc_info=True)
                report_error = "report_assembly_failed"
                db_test_runs.mark_spec_report_failed(run_id)
    finished = db_test_runs.get_run(run_id) or run
    _emit_finished(doc, finished, tsr_doc_id)
    overall = finished.get("overall")
    outcome: dict = {
        "tsr_doc_id": tsr_doc_id,
        "overall": overall,
        "gate_passed": overall == "PASS" and report_error is None and valid,
        "failure_origin": None,
        "continuation": None,
    }
    if not valid:
        # : not a verdict on the current source -- stop for a human, who
        # runs again. No failure-origin review (nothing failed on the current source).
        outcome.update({"stale": True, "basis_state": judged["state"],
                        "basis_reasons": judged["reasons"]})
        _maybe_notify_chain_failure(doc, {**finished, "error": "basis_" + judged["state"]})
        return outcome
    if report_error is not None:
        outcome["error"] = report_error
        _maybe_notify_chain_failure(doc, finished)
        outcome["continuation"] = continue_chain_after_test_gate(doc, finished)
        return outcome
    if overall == "PASS":
        if tsr_doc_id:
            _maybe_chain_auto_approve_tsr(doc, tsr_doc_id)
        outcome["continuation"] = continue_chain_after_test_gate(doc, finished)
    elif overall == "FAIL":
        outcome["failure_origin"] = _handle_spec_failure(doc, finished)
    else:
        outcome["continuation"] = continue_chain_after_test_gate(doc, finished)
        if (outcome["continuation"] or {}).get("action") != "resumed_for_result_entry":
            # a chain resumed for manual/external entry did not stop.
            _maybe_notify_chain_failure(doc, finished)
    return outcome



def spec_result_response(run_id: str, outcome: dict) -> dict:
    """The 201 body for a recorded specification result (UI route and inbox alike)."""
    run = db_test_runs.get_run(run_id) or {"run_id": run_id}
    shaped = shape_run(run, include_cases=True)
    overall = shaped.get("overall")
    counts = (shaped.get("summary") or {}).get("counts") or {}
    refused = test_spec_service.load_result_meta(run.get("result_meta")).get("refused_results") or []
    refused_note = (
        f" Refused {len(refused)} result(s) for automated Cases (server run only): "
        + ", ".join(str(item.get("case_id")) for item in refused) + "."
        if refused else ""
    )
    return {
        "ok": True,
        "run_id": run_id,
        "doc_id": run.get("doc_id"),
        "contract_version": shaped.get("contract_version"),
        "overall": overall,
        "gate_passed": bool(outcome.get("gate_passed")),
        "status": shaped.get("status"),
        "tsr_doc_id": outcome.get("tsr_doc_id"),
        "summary": shaped.get("summary"),
        "unmapped": shaped.get("unmapped"),
        "conflicts": shaped.get("conflicts"),
        "cases": shaped.get("cases"),
        "failure_origin": outcome.get("failure_origin"),
        "continuation_action": (outcome.get("continuation") or {}).get("action"),
        "refused_results": refused,
        "message": (
            f"Recorded {counts.get('total', 0)} TS cases: PASS {counts.get('pass', 0)}, "
            f"FAIL {counts.get('fail', 0)}, BLOCKED {counts.get('blocked', 0)}, "
            f"NOT_RUN {counts.get('not_run', 0)}. Server-computed overall: {overall}."
            f"{refused_note}"
        ),

    }


def _handle_spec_failure(doc: dict, run: dict) -> dict:
    """A required case FAILed: reuse the existing failure-origin review.

    On an unmanned chain the dedicated classifier decides product_defect (product rework),
    test_defect (test automation / mapping / evidence rework) or hold (human) — the same
    three branches, the same no-weakening constraint. A manual submission leaves the FAIL
    report in front of the human who entered it; nothing is reopened behind their back.
    """
    token_rec = _continuation_token_for_doc(doc, run)
    if token_rec is None:
        return {"routed": "human", "run_id": run["run_id"]}
    db_test_runs.set_failure_origin_pending(run["run_id"])
    try:
        from flowgate.delivery.report.review import failure_origin_review as failure_origin_review_service

        failure_origin_review_service.dispatch_failure_origin_review(
            doc=doc, run=run,
            issued_to=token_rec.get("issued_to") or run.get("runner_id") or "system",
            api_base_url="/flowgate/api/v1",
        )
    except Exception:
        logger.warning("failure-origin invocation issuance failed for %s", run["run_id"],
                       exc_info=True)
        db_test_runs.set_failure_origin_hold(run["run_id"], "failure_origin_invoke_error")
        _maybe_notify_chain_failure(doc, {**run, "error": "failure_origin_invoke_error"})
        return {"routed": "hold", "run_id": run["run_id"], "hold_reason": "failure_origin_invoke_error"}
    return {"routed": "failure_origin_review", "run_id": run["run_id"]}


def tsr_gate_state(tsr_doc: Optional[dict], *, memo: bool = False) -> dict:
    """Is this TSR allowed through the test gate?

    The gate is read from the server record — the newest result record of the TSR's TS —
    never from the TSR text. It applies only when that record is a specification result
    (contract 2); a legacy executable TSR is only ever assembled from an all-green run, so
    its approval semantics are unchanged.

    the valid result is the newest result of the current TS revision
    whose Basis equals the Basis the live source has now. Decision callers (TSR approval,
    chain auto-approval, chain attach) measure the live source once; display callers pass
    ``memo=True`` and only reuse the last measurement -- with no fitting memo the state is
    ``unchecked`` and the gate is shown closed, never measured on a screen request.
    An approved TSR is the record the workflow moved on with and is not judged again.
    """
    ts_id = (tsr_doc or {}).get("target_id") or (tsr_doc or {}).get("triggered_by")
    if not ts_id:
        return {"applies": False, "passed": True}
    latest_any = db_test_runs.latest_by_doc(ts_id)
    ts_doc = db_docs.get_by_id(ts_id)
    if latest_any is None or latest_any.get("contract_version") != test_spec_service.CONTRACT_SPEC:
        # Preserve the historical exemption for already-approved reports.
        if (tsr_doc or {}).get("doc_review_status") == "approved":
            return {"applies": False, "passed": True}
        # The TS contract, not the existence of a run, decides whether results are required.
        # A report-only submission must not bypass the specification gate.
        content = _read_doc_content_or_empty(ts_doc) if ts_doc else ""
        if test_spec_service.is_spec_content(content) and test_spec_service.parse_spec(content)["cases"]:
            return {"applies": True, "passed": False, "overall": "NOT_RUN",
                    "run_id": None, "reason": "case_results_missing"}
        return {"applies": False, "passed": True}
    active_execution = db_test_runs.get_running_by_doc(ts_id)
    if active_execution and active_execution.get("contract_version") == test_spec_service.CONTRACT_SPEC:
        return {"applies": True, "passed": False, "overall": "NOT_RUN",
                "run_id": active_execution["run_id"], "execution_active": True}
    from flowgate.delivery.verify.runs import basis as test_basis_service
    ts_doc = db_docs.get_by_id(ts_id)
    revision = (ts_doc or {}).get("revision_no") or 0
    if (tsr_doc or {}).get("doc_review_status") == "approved":
        # 3.11: the recorded result stands for an already-approved report.
        recorded = db_test_runs.latest_spec_run(ts_id, revision) or db_test_runs.latest_spec_run(ts_id)
        recorded = recorded or latest_any
        return {"applies": True,
                "passed": recorded.get("overall") == "PASS" and recorded.get("status") == "passed",
                "overall": recorded.get("overall"), "run_id": recorded.get("run_id"),
                "basis_id": test_spec_service.load_result_meta(recorded.get("result_meta")).get("basis_id"),
                "stale": False, "basis_state": test_basis_service.VALID, "basis_reasons": []}
    newest = db_test_runs.latest_spec_run(ts_id, revision)
    newest_basis = test_spec_service.load_result_meta((newest or {}).get("result_meta")).get("test_basis")
    state = test_basis_service.run_live_state(ts_doc, newest_basis, memo=memo) if ts_doc else {
        "live": None, "state": test_basis_service.UNVERIFIABLE, "no_worktree": False,
        "reasons": [test_basis_service.REASON_UNMEASURABLE + ":ts_missing"]}
    live = state["live"]
    live_id = (live or {}).get("basis_id")
    unchecked = state["state"] == test_basis_service.UNCHECKED
    if live is not None:
        latest = db_test_runs.latest_spec_result(ts_id, revision, live_id)
    elif state["no_worktree"]:
        latest = db_test_runs.latest_spec_result(ts_id, revision, None)
    elif unchecked:
        # Display only: no memo fits, so the newest record is shown provisionally. The
        # approval guard measures and decides; the screen must not lock [approve] on a
        # judgement it never made.
        latest = db_test_runs.latest_spec_run(ts_id, revision)
    else:
        latest = None
    if latest is None:
        # No result made on the live source: the newest result of this revision (if any)
        # is stale; with no live Basis it is unchecked/unverifiable.
        newest = db_test_runs.latest_spec_run(ts_id, revision)
        newest_basis = test_spec_service.load_result_meta((newest or {}).get("result_meta")).get(
            "test_basis") if newest else None
        judged = (test_basis_service.judge(newest_basis, state) if newest is not None else
                  {"state": state["state"] or test_basis_service.STALE,
                   "reasons": state["reasons"] or [test_basis_service.REASON_BASIS_MISSING]})
        return {"applies": True, "passed": False, "overall": "NOT_RUN",
                "run_id": None, "basis_id": live_id, "stale": True,
                "stale_run_id": (newest or {}).get("run_id"),
                "basis_state": judged["state"], "basis_reasons": judged["reasons"]}
    attempt_meta = test_spec_service.load_result_meta(latest_any.get("result_meta"))
    # no execution failure (a prepare refusal included) newer than the result.
    # Whatever source it ran on (or none: a run refused before it could measure has no
    # basis_id): a failure on another source in between still blocks an A-B-A return.
    if (attempt_meta.get("run_kind") == "spec_execution"
            and latest_any.get("status") == "failed"
            and latest_any.get("run_id") != latest.get("run_id")
            and str(latest_any.get("created_at") or "") >= str(latest.get("created_at") or "")):
        return {"applies": True, "passed": False, "overall": "BLOCKED",
                "run_id": latest_any["run_id"], "basis_id": live_id,
                "execution_error": latest_any.get("error")}
    return {
        "applies": True,
        "passed": latest.get("overall") == "PASS" and latest.get("status") == "passed",
        "overall": latest.get("overall"),
        "run_id": latest.get("run_id"),
        "basis_id": live_id,
        "stale": False,
        "basis_state": state["state"] if unchecked else test_basis_service.VALID,
        "basis_reasons": state["reasons"] if unchecked else [],
        **({"provisional": True} if unchecked else {}),
    }


def _chain_stop_codes() -> tuple[str, str]:
    from flowgate.ai.invoke.engine.runtime import (
        TEST_GATE_BLOCKED_STOP_CODE,
        TEST_RUN_PENDING_STOP_CODE,
    )

    return TEST_RUN_PENDING_STOP_CODE, TEST_GATE_BLOCKED_STOP_CODE


def _chain_api_base(run: Optional[dict], doc: dict) -> str:
    """The API base the resumed hop's mention must carry.

    Captured from the POST that handed the chain to the test gate (result_meta.chain), so a
    test that finishes minutes later still builds the same absolute URLs the chain used.
    """
    candidates = [run] if run else []
    try:
        candidates.extend(db_test_runs.list_by_doc(doc["doc_id"])[:5])
    except Exception:  # noqa: BLE001
        pass
    for candidate in candidates:
        chain = test_spec_service.load_result_meta((candidate or {}).get("result_meta")).get("chain")
        if isinstance(chain, dict) and chain.get("api_base_url"):
            return str(chain["api_base_url"])
    from config import settings

    return f"http://127.0.0.1:{settings.FLOWGATE_PORT}{settings.CONTEXT.rstrip('/')}/api/v1"


def continue_chain_after_test_gate(
    doc: Optional[dict],
    run: Optional[dict] = None,
    *,
    api_base_url: Optional[str] = None,
    locale: Optional[str] = None,
    log_end: bool = True,
) -> dict:
    """Decide what an unmanned chain does once its test gate has an outcome.

    Replaces the old "chain ends here by design" end. Nothing new is built: the hop that
    handed the TS to the gate parked the ordinary durable system row
    (stop_code=test_run_pending, ai_invoke_paused_chains), and a PASS resumes it through
    the ordinary ``resume_chain`` — group lock + paused-row CAS + advance_workflow +
    start_run with a fresh worker. Called from both ends of the race (the test outcome, and
    the hop worker's finalization); whichever sees both facts first acts, the paused-row
    CAS makes the other a no-op.

    * gate not passed (FAIL/BLOCKED/NOT_RUN, failed/cancelled run) → the parked row is
      relabelled test_gate_blocked and the chain stays stopped;
    * gate passed and the chain target is the TSR (or nothing is left) → the row is removed
      and continuous_work_ended is recorded;
    * gate passed and the target lies beyond → resume_chain.
    """
    if not doc:
        return {"action": "no_document"}
    try:
        token_rec = _continuation_token_for_doc(doc, run)
        if token_rec is None:
            return {"action": "not_chain"}
        group_id = doc.get("group_id")
        from flowgate.ai.invoke.repository import ai_invoke_paused_chains as db_paused
        from flowgate.flow.workflow.repository import workflow_sequences as db_wfseq

        pending_code, blocked_code = _chain_stop_codes()
        row = db_paused.get_by_group(group_id) if group_id else None
        own_row = (
            row
            if row is not None
            and (row.get("stop_kind") or "user") == "system"
            and row.get("stop_code") in (pending_code, blocked_code)
            else None
        )

        latest = db_test_runs.latest_by_doc(doc["doc_id"])
        latest_status = (latest or {}).get("status")
        if latest_status in ("running", "cancelling"):
            return {"action": "waiting_gate"}
        latest_passed = latest_status == "passed" and (
            (latest or {}).get("contract_version") != test_spec_service.CONTRACT_SPEC
            or (latest or {}).get("overall") == "PASS"
        )
        if latest is not None and not latest_passed:
            if own_row is not None and own_row.get("stop_code") == pending_code:
                if _awaits_result_entry(doc, latest):
                    # the server run is done and only entered Cases
                    # (manual/external) keep the gate shut. Resuming lands on the TSR head
                    # again, whose hop is a manual/external-only result-entry token.
                    return _resume_parked_chain(doc, run, own_row, api_base_url=api_base_url,
                                                locale=locale, token_rec=token_rec,
                                                action="resumed_for_result_entry")
                db_paused.mark_stop_code(group_id, blocked_code,
                                         stop_run_id=own_row.get("stop_run_id"))
            return {"action": "gate_blocked", "overall": (latest or {}).get("overall"),
                    "status": latest_status}

        item = _tsr_slot_item(doc, db_wfseq)
        tsr_doc_id = (item or {}).get("result_doc_id")
        tsr_doc = db_docs.get_by_id(tsr_doc_id) if tsr_doc_id else None
        if tsr_doc is None or tsr_doc.get("doc_review_status") != "approved":
            return {"action": "waiting_gate", "tsr_doc_id": tsr_doc_id}
        gate = tsr_gate_state(tsr_doc)
        if gate["applies"] and not gate["passed"]:
            return {"action": "gate_blocked", "overall": gate.get("overall")}

        from flowgate.ai.invoke.engine.chain import _next_incomplete_item_seq

        stored_target = (
            own_row.get("continuation_target_seq") if own_row is not None
            else token_rec.get("continuation_target_seq")
        )
        to_end = own_row is not None and own_row.get("continuation_target_seq") is None
        tsr_seq = (item or {}).get("item_seq")
        next_seq = _next_incomplete_item_seq(tsr_doc_id)
        reached = next_seq is None or (
            not to_end and (
                stored_target is None or tsr_seq is None or int(stored_target) <= int(tsr_seq)
            )
        )
        if reached:
            if own_row is not None:
                db_paused.delete_system_stop(group_id, own_row.get("stop_run_id"))
            if log_end:
                try:
                    from flowgate.flow.workflow.pipeline import event_logger

                    if tsr_doc.get("id") is not None:
                        event_logger.log_continuous_work_ended(
                            project_id=doc.get("project_id"),
                            actor_user_id=token_rec.get("issued_to") or "system",
                            document_id=tsr_doc.get("id"),
                            doc_id=tsr_doc_id,
                            group_id=group_id,
                            target_seq=token_rec.get("continuation_target_seq"),
                        )
                except Exception:
                    logger.warning("continuous_work_ended signal failed for %s (ignored)",
                                   tsr_doc_id, exc_info=True)
            return {"action": "ended", "tsr_doc_id": tsr_doc_id, "target_seq": stored_target}
        if own_row is None:
            # The hop worker that handed the chain to the gate has not finalized yet; its
            # finalization parks the row and calls back here (finalize._auto_resume_test_gate_chain).
            return {"action": "deferred", "tsr_doc_id": tsr_doc_id, "next_seq": next_seq}

        resumed = _resume_parked_chain(doc, run, own_row, api_base_url=api_base_url,
                                       locale=locale, token_rec=token_rec, action="resumed")
        return {**resumed, "next_seq": next_seq, "tsr_doc_id": tsr_doc_id}
    except Exception:
        logger.warning("test-gate continuation failed for %s (ignored)",
                       (doc or {}).get("doc_id"), exc_info=True)
        return {"action": "error"}


def _resume_parked_chain(doc: dict, run: Optional[dict], own_row: dict, *,
                         api_base_url: Optional[str], locale: Optional[str],
                         token_rec: dict, action: str) -> dict:
    """The ordinary resume_chain of the row the test gate parked."""
    from fastapi import HTTPException as _HTTPException

    from flowgate.ai.invoke import service as ai_invoke_service

    group_id = doc.get("group_id")
    try:
        resumed = ai_invoke_service.resume_chain(
            group_id=group_id,
            user_id=own_row.get("paused_by"),
            api_base_url=api_base_url or _chain_api_base(run, doc),
            locale=locale or token_rec.get("continuation_locale") or "ko",
        )
    except _HTTPException as exc:
        detail = exc.detail if isinstance(exc.detail, dict) else {"message": str(exc.detail)}
        logger.info("test-gate resume deferred for %s: %s", group_id, detail)
        return {"action": "resume_deferred", "detail": detail}
    return {"action": action, "run_id": resumed.get("run_id")}


def _awaits_result_entry(doc: dict, latest: dict) -> bool:
    """A server run's record whose only open required Cases are entered ones.

    The record must come from the server run (an entry that left Cases NOT_RUN is a human's
    answer, not a reason to ask again), it must be valid for the current source, and every
    required Case that is not PASS must be a NOT_RUN Case the result-entry token records.
    """
    if latest.get("contract_version") != test_spec_service.CONTRACT_SPEC:
        return False
    if latest.get("overall") != "NOT_RUN":
        return False
    meta = test_spec_service.load_result_meta(latest.get("result_meta"))
    if not meta.get("execution_run_id"):
        return False
    live = meta.get("live_verdict") or {}
    if live and live.get("state") != "valid":
        return False
    cases = test_spec_service.parse_spec(_read_doc_content_or_empty(doc))["cases"]
    entry = {test_spec_service.case_id_key(case_id) for case_id in result_entry_case_ids(cases)}
    rows = [test_spec_service.stored_case_to_row(row)
            for row in db_test_runs.list_cases(latest["run_id"])]
    open_rows = [row for row in rows if row.get("required") and row.get("status") != "PASS"]
    return bool(open_rows) and all(
        row.get("status") == "NOT_RUN" and row.get("case_id")
        and test_spec_service.case_id_key(row["case_id"]) in entry
        for row in open_rows
    )


def hand_chain_to_server_run(
    doc_ref: str,
    *,
    issued_to: str,
    api_base_url: Optional[str],
    locale: Optional[str],
    continuation_target_seq: Optional[int],
    continuation_review_mode: bool = False,
    continuation_instruction_mode: Optional[str] = None,
    continuation_auto_approve_item_seqs: Optional[list] = None,
    ai_run_id: Optional[str] = None,
) -> Optional[dict]:
    """a chain whose next head is a TSR waits on the server run.

    The TS approval queued the run, so there is nothing for a worker to do while it runs:
    no hop starts and no hand-off token goes to anyone. The chain is bound to the run here
    instead -- its context goes into the run (the recorded result carries it) and a consumed
    continuation token records the chain's identity for the gate's chain approval and
    resume (``_continuation_token_for_doc``). The caller parks the chain on the test gate;
    the run's finalization resumes it on PASS, routes FAIL to failure-origin review and
    stops for a human otherwise.

    Returns None when the head is not such a TSR or there is no server run to wait on
    (none in progress and none that already passed): the ordinary hop starts then.
    """
    from flowgate.flow.workflow.repository import workflow_sequences as db_wfseq
    from flowgate.ai.invoke import spec_execution as spec_execution_service

    seq = db_wfseq.get_sequence_for_member_doc(doc_ref)
    head = db_wfseq.get_effective_head(seq["id"]) if seq is not None else None
    if head is None or (head.get("type") or "").upper() != "TSR":
        return None
    if head.get("result_doc_review_status") == "approved":
        return None
    ts_doc_id = db_wfseq.get_predecessor_result_doc_id(seq["id"], head.get("id"))
    ts_doc = db_docs.get_by_id(ts_doc_id) if ts_doc_id else None
    if (ts_doc is None or (ts_doc.get("type_code") or "").upper() != "TS"
            or ts_doc.get("doc_review_status") != "approved"
            or ts_contract_version(ts_doc) != test_spec_service.CONTRACT_SPEC):
        return None
    chain_context = {"api_base_url": api_base_url, "locale": locale}
    # The run records and finalizes its result under its run lock, reading the chain context
    # there. Binding under the same lock means a result either ended before the chain was
    # bound (attach_chain then sees an ended run) or meets the consumed token -- a FAIL the
    # chain rode always reaches failure-origin review, never a human by default.
    running = db_test_runs.get_running_by_doc(ts_doc_id)
    running_id = (running or {}).get("run_id")
    with _get_run_lock(running_id) if running_id else contextlib.nullcontext():
        attached = spec_execution_service.attach_chain(ts_doc, chain_context, run_id=running_id)
        if attached is None:
            return None
        issue = token_service.issue(
            project=ts_doc.get("project_id") or "",
            group_id=ts_doc.get("group_id"),
            action_scope="test_run",
            doc_ref=ts_doc_id,
            issued_to=issued_to,
            continuation_target_seq=continuation_target_seq,
            continuation_review_mode=bool(continuation_review_mode),
            continuation_instruction_mode=continuation_instruction_mode,
            continuation_locale=locale,
            ai_run_id=ai_run_id,
            continuation_auto_approve_item_seqs=continuation_auto_approve_item_seqs,
        )
        token_service.consume(issue["token_id"], ts_doc.get("project_id") or "", ts_doc_id)
    current = db_test_runs.get_run(attached["run_id"]) or {}
    finished = bool(attached.get("finished")) or current.get("status") not in ("running", "cancelling")
    tsr = _active_tsr_for_ts(ts_doc)
    if finished and tsr is not None:
        # The run ended before the chain's identity existed, so its PASS (if any) could not
        # approve the report for the chain. Do it now; a gate that did not pass stays shut.
        _maybe_chain_auto_approve_tsr(ts_doc, tsr["doc_id"])
    return {"ts_doc_id": ts_doc_id, "run_id": attached["run_id"], "finished": finished,
            "tsr_doc_id": (tsr or {}).get("doc_id"), "token_id": issue["token_id"]}



def continue_attached_chain(doc: dict, tsr_doc_id: Optional[str], *,
                            api_base_url: Optional[str] = None,
                            locale: Optional[str] = None) -> dict:
    """a chain handed to a server run that had already passed the gate.

    The run finished before any chain token existed, so its PASS could not approve the
    report for the chain. Now that the token is consumed, do what the PASS would have
    done: the chain approval of the TSR, then the ordinary continuation decision.
    """
    if tsr_doc_id:
        _maybe_chain_auto_approve_tsr(doc, tsr_doc_id)
    return continue_chain_after_test_gate(doc, None, api_base_url=api_base_url, locale=locale)


def resume_test_gate_chain_for_hop(doc_id: Optional[str], *, api_base_url: Optional[str],
                                   locale: Optional[str]) -> dict:
    """Finalization-side entry: the hop that handed a TS to the test gate has ended."""
    doc = db_docs.get_by_id(doc_id) if doc_id else None
    return continue_chain_after_test_gate(
        doc, None, api_base_url=api_base_url, locale=locale, log_end=False
    )


def scenario_report(ts_doc_id: Optional[str], rows: list[dict], run: Optional[dict]) -> dict:
    """F81: what the report shows -- the recorded case results tallied, and the AI's comment.

    ``rows`` are result rows (``stored_case_to_row`` / ``map_results``). Nothing is read from
    the report document's text. ``evidence`` counts stay zero until attachments carry the
    ``test_evidence`` tag.
    """
    from flowgate.delivery.verify.runs import remark as test_remark_service
    if ts_doc_id:
        from flowgate.delivery.verify.runs.card_changes import current_rows
        current_doc = db_docs.get_by_id(ts_doc_id)
        latest = db_test_runs.latest_spec_run(ts_doc_id)
        if current_doc and latest:
            run = latest
            rows = current_rows(current_doc, latest, db_test_runs.list_cases(latest["run_id"]))

    try:
        remarks = test_remark_service.counts_by_case(ts_doc_id) if ts_doc_id else {}
    except Exception:  # noqa: BLE001 -- display-only
        remarks = {}
    from flowgate.delivery.verify.runs import evidence as test_evidence_service
    evidence_doc = db_docs.get_by_id(ts_doc_id) if ts_doc_id else None
    evidence = test_spec_service.evidence_counts(
        item["test_evidence"] for item in test_evidence_service.tagged(evidence_doc)
        if item["test_evidence"]["attempt"] == test_evidence_service.attempt_for(
            ts_doc_id, item["test_evidence"]["case_id"])
    ) if evidence_doc and evidence_doc.get("group_id") else {}
    cases = []
    for row in rows:
        key = test_spec_service.case_id_key(row.get("case_id") or "")
        tally = remarks.get(key) or {}
        cases.append({
            "case_id": row.get("case_id"),
            "title": row.get("title") or "",
            "check": row.get("check"),
            "checker": row.get("checker"),
            "result": test_spec_service.case_result_of(row.get("status")),
            "result_by": row.get("result_by"),
            "result_at": row.get("checked_at") or None,
            "skip_reason": row.get("skip_reason") or "",
            "open_remarks": int(tally.get("open") or 0),
            "resolved_remarks": int(tally.get("resolved") or 0),
            "evidence": evidence.get(key) or {"input": 0, "log": 0, "output": 0, "total": 0},
        })
    meta = test_spec_service.load_result_meta((run or {}).get("result_meta"))
    return {
        "run_id": (run or {}).get("run_id"),
        "counts": test_spec_service.case_result_counts(rows),
        "overall_comment": meta.get("overall_comment") or None,
        "cases": cases,
    }


def describe_test_document(doc: dict) -> dict:
    """Structured view model for the TS/TSR document body (UI).

    TS: the contract, the parsed specification (with validation errors) and the newest
    result record. TSR: the result record the report was assembled from. A legacy document
    answers ``contract_version: 1`` and the client keeps rendering its Markdown body.
    """
    type_code = (doc.get("type_code") or "").upper()
    if type_code == "TS":
        content = _read_doc_content_or_empty(doc)
        contract = test_spec_service.detect_contract_version(content)
        out: dict = {"kind": "TS", "doc_id": doc["doc_id"], "contract_version": contract,
                     "doc_title": doc.get("title") or "",
                     "intro": test_spec_service.brief_parts(content)[1]}
        if contract == test_spec_service.CONTRACT_SPEC:
            from flowgate.ai.invoke.spec_execution import display_availability
            out.update(display_availability(doc))
            parsed = test_spec_service.parse_spec(content)
            latest = db_test_runs.latest_spec_run(doc["doc_id"])
            out.update({
                "title": parsed["title"],
                "intro": test_spec_service.spec_intro(content),
                "cases": parsed["cases"],
                "errors": parsed["errors"],
                "latest_result": shape_run(latest, include_cases=True) if latest else None,
                "doc_review_status": doc.get("doc_review_status"),
            })
            # The report this TS feeds: once it is approved, new results are refused
            # (record_spec_results → tsr_already_approved), so the screen must know too.
            try:
                active_tsr = _active_tsr_for_ts(doc)
            except Exception:  # noqa: BLE001 — display-only
                active_tsr = None
            out["tsr_doc_id"] = (active_tsr or {}).get("doc_id")
            out["tsr_review_status"] = (active_tsr or {}).get("doc_review_status")
            history = db_test_runs.list_by_doc(doc["doc_id"])
            out["run_history"] = [shape_run(item) for item in history
                                  if item.get("contract_version") == test_spec_service.CONTRACT_SPEC][:30]
            # the newest server run's own outcome for the action bar's
            # state -- a prepare refusal or a cancel leaves no result record behind.
            out["last_execution"] = next(
                (shaped for shaped in out["run_history"] if shaped.get("run_kind") == "spec_execution"),
                None,
            )
            # the Cases [enter results] offers; the rest are run.
            out["result_entry_case_ids"] = result_entry_case_ids(parsed["cases"])
            running = db_test_runs.get_running_by_doc(doc["doc_id"])
            # with its Cases, so a Case the live run already reported shows its result.
            out["active_run"] = (shape_run(running, include_cases=True) if running and
                                 running.get("contract_version") == test_spec_service.CONTRACT_SPEC
                                 else None)
            out["run_phase"] = (out["active_run"] or {}).get("phase")
            # PENDING is a display state -- the Cases the live run has not reported.
            out["pending_case_ids"] = []
            if out["active_run"] is not None:
                reported = {test_spec_service.case_id_key(case_id) for case_id in
                            out["active_run"].get("reported_case_ids") or []}
                out["pending_case_ids"] = [
                    case_id for case_id in out["active_run"].get("selected_case_ids") or []
                    if test_spec_service.case_id_key(case_id) not in reported
                ]
            from flowgate.delivery.verify.runs import basis as test_basis_service
            # what each Case can run is the locator's answer, Basis or not.
            out["case_capabilities"] = {
                case["case_id"]: test_basis_service.locator(case)["capability"]
                for case in parsed["cases"]
            }
            # F81: the seconds each code case may run -- its own limit, else (a case saved
            # before the limit moved onto the case) its card's earlier value.
            code_cases = [case for case in parsed["cases"] if case.get("execution_mode") == "automated"]
            fallback = None
            if any(case.get("timeout_sec") in (None, "") for case in code_cases):
                try:
                    fallback = automatic_case_timeout(doc)
                except Exception:  # noqa: BLE001 -- a display path; the default applies
                    fallback = None
            out["case_timeouts"] = {
                case["case_id"]: test_spec_service.case_timeout(case, fallback)
                for case in code_cases
            }
            # a display path. The Basis shown is the one the newest
            # result of this revision was made on; it is judged against the memo of the last
            # measurement only -- this request never hashes the source. No fitting memo is
            # "unchecked" (basis_valid null), not stale.
            revision = doc.get("revision_no") or 0
            reference = db_test_runs.latest_spec_run(doc["doc_id"], revision)
            if reference is not None:
                basis = test_spec_service.load_result_meta(reference.get("result_meta")).get(
                    "test_basis")
                state = test_basis_service.run_live_state(doc, basis, parsed["cases"], memo=True)
                judged = test_basis_service.judge(basis, state)
                if state["live"] is not None:
                    effective_run = db_test_runs.latest_spec_result(
                        doc["doc_id"], revision, state["live"]["basis_id"])
                elif state["no_worktree"]:
                    effective_run = db_test_runs.latest_spec_result(doc["doc_id"], revision, None)
                elif state["state"] == test_basis_service.UNCHECKED:
                    effective_run = reference  # provisional: shown, not judged (basis_valid null)
                else:
                    effective_run = None
                out["test_basis"] = basis
                out["basis_valid"] = (None if judged["state"] == test_basis_service.UNCHECKED
                                      else judged["state"] == test_basis_service.VALID)
                out["basis_verdict"] = {"state": judged["state"], "reasons": judged["reasons"],
                                        "live_basis_id": (state["live"] or {}).get("basis_id")}
                out["basis_source"] = test_basis_service.source_summary(basis)
                out["effective_run_id"] = (effective_run or {}).get("run_id")
                out["stale_previous_result"] = (
                    shape_run(reference, include_cases=True)
                    if effective_run is None or effective_run["run_id"] != reference["run_id"]
                    else None
                )
                effective_rows = (
                    [test_spec_service.stored_case_to_row(row)
                     for row in db_test_runs.list_cases(effective_run["run_id"])]
                    if effective_run else test_spec_service.map_results(parsed["cases"], [])["cases"]
                )
                out["effective_result"] = {
                    "summary": test_spec_service.compute_overall(effective_rows),
                    "cases": effective_rows,
                }
                automated = [case for case in parsed["cases"]
                             if case.get("execution_mode") == "automated"]
                completed = sum(1 for row in effective_rows if row.get("case_id") in
                                {case["case_id"] for case in automated}
                                and row.get("result_origin") != "missing")
                out["progress"] = {"automated_total": len(automated),
                                   "automated_completed": completed}
            # F81: the scenario list's own numbers (the valid result, else nothing run yet).
            shown_run = (db_test_runs.get_run(out["effective_run_id"])
                         if out.get("effective_run_id") else None)
            out["scenario_report"] = scenario_report(
                doc["doc_id"],
                (out.get("effective_result") or {}).get("cases")
                or test_spec_service.map_results(parsed["cases"], [])["cases"],
                shown_run,
            )
        return out
    if type_code == "TSR":
        run = db_test_runs.latest_by_tsr_doc(doc["doc_id"])
        contract = (run or {}).get("contract_version") or test_spec_service.CONTRACT_LEGACY
        out = {"kind": "TSR", "doc_id": doc["doc_id"], "contract_version": contract,
               "target_ts": doc.get("target_id")}
        if contract == test_spec_service.CONTRACT_SPEC and run is not None:
            out["report"] = shape_run(run, include_cases=True)
            out["gate"] = tsr_gate_state(doc, memo=True)
            out["doc_review_status"] = doc.get("doc_review_status")
            target = db_docs.get_by_id(doc.get("target_id")) if doc.get("target_id") else None
            if target:
                ts_view = describe_test_document(target)
                for key in ("test_basis", "basis_valid", "basis_verdict", "basis_source",
                            "effective_result",
                            "stale_previous_result", "run_history", "active_run", "progress",
                            "pending_case_ids", "last_execution", "run_available", "run_block_reason",
                            "run_phase"):
                    out[key] = ts_view.get(key)
                # the TSR body offers [run again] only while its TS may run.
                out["ts_review_status"] = ts_view.get("doc_review_status")
                from flowgate.delivery.verify.runs import basis as test_basis_service
                out["source_identity"] = (test_basis_service.source_identity(ts_view["test_basis"])
                                          if ts_view.get("test_basis") else None)
                out["test_asset_identity"] = (ts_view.get("test_basis") or {}).get("test_assets")
                # F81: the report is the scenario list of its TS (same data as the TS view).
                out["scenario_report"] = ts_view.get("scenario_report")
            if out.get("scenario_report") is None:
                out["scenario_report"] = scenario_report(
                    doc.get("target_id"),
                    [test_spec_service.stored_case_to_row(row)
                     for row in db_test_runs.list_cases(run["run_id"])],
                    run,
                )
        return out
    return {"kind": type_code, "doc_id": doc.get("doc_id"), "contract_version": None}


def execute_run(run: dict) -> None:
    # Safety net: the inner executor finalizes the run row on every
    # *expected* path (setup_failed / passed / failed), but an unexpected exception anywhere
    # in it — or in port allocation / scratch setup before its try-block — would otherwise leave
    # the row at status="running". The live worker cannot reap that (only startup's
    # mark_orphaned_running clears it), so the doc would be pinned by run_in_progress and every
    # future re-run would 409 — the exact "re-run impossible" symptom this group fixes. Guarantee
    # the row is terminalized, then re-raise so the worker loop still logs the failure as before.
    try:
        if run.get("contract_version") == test_spec_service.CONTRACT_SPEC:
            from flowgate.ai.invoke import spec_execution as spec_execution_service
            spec_execution_service.execute(run)
        else:
            _execute_run_inner(run)
    except Exception:
        try:
            current = db_test_runs.get_run(run["run_id"])
            if current and current.get("status") == "running":
                db_test_runs.finish_run(
                    run_id=run["run_id"], status="failed", error="internal_error"
                )
                doc = db_docs.get_by_id(run["doc_id"])
                if doc is not None:
                    _emit_finished(doc, db_test_runs.get_run(run["run_id"]) or run, None)
        except Exception:
            logger.warning(
                "execute_run safety-net finalize failed for %s",
                run.get("run_id"),
                exc_info=True,
            )
        raise


def _finalize_cancelled(run_id: str, doc: Optional[dict]) -> bool:
    """CAS 'cancelling'→'cancelled' and emit the shared completion event.

    Caller must hold ``_get_run_lock(run_id)``. Idempotent: a second call (e.g. the
    early-bail check racing the cancel route's own "not yet picked up" finalize) finds
    the row already 'cancelled' and the CAS is a no-op.
    """
    db_test_runs.cas_cancelling_to_cancelled(run_id, error="cancelled_by_user")
    finished = db_test_runs.get_run(run_id)
    if doc is not None and finished is not None:
        _emit_finished(doc, finished, None)
    return True


def _bail_if_cancelled(run_id: str, doc: Optional[dict], active: _ActiveRun) -> bool:
    """Early-exit hook for the checkpoints before any process has been spawned yet.

    A cancel arriving before/while the worker is still resolving doc/src_root (i.e.
    before _register_active_run's own registration-vs-cancel race matters) sets
    active.cancel_event under request_cancel's run lock, which already moved the DB
    row to 'cancelling' — this only needs to finish the CAS to 'cancelled'.
    """
    if not active.cancel_event.is_set():
        return False
    with _get_run_lock(run_id):
        _finalize_cancelled(run_id, doc)
    return True


def _execute_run_inner(run: dict) -> None:
    run_id = run["run_id"]
    active = _register_active_run(run_id)
    try:
        doc = db_docs.get_by_id(run["doc_id"])
        if doc is None:
            db_test_runs.finish_run(
                run_id=run_id, status="failed", error="doc_not_found"
            )
            return

        if _bail_if_cancelled(run_id, doc, active):
            return

        # : resolve the group's worktree (work branch), not base(main).
        # group_id is the switch in resolve_project_src_root that selects the git
        # worktree via git_service.effective_src_root; without it a git-integrated
        # group runs its test commands in base(main), so TS cases that reference
        # files created on the work branch fail with a fast exit-1 (file-not-found)
        # even though CRUD/document views (which do pass group_id) show them present.
        root = storage_paths.resolve_project_src_root(
            doc.get("project_id"),
            doc.get("branch") or "main",
            group_id=doc.get("group_id"),
        )
        if root is None or not root.is_dir():
            logger.warning(
                "test-run %s: src_root missing (project_id=%s resolved=%s)",
                run_id,
                doc.get("project_id"),
                root,
            )
            db_test_runs.finish_run(
                run_id=run_id,
                status="failed",
                error="src_root_missing",
            )
            _emit_finished(doc, db_test_runs.get_run(run_id) or run, None)
            return

        _record_source_root(doc, run, root)

        if _bail_if_cancelled(run_id, doc, active):
            return

        port = _allocate_port()
        scratch = _scratch_dir(doc, run_id)
        scratch.mkdir(parents=True, exist_ok=True)
        db_test_runs.set_run_port(run_id, port)
        run = db_test_runs.get_run(run_id) or {**run, "port": port}

        all_items = db_test_runs.list_cases(run_id)
        setup_steps = [item for item in all_items if (item.get("kind") or "case") in {"setup", "service", "wait"}]
        cases = [item for item in all_items if (item.get("kind") or "case") == "case"]
        teardown_steps = [item for item in all_items if (item.get("kind") or "case") == "teardown"]
        run_started = time.monotonic()
        services: list[dict] = []
        env = _execution_env(port, scratch)
        setup_failed = False
        setup_error = None

        try:
            setup_failed, setup_error = _execute_setup(
                doc, run, setup_steps, root, port, scratch, env, services, run_started, active
            )

            if not setup_failed:
                for idx, case in enumerate(cases, start=1):
                    if active.cancel_event.is_set():
                        # contract: remaining cases are not executed — leave them NULL,
                        # not timeout (that would be a false statistic reading "ran but overran").
                        break
                    if time.monotonic() - run_started > RUN_TIMEOUT_SEC:
                        db_test_runs.mark_case_finished(
                            case_id=case["id"],
                            result="timeout",
                            exit_code=None,
                            duration_ms=0,
                            output_tail="[run timeout: not executed]",
                        )
                        refreshed = {
                            **case,
                            "result": "timeout",
                            "exit_code": None,
                            "duration_ms": 0,
                        }
                        _emit_case_finished(doc, run, refreshed, idx, len(cases))
                        continue
                    _execute_case(doc, run, case, idx, len(cases), root, port, scratch, env, active)

            _execute_teardown(doc, run, teardown_steps, root, port, scratch, env, run_started, active)
        finally:
            _finalize_services(services, active)
            _remove_scratch(scratch)

        with _get_run_lock(run_id):
            if active.cancel_event.is_set():
                _finalize_cancelled(run_id, doc)
                cancelled = True
            else:
                cancelled = False
                final_cases = [
                    item
                    for item in db_test_runs.list_cases(run_id)
                    if (item.get("kind") or "case") == "case"
                ]
                if setup_failed:
                    db_test_runs.finish_run(
                        run_id=run_id,
                        status="failed",
                        case_passed=0,
                        case_failed=0,
                        error=setup_error or "setup_failed",
                    )
                    status = "failed"
                    tsr_doc_id = None
                    report_error = None
                else:
                    passed = sum(1 for case in final_cases if case.get("result") == "pass")
                    failed = sum(1 for case in final_cases if case.get("result") in {"fail", "timeout"})
                    status = "passed" if failed == 0 else "failed"
                    tsr_doc_id = None
                    report_error = None
                    if status == "passed" and not process_service.is_group_disposed(doc.get("group_id")):
                        try:
                            all_final_items = db_test_runs.list_cases(run_id)
                            finished_for_tsr = db_test_runs.get_run(run_id) or run
                            tsr_doc_id = assemble_tsr(
                                doc,
                                finished_for_tsr,
                                all_final_items,
                                locale=finished_for_tsr.get("locale") or "ko",
                            )
                        except Exception as exc:
                            # a passed run with no report is not a success — record it as a
                            # distinct terminal error rather than leaving a green run whose TSR never existed.
                            logger.warning("TSR assembly failed for %s: %s", run_id, exc, exc_info=True)
                            status = "failed"
                            report_error = "report_assembly_failed"
                        # reflect this passed run's setup/case commands into the project's
                        # verified test-command registry (L §2-4). Must never affect the run verdict (L §5) — the
                        # reflect call swallows its own errors; this guard mirrors the TSR disposed/passed gate.
                        # Still reflected on report_assembly_failed by intent: every case passed, so the commands
                        # are verified — only the report write failed, which says nothing about the commands.
                        try:
                            passed_items = db_test_runs.list_cases(run_id)
                            test_command_service.reflect_from_passed_run(doc, passed_items)
                            # also reflect this run's setup/run command into the GLOBAL engine
                            # recipe (auto-learn, L §2-4). Self-isolating like the 0152 reflect — never affects verdict.
                            engine_recipe_service.reflect_from_passed_run(
                                doc, db_test_runs.get_run(run_id) or run, passed_items
                            )
                        except Exception as exc:
                            logger.warning(
                                "test-command reflect failed for %s: %s", run_id, exc, exc_info=True
                            )

                    db_test_runs.finish_run(
                        run_id=run_id,
                        status=status,
                        case_passed=passed,
                        case_failed=failed,
                        tsr_doc_id=tsr_doc_id,
                        error=report_error,
                    )
            finished_run = db_test_runs.get_run(run_id) or run

        if cancelled:
            # risks 1/4/5: cancelled runs must never reach TSR assembly,
            # auto-recovery, or the chain-failure alarm — reuse the existing
            # test_run_finished/group_view_refresh broadcast only.
            _emit_finished(doc, finished_run, None)
            return

        _emit_finished(doc, finished_run, tsr_doc_id)
        if setup_failed:
            _handle_setup_stage_failure(
                doc, finished_run, db_test_runs.list_cases(run_id)
            )
            continue_chain_after_test_gate(doc, finished_run)
            return

        if report_error is not None:
            # terminal, so it must NOT enter the 0157 recovery loop below — every
            # case passed, so there is no INFRA fault to repair and re-firing green tests cannot
            # produce the missing report. Surface it once and stop.
            _maybe_notify_chain_failure(doc, finished_run)
        elif status == "failed":
            _handle_terminal_case_failure(
                doc, finished_run, db_test_runs.list_cases(run_id)
            )
        # the run row is terminal now, so the chain can be told the gate outcome
        # (resume the next head on PASS past a TSR target; stay stopped otherwise).
        continue_chain_after_test_gate(doc, finished_run)
    finally:
        _unregister_active_run(run_id)


def count_code_rework_cycles(doc_id: Optional[str]) -> int:
    """History-derived consecutive PRODUCT_DEFECT count since the latest PASS."""
    if not doc_id:
        return 0
    count = 0
    for candidate in db_test_runs.list_by_doc(doc_id):
        if candidate.get("status") == "passed":
            break
        if candidate.get("failure_origin") == "product_defect":
            count += 1
    return count


def resume_failure_origin_branch(doc: dict, run: dict) -> dict:
    """Continue the exact classified failed run; safe to replay after restart."""
    classification = run.get("failure_origin")
    if run.get("doc_id") != doc.get("doc_id") or not classification:
        return {"continued": False, "hold_reason": "failure_origin_target_mismatch"}
    if classification == "hold":
        db_test_runs.set_failure_origin_hold(run["run_id"], "failure_origin_hold")
        return {"continued": False, "hold_reason": "failure_origin_hold", "run_id": run["run_id"]}
    if classification == "product_defect" and count_code_rework_cycles(doc["doc_id"]) >= MAX_CODE_REWORK_CYCLES:
        db_test_runs.set_failure_origin_hold(run["run_id"], "test_code_rework_exhausted")
        return {"continued": False, "hold_reason": "test_code_rework_exhausted", "run_id": run["run_id"]}
    reason = (
        "test_run_product_defect_rework"
        if classification == "product_defect"
        else "test_run_test_defect_rework"
    )
    from flowgate.delivery.report.review import failure_origin_review as failure_origin_review_service

    rework_instruction = failure_origin_review_service.build_rework_instruction(
        classification=classification, doc=doc, run=run,
        items=db_test_runs.list_cases(run["run_id"]),
    )
    reopened = _auto_reopen_failed_scenario(doc, run, reason, rework_instruction=rework_instruction)
    if not reopened.get("auto_reopened") and reopened.get("auto_reopen_skipped") != "duplicate_completion":
        db_test_runs.set_failure_origin_hold(
            run["run_id"], "failure_origin_reopen_conflict:"
            + str(reopened.get("auto_reopen_skipped") or "unknown")
        )
        return {"continued": False, "hold_reason": "failure_origin_reopen_conflict", **reopened}
    return {"continued": True, "rework_kind": classification, **reopened}


def _handle_terminal_case_failure(doc: dict, run: dict, items: list[dict]) -> dict | None:
    """Classification precedes reopen for continuous CODE failures."""
    failure_kind = engine_recipe_service.classify_failure(run, items)
    recovery = engine_recipe_service.handle_run_failure(doc, run, items)
    auto_reopen = None
    if failure_kind == engine_recipe_service.CODE:
        if recovery == engine_recipe_service.CODE:
            db_test_runs.set_failure_origin_pending(run["run_id"])
            try:
                from flowgate.delivery.report.review import failure_origin_review as failure_origin_review_service
                failure_origin_review_service.dispatch_failure_origin_review(
                    doc=doc, run=run, issued_to=run.get("runner_id") or doc.get("owner_id") or "system",
                    api_base_url="/flowgate/api/v1",
                )
            except Exception:
                logger.warning("failure-origin invocation issuance failed for %s", run.get("run_id"), exc_info=True)
                db_test_runs.set_failure_origin_hold(run["run_id"], "failure_origin_invoke_error")
            return {"classification_pending": True, "run_id": run["run_id"]}
        if recovery == "skip":
            auto_reopen = _auto_reopen_failed_scenario(doc, run, "test_run_code_failure")
        elif recovery == "error":
            db_test_runs.set_failure_origin_hold(run["run_id"], "failure_origin_recovery_error")
            _maybe_notify_chain_failure(
                doc, {**run, "error": "failure_origin_recovery_error"},
                auto_reopen={"auto_reopened": False, "hold_reason": "failure_origin_recovery_error"},
            )
            return {"hold_reason": "failure_origin_recovery_error", "run_id": run["run_id"]}
    if recovery not in ("repair", "escalated"):
        _maybe_notify_chain_failure(doc, run, auto_reopen=auto_reopen)
    return auto_reopen


def _handle_setup_stage_failure(doc: dict, run: dict, items: list[dict]) -> dict | None:
    """Route a setup-stage abort — the run never reached a single test case.

    treats this as the canonical INFRA case, and for an unmanned chain
    that is still right: the recovery loop re-fires it up to the cap and owns the signal, so
    nothing is rewound while it is working (completion criterion 3).

    What that left uncovered is every manual run, and it is the only failure the reporter ever
    reproduced: 15 consecutive runs of test.test.0042.0006-TS on the preview server ended with
    error='setup_failed', case_passed=0, case_failed=0. handle_run_failure returns "skip" for a
    manual run, so nothing at all happened — the test-scenario instruction stayed approved, the strip
    stayed parked on the empty test-report slot and the action bar stayed empty. But the setup
    commands are authored in the TS document itself (its setup section), so a setup step that
    exits non-zero is a defect in the test scenario — exactly the document the user has to edit
    and re-approve. It gets the same rewind as a RED. the earlier implementation had put this branch out of
    scope; that exclusion is what made the feature invisible in practice.
    """
    recovery = engine_recipe_service.handle_run_failure(doc, run, items)
    if recovery in ("repair", "escalated"):
        return None                                # unmanned repair loop owns this failure
    auto_reopen = _auto_reopen_failed_scenario(doc, run, "test_run_setup_failure")
    # Gap A: surface the silent stop (best-effort).
    _maybe_notify_chain_failure(doc, run, auto_reopen=auto_reopen)
    return auto_reopen


def _auto_reopen_failed_scenario(
    doc: dict, run: dict, reason: str, rework_instruction: Optional[str] = None
) -> dict:
    """Send one failed test-scenario instruction back to its pre-approval state through the shared Time Machine."""
    try:
        from flowgate.flow.workflow.decision import rework as workflow_rework_service
        from flowgate.workspace.document.core.mutation_policy import system_principal

        auto_reopen = workflow_rework_service.auto_reopen_failed_ts(
            ts_doc_id=doc["doc_id"],
            target_seq=doc.get("seq"),
            actor_user_id=run.get("runner_id") or doc.get("owner_id"),
            reason=reason,
            run_id=run["run_id"],
            mutation_context=system_principal(
                user_id=run.get("runner_id") or "system",
                group_id=doc.get("group_id"),
                run_id=run["run_id"],
            ),
            rework_instruction=rework_instruction,
        )
    except Exception:
        logger.warning(
            "automatic TS reopen failed for run %s (ignored)",
            run.get("run_id"),
            exc_info=True,
        )
        auto_reopen = {
            "auto_reopened": False,
            "target_doc_id": doc.get("doc_id"),
            "target_seq": doc.get("seq"),
            "run_id": run.get("run_id"),
            "auto_reopen_skipped": "auto_reopen_error",
        }
    if not auto_reopen.get("auto_reopened"):
        # A skip is the one outcome that looks exactly like "the feature is not there":
        # the TS stays approved and nothing is emitted. A manual run carries no
        # continuation token, so the reason never reaches the failure feed either —
        # record it here so a silent no-op is always diagnosable from the server log.
        logger.warning(
            "automatic TS reopen skipped for run %s on %s: %s",
            run.get("run_id"),
            doc.get("doc_id"),
            auto_reopen.get("auto_reopen_skipped"),
        )
    else:
        # _emit_finished already broadcast this run's paired group_view_refresh BEFORE the
        # rewind ran, so every open browser has re-read the pre-rewind state: the TS still
        # renders as approved even though the row is now pending_review. That stale screen
        # is the whole visible feature, so the post-commit refresh belongs on BOTH paths —
        # the unmanned chain is watched too, and it never reloads by hand.
        _emit_auto_reopen_refresh(doc, run, auto_reopen)
    return auto_reopen


def _record_source_root(doc: dict, run: dict, root: Path) -> None:
    """Persist the tree this run executes in, before a single command runs.

    the runner resolved a root and then forgot it, so "the tests
    ran in main" could never be confirmed or refuted — a correct worktree run and a
    silent fallback to base were indistinguishable after the fact. Written early so
    a run that dies mid-way still carries its location. Best-effort in both
    directions: bookkeeping must never fail a run, and a failure to record must not
    masquerade as a recorded base run (the column stays NULL → "no record").
    """
    try:
        kind = storage_paths.classify_src_root(
            doc.get("project_id"), doc.get("group_id"), root
        )
        stored = storage_paths.to_storage_relative(root, doc.get("project_id"))
        db_test_runs.set_run_source_root(run["run_id"], stored, kind)
        logger.info(
            "test-run %s: executing in %s (%s)", run["run_id"], stored, kind
        )
    except Exception:
        logger.warning(
            "test-run %s: failed to record source root", run["run_id"], exc_info=True
        )


def _execute_setup(
    doc: dict,
    run: dict,
    steps: list[dict],
    root: Path,
    port: int,
    scratch: Path,
    env: dict[str, str],
    services: list[dict],
    run_started: float,
    active: Optional[_ActiveRun] = None,
) -> tuple[bool, Optional[str]]:
    if not steps:
        return False, None
    stage_started = time.monotonic()
    failed_step = None
    for step in steps:
        if active is not None and active.cancel_event.is_set():
            break
        if time.monotonic() - run_started > RUN_TIMEOUT_SEC:
            _mark_step_timeout(step, "[run timeout during setup]")
            failed_step = step.get("case_no")
            break
        kind = step.get("kind")
        if kind == "setup":
            result = _execute_step_command(
                step, root, port, scratch, env, SETUP_STEP_TIMEOUT_SEC, active
            )
        elif kind == "service":
            result = _start_service_step(step, root, port, scratch, env, services, active)
        elif kind == "wait":
            result = _execute_wait_step(step, port, active)
        else:
            result = "fail"
        if result == "cancelled":
            break
        if result in {"fail", "timeout"}:
            failed_step = step.get("case_no")
            break
    failed_count = len(
        [
            step
            for step in db_test_runs.list_cases(run["run_id"])
            if (step.get("kind") or "") in {"setup", "service", "wait"}
            and step.get("result") in {"fail", "timeout"}
        ]
    )
    _emit_stage_finished(
        doc,
        run,
        "setup",
        ok=failed_step is None,
        total=len(steps),
        failed=failed_count,
        duration_ms=int((time.monotonic() - stage_started) * 1000),
        failed_step=failed_step,
    )
    return failed_step is not None, "setup_failed" if failed_step is not None else None


def _execute_teardown(
    doc: dict,
    run: dict,
    steps: list[dict],
    root: Path,
    port: int,
    scratch: Path,
    env: dict[str, str],
    run_started: float,
    active: Optional[_ActiveRun] = None,
) -> None:
    if not steps:
        return
    stage_started = time.monotonic()
    # teardown still runs best-effort after a cancel (it may undo
    # setup side effects), but a cancelled run gets a short overall budget instead of
    # the normal 600s-per-step timeout — otherwise "cancel immediately" could stay stuck in
    # 'cancelling' for up to 10 minutes.
    cancel_deadline: Optional[float] = None
    for step in steps:
        is_cancelled = active is not None and active.cancel_event.is_set()
        if is_cancelled and cancel_deadline is None:
            cancel_deadline = time.monotonic() + CANCEL_TEARDOWN_BUDGET_SEC
        if cancel_deadline is not None and time.monotonic() > cancel_deadline:
            break
        if time.monotonic() - run_started > RUN_TIMEOUT_SEC:
            _mark_step_timeout(step, "[run timeout during teardown]")
            continue
        step_timeout = CANCEL_TEARDOWN_STEP_TIMEOUT_SEC if is_cancelled else TEARDOWN_STEP_TIMEOUT_SEC
        _execute_step_command(step, root, port, scratch, env, step_timeout, active)
    failed_count = len(
        [
            step
            for step in db_test_runs.list_cases(run["run_id"])
            if (step.get("kind") or "") == "teardown"
            and step.get("result") in {"fail", "timeout"}
        ]
    )
    _emit_stage_finished(
        doc,
        run,
        "teardown",
        ok=failed_count == 0,
        total=len(steps),
        failed=failed_count,
        duration_ms=int((time.monotonic() - stage_started) * 1000),
    )


def _execute_case(
    doc: dict,
    run: dict,
    case: dict,
    idx: int,
    total: int,
    root: Path,
    port: int,
    scratch: Path,
    env: dict[str, str],
    active: Optional[_ActiveRun] = None,
) -> None:
    if active is not None and active.cancel_event.is_set():
        return  # cancelled before this case started — leave it NULL, not a result
    started = time.monotonic()
    try:
        cmd, mask = _resolve_test_command(case["cmd"], port, scratch)
    except UnresolvedVariableError as exc:
        duration_ms = _mark_unknown_variable(case, started, exc)
        _emit_case_finished(doc, run, {**case, "result": "fail", "exit_code": None,
                                       "duration_ms": duration_ms, "actual": None,
                                       "comparison_result": None}, idx, total)
        return
    argv, cwd, env_ref = _test_request(cmd, case["cmd"], mask, port, scratch, root)
    # an assert grades the whole stdout (``stdout_copy``), not the queue's output tail
    stdout_path = scratch / f"stdout-{uuid.uuid4().hex[:12]}.txt" if case.get("assert_mode") else None
    result, exit_code, output, stdout_raw = _run_shell_command(
        cmd,
        root,
        automatic_case_timeout(doc),
        env_ref,
        active,
        request=(argv, cwd),
        stdout_path=stdout_path,
    )
    if active is not None and active.cancel_event.is_set():
        # Cancelled while the command was in flight (checked right after communicate()
        # returns, per the earlier implementation) — the process was already killed; do not record a
        # pass/fail/timeout result for a command that never ran to completion.
        return
    duration_ms = int((time.monotonic() - started) * 1000)
    output_tail = mask(output)[-OUTPUT_TAIL_CHARS:]
    # an assert field replaces the legacy exit-code
    # verdict with the native comparator's — including the exit_code==0 + fail combination
    #. exit_code is None only on timeout; a case that never finished has
    # nothing to grade, so it keeps the legacy "timeout" result with actual/comparison_result
    # left NULL.
    assert_mode = case.get("assert_mode")
    actual = None
    comparison_result = None
    if assert_mode and exit_code is not None:
        actual, comparison_result = _evaluate_case_assertion(assert_mode, exit_code, stdout_raw)
        result = "pass" if comparison_result == "match" else "fail"
        # graded on the raw output; what is stored and emitted is masked like output_tail
        actual = mask(actual) if actual else actual
    db_test_runs.mark_case_finished(
        case_id=case["id"],
        result=result,
        exit_code=exit_code,
        duration_ms=duration_ms,
        output_tail=output_tail,
        actual=actual,
        comparison_result=comparison_result,
    )
    refreshed = {
        **case,
        "result": result,
        "exit_code": exit_code,
        "duration_ms": duration_ms,
        "actual": actual,
        "comparison_result": comparison_result,
    }
    _emit_case_finished(doc, run, refreshed, idx, total)


def _execute_step_command(
    step: dict,
    root: Path,
    port: int,
    scratch: Path,
    env: dict[str, str],
    timeout: int,
    active: Optional[_ActiveRun] = None,
) -> str:
    if active is not None and active.cancel_event.is_set():
        return "cancelled"
    started = time.monotonic()
    try:
        cmd, mask = _resolve_test_command(step["cmd"], port, scratch)
    except UnresolvedVariableError as exc:
        _mark_unknown_variable(step, started, exc)
        return "fail"
    argv, cwd, env_ref = _test_request(cmd, step["cmd"], mask, port, scratch, root)
    result, exit_code, output, _stdout_raw = _run_shell_command(
        cmd,
        root,
        timeout,
        env_ref,
        active,
        request=(argv, cwd),
    )
    if active is not None and active.cancel_event.is_set():
        return "cancelled"
    db_test_runs.mark_case_finished(
        case_id=step["id"],
        result=result,
        exit_code=exit_code,
        duration_ms=int((time.monotonic() - started) * 1000),
        output_tail=mask(output)[-OUTPUT_TAIL_CHARS:],
    )
    return result


def _start_service_step(
    step: dict,
    root: Path,
    port: int,
    scratch: Path,
    env: dict[str, str],
    services: list[dict],
    active: Optional[_ActiveRun] = None,
) -> Optional[str]:
    """A long-running service (F127-6): registered on the command queue (test card line, no time
    limit) and not waited for. It holds one of the line's concurrency like any command, so the run
    needs room for its services plus one command; when the line's concurrency is smaller the step
    fails at once instead of leaving the cases waiting. ``_finalize_services`` cancels it and
    writes its output tail (masked) to the service log."""
    from flowgate.infra.process import command_limits, command_queue, command_requests

    if active is not None and active.cancel_event.is_set():
        return "cancelled"
    started = time.monotonic()
    try:
        cmd, mask = _resolve_test_command(step["cmd"], port, scratch)
    except UnresolvedVariableError as exc:
        _mark_unknown_variable(step, started, exc)
        return "fail"
    log_path = scratch / f"{step['case_no'].lower()}-service.log"
    concurrency = command_limits.limits(command_limits.TEST).concurrency
    need = len(services) + 2                 # the services so far, this one, one case command
    if concurrency < need:
        db_test_runs.mark_case_finished(
            case_id=step["id"],
            result="fail",
            exit_code=None,
            duration_ms=int((time.monotonic() - started) * 1000),
            output_tail=SERVICE_CONCURRENCY_TEXT.format(concurrency=concurrency, need=need),
        )
        return "fail"
    argv, cwd, env_ref = _test_request(cmd, step["cmd"], mask, port, scratch, root)
    try:
        queued = command_queue.enqueue(command_limits.TEST, argv, cwd, env_ref=env_ref, timeout_seconds=0)
    except Exception as exc:
        queued = {"status": "failed", "error_code": str(exc)}
    if queued.get("status") in command_queue.db.TERMINAL:
        reason = command_requests.refusal(queued)
        db_test_runs.mark_case_finished(
            case_id=step["id"],
            result="fail",
            exit_code=None,
            duration_ms=int((time.monotonic() - started) * 1000),
            output_tail=mask(command_requests.refusal_text(reason) if reason else str(queued.get("error_code")))[-OUTPUT_TAIL_CHARS:],
        )
        return "fail"
    handle = command_requests.QueueHandle(queued["run_id"])
    if active is not None:
        # registration-vs-cancel race: a cancel that already fired cancels it at once
        _add_service_proc(active, handle)
    services.append(
        {
            "step": step,
            "proc": handle,
            "log_path": log_path,
            "started": started,
            "mask": mask,
        }
    )
    db_test_runs.update_case_observation(
        case_id=step["id"],
        exit_code=None,
        duration_ms=None,
        output_tail="",
    )
    return None


def _execute_wait_step(step: dict, port: int, active: Optional[_ActiveRun] = None) -> str:
    started = time.monotonic()
    deadline = started + WAIT_TIMEOUT_SEC
    result = "timeout"
    cancelled = False
    while time.monotonic() < deadline:
        if active is not None and active.cancel_event.is_set():
            cancelled = True
            break
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=WAIT_POLL_SEC):
                result = "pass"
                break
        except OSError:
            time.sleep(WAIT_POLL_SEC)
    if cancelled:
        return "cancelled"
    db_test_runs.mark_case_finished(
        case_id=step["id"],
        result=result,
        exit_code=None,
        duration_ms=int((time.monotonic() - started) * 1000),
        output_tail=None if result == "pass" else f"wait timeout: 127.0.0.1:{port}",
    )
    return result


def _mark_step_timeout(step: dict, output_tail: str) -> None:
    db_test_runs.mark_case_finished(
        case_id=step["id"],
        result="timeout",
        exit_code=None,
        duration_ms=0,
        output_tail=output_tail,
    )


def _run_case_command(cmd: str, root: Path) -> tuple[str, Optional[int], str]:
    result, exit_code, output, _stdout_raw = _run_shell_command(cmd, root, CASE_TIMEOUT_SEC, "child")
    return result, exit_code, output


SERVICE_CONCURRENCY_TEXT = ("test card line concurrency {concurrency} < {need} (services + 1 command); "
                            "raise it in Command execution settings")


def _test_request(cmd: str, template: str, mask, port: int, scratch: Path,
                  root: Path) -> tuple[list[str], str, str]:
    """``(argv, cwd, env_ref)`` of a test card shell command. A command carrying registered values
    (``mask``) is resolved again where it starts (``testrun`` env builder), so those values never
    reach the queue row."""
    from flowgate.infra.process import command_requests
    masked = mask is not no_mask
    env_ref = command_requests.env_ref("testrun", port=port, scratch=str(scratch), root=str(root),
                                       command=template if masked else None)
    if masked:
        cwd = process_runner.unc_safe_shell("", root)[1] or os.getcwd()
        return command_requests.indirect_shell_argv(), cwd, env_ref
    argv, cwd = command_requests.shell_request(cmd, root)
    return argv, cwd, env_ref


def _run_shell_command(
    cmd: str,
    root: Path,
    timeout: int,
    env_ref: Optional[str],
    active: Optional[_ActiveRun] = None,
    *,
    request: Optional[tuple[list[str], str]] = None,
    stdout_path: Optional[Path] = None,
) -> tuple[str, Optional[int], str, str]:
    """Run cmd; returns (result, exit_code, combined_output, raw_stdout).

    raw_stdout excludes stderr so assert grading of
    stdout_*/json_* modes never sees a false match/mismatch from interleaved stderr text
    that the legacy combined `output`/`output_tail` intentionally still includes.

    F127-6: registered on the command queue (test card line) and waited for; ``request`` is the
    ``(argv, cwd)`` from ``_test_request`` (else ``cmd`` through the shell). ``combined_output``
    keeps each stream's last 64 KiB; with ``stdout_path`` the command's whole stdout is also written
    there (``stdout_copy``) and ``raw_stdout`` is that whole stdout, as before the queue.
    """
    from flowgate.infra.process import command_limits, command_queue, command_requests
    argv, cwd = request or command_requests.shell_request(cmd, root)
    if stdout_path is not None:
        argv = command_requests.stdout_copy_argv(stdout_path, argv)
    queued = command_queue.enqueue(command_limits.TEST, argv, cwd, env_ref=env_ref, timeout_seconds=timeout)
    handle = command_requests.QueueHandle(queued["run_id"])
    if active is not None:
        # T item 1: if cancel already fired before the request was registered, it is
        # cancelled at once instead of being left queued and untracked.
        _set_current_control(active, handle)
    try:
        result = command_requests.outcome(command_queue.wait(handle.run_id))
    finally:
        if active is not None:
            _clear_current_control(active, handle)
    output = result.stdout_tail + result.stderr_tail
    stdout = result.stdout_tail
    if stdout_path is not None:
        try:
            stdout = _safe_decode(stdout_path.read_bytes())
        except OSError:
            pass                             # never started: the tail (empty) stands
    if result.timed_out:
        return "timeout", None, output, stdout
    if result.refusal is not None:
        return "fail", None, command_requests.refusal_text(result.refusal), ""
    if result.unfinished:
        return "fail", None, output or str(result.error_code or "command_failed"), stdout
    verdict = "pass" if result.exit_code == CASE_EXIT_PASS else "fail"
    return verdict, result.exit_code, output, stdout


def _popen_kwargs(
    root: Path,
    env: Optional[dict[str, str]],
    *,
    include_stdio: bool = True,
) -> dict:
    return process_runner.popen_kwargs(root, env, include_stdio=include_stdio)


def _allocate_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _scratch_dir(doc: dict, run_id: str) -> Path:
    return (
        storage_paths.get_storage_root(doc.get("project_id"), create=True)
        / "test_runs"
        / run_id
    )


def _execution_env(port: int, scratch: Path) -> dict[str, str]:
    """Env every setup/case/teardown command sees.

    FLOWGATE_TEST_OS / FLOWGATE_TEST_SHELL let a TS branch at
    run time instead of guessing the host: the same cmd string is handed to cmd.exe on
    Windows and /bin/sh on POSIX, and until these existed a TS had no way to tell which.
    PYTEST_ADDOPTS disables pytest's cacheprovider for FlowGate-managed runs. The provider
    creates ``pytest-cache-files-*`` beside ``.pytest_cache`` before its atomic rename;
    a killed or contending process can strand those directories in the source worktree.
    FlowGate does not rely on pytest's cross-run cache, so managed runs keep all transient
    state in FLOWGATE_TEST_SCRATCH instead of writing cache scaffolding into source.
    """
    return {
        "FLOWGATE_TEST_PORT": str(port),
        "FLOWGATE_TEST_SCRATCH": str(scratch),
        "FLOWGATE_TEST_OS": test_command_service.current_os(),
        "FLOWGATE_TEST_SHELL": test_command_service.current_shell(),
        "PYTEST_ADDOPTS": "-p no:cacheprovider",
    }


def _replace_placeholders(value: str, port: int, scratch: Path) -> str:
    return value.replace("{PORT}", str(port)).replace("{SCRATCH}", str(scratch))


def _resolve_test_command(value: str, port: int, scratch: Path):
    """(command, mask): placeholders, then ${NAME} substitution with FLOWGATE_SCRATCH as a
    builtin. ``mask`` hides secret values in every stored output (output_tail, actual,
    service log) only when a registered variable was substituted; otherwise it is the
    identity. An unknown variable raises UnresolvedVariableError before anything runs."""
    cmd = _replace_placeholders(value, port, scratch)
    resolved, variable_mask = resolve_for_run(cmd, {"FLOWGATE_SCRATCH": str(scratch)})
    return resolved, output_mask(variable_mask)


def _mark_unknown_variable(step: dict, started: float, exc: UnresolvedVariableError) -> int:
    """End a case/step that never started: the start-failure record with the names."""
    duration_ms = int((time.monotonic() - started) * 1000)
    db_test_runs.mark_case_finished(
        case_id=step["id"],
        result="fail",
        exit_code=None,
        duration_ms=duration_ms,
        output_tail=str(exc)[-OUTPUT_TAIL_CHARS:],
    )
    return duration_ms


def _evaluate_case_assertion(
    assert_mode: str, exit_code: Optional[int], stdout: str
) -> tuple[str, str]:
    """Native comparator for a case's `assert: <mode>:<spec>` field (§2).

    Returns (actual, comparison_result) where comparison_result is the literal
    "match"/"mismatch" — never raises. exit_code/json_equals/json_subset specs are
    already validated at parse time (_validate_assert_field), so the int()/json.loads()
    calls below never actually fail for an admitted run; the fallbacks stay only as a
    defensive backstop.
    """
    mode, _, spec = assert_mode.partition(":")
    mode = mode.strip()
    if mode == "exit_code":
        try:
            expected = int(spec.strip())
        except ValueError:
            return "<invalid assert spec>", "mismatch"
        return str(exit_code), "match" if exit_code == expected else "mismatch"
    if mode == "stdout_equals":
        return _truncate_actual(stdout), "match" if stdout == spec else "mismatch"
    if mode == "stdout_contains":
        return _truncate_actual(stdout), "match" if spec in stdout else "mismatch"
    if mode == "stdout_not_contains":
        return _truncate_actual(stdout), "match" if spec not in stdout else "mismatch"
    if mode == "json_equals":
        path, _, value_raw = spec.partition("=")
        try:
            expected = json.loads(value_raw)
        except ValueError:
            return "<invalid assert spec>", "mismatch"
        try:
            parsed = json.loads(stdout)
        except ValueError:
            return "<non-json output>", "mismatch"
        try:
            actual_value = _resolve_dotted_path(parsed, path)
        except (KeyError, IndexError, TypeError):
            return "<path not found>", "mismatch"
        return _serialize_actual(actual_value), "match" if actual_value == expected else "mismatch"
    if mode == "json_subset":
        try:
            expected = json.loads(spec)
        except ValueError:
            return "<invalid assert spec>", "mismatch"
        try:
            parsed = json.loads(stdout)
        except ValueError:
            return "<non-json output>", "mismatch"
        return _serialize_actual(parsed), "match" if _is_json_subset(expected, parsed) else "mismatch"
    # Unreachable in practice: parse_test_cases._validate_assert_field already rejected
    # any mode outside _ASSERT_MODES before a run could be admitted.
    return "<unknown assert mode>", "mismatch"


def _truncate_actual(value: str) -> str:
    return value[-OUTPUT_TAIL_CHARS:]


def _serialize_actual(value) -> str:
    text = json.dumps(value, ensure_ascii=False) if isinstance(value, (dict, list)) else str(value)
    return text[-OUTPUT_TAIL_CHARS:]


def _resolve_dotted_path(obj, path: str):
    """Navigate a `.`-separated dotted path (numeric segments index into lists)."""
    current = obj
    for segment in path.split("."):
        if isinstance(current, list):
            if not re.fullmatch(r"-?\d+", segment):
                raise KeyError(path)
            current = current[int(segment)]
        elif isinstance(current, dict):
            if segment not in current:
                raise KeyError(path)
            current = current[segment]
        else:
            raise TypeError(path)
    return current


def _is_json_subset(expected, actual) -> bool:
    """True if every key/value in ``expected`` also matches in ``actual`` (recursive)."""
    if isinstance(expected, dict):
        if not isinstance(actual, dict):
            return False
        return all(
            key in actual and _is_json_subset(value, actual[key])
            for key, value in expected.items()
        )
    return expected == actual


def _finalize_services(services: list[dict], active: Optional[_ActiveRun] = None) -> None:
    """F127-6: each service is a queued request; one still running is cancelled and waited for
    (its tree ended), then its output tail is written masked to the service log."""
    from flowgate.infra.process import command_queue
    for service in services:
        handle = service["proc"]
        current = command_queue.db.get(handle.run_id)
        ended = current is not None and current["status"] in command_queue.db.TERMINAL
        duration_ms = int((time.monotonic() - service["started"]) * 1000) if ended else None
        if not ended:
            handle.cancel()
        row = command_queue.wait(handle.run_id) or current or {}
        if active is not None:
            _remove_service_proc(active, handle)
        exit_code = row.get("exit_code") if ended else None
        mask = service.get("mask") or no_mask
        text = mask((row.get("stdout_tail") or "") + (row.get("stderr_tail") or ""))
        log_path = service["log_path"]
        try:
            document_write_ports.write_gate(
                "paths", [log_path], lambda: log_path.write_text(text, encoding="utf-8", errors="replace"))
        except Exception:
            logger.warning("test service log write failed: %s", log_path.name, exc_info=True)
        db_test_runs.update_case_observation(
            case_id=service["step"]["id"],
            exit_code=exit_code,
            duration_ms=duration_ms,
            output_tail=text[-OUTPUT_TAIL_CHARS:],
        )


def _read_tail(path: Path, chars: int) -> str:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except Exception:
        return ""
    return text[-chars:]


def _remove_scratch(path: Path) -> bool:
    # _scratch_dir returns a direct child of the project's managed test_runs root.
    try:
        storage_fs.remove_managed_tree(path, path.parent, missing_ok=True)
    except Exception as exc:
        logger.warning(
            "scratch cleanup failed: owner=test-run id=%s stage=cleanup code=%s errno=%s winerror=%s path=%s",
            path.name, getattr(exc, "code", "cleanup_failed"),
            getattr(exc, "errno", None), getattr(exc, "winerror", None), path.name,
        )
        return False
    return True


def _kill_process_tree(proc) -> None:
    from flowgate.infra.process import command_requests
    if isinstance(proc, command_requests.QueueHandle):
        proc.cancel()                        # a queued service (F127-6): its worker ends the tree
        return
    process_runner.kill_process_tree(proc)


def _safe_decode(data) -> str:
    return process_runner.safe_decode(data)


_TSR_TITLE_TEMPLATES = {
    "ko": "테스트 레포트 — {name}",
    "en": "Test Report — {name}",
    "ja": "テストレポート — {name}",
}


def assemble_tsr(
    doc: dict, run: dict, cases: list[dict], locale: str = "ko", *, run_chain: bool = True
) -> str:
    """Assemble this run's TSR into the TS's single active report slot.

    Two distinct re-entry paths land here, and they need different answers:

    * the *same* run re-finishing (worker retry) — return the report it already produced,
      keyed on run_id. Narrow by construction: finish_run records tsr_doc_id only after
      this returns, so this guard is False on a first assembly and True only afterwards.
    * a *new* run for the same TS (the the regression rerun) — revise the report already holding
      the workflow slot instead of reserving a second number. Reserving one per attempt is
      what produced two TSR documents, the second of which the slot never adopted.

    Per-attempt history stays in test_runs/test_run_cases; the workflow keeps one document.
    ``locale`` (task 4): no request context reaches this background assembly step
    today, so callers all pass the "ko" default — the parameter exists so the report body
    is localizable once one does, and so it can be unit-tested directly.
    """
    if run.get("tsr_doc_id") and run.get("contract_version") != test_spec_service.CONTRACT_SPEC:
        return str(run["tsr_doc_id"])

    if not doc.get("group_id") or not doc.get("project_id"):
        raise RuntimeError("TS document has no group/project")

    return _write_tsr(doc, run=run, locale=locale, run_chain=run_chain)


_TSR_BASIS_VALIDITY = {
    "ko": {"valid": "현재 소스와 같음", "stale": "실행 후 소스가 바뀌어 이 결과는 현재 소스에 유효하지 않음 — 다시 실행 필요",
           "unverifiable": "현재 소스를 측정할 수 없어 유효 여부를 확인하지 못함 — 사람 판단 필요"},
    "en": {"valid": "matches the current source",
           "stale": "the source changed after execution; this result is not valid for the current source — run again",
           "unverifiable": "the current source could not be measured; validity unknown — needs a human"},
    "ja": {"valid": "現在のソースと一致",
           "stale": "実行後にソースが変わったため、この結果は現在のソースに対して有効ではありません — 再実行が必要",
           "unverifiable": "現在のソースを測定できず有効性を確認できません — 人の判断が必要"},
}


_TSR_NO_SOURCE = {
    "ko": "비교할 소스 없음 — 소스 저장소 없이 기록된 결과",
    "en": "no source to compare — recorded without a source worktree",
    "ja": "比較するソースなし — ソースリポジトリなしで記録された結果",
}


def _tsr_basis_section(meta: dict, locale: str) -> str:
    """What the result was made on: the execution Basis summary, no Bundle id."""
    from flowgate.delivery.verify.runs import basis as test_basis_service
    basis = meta.get("test_basis") or {}
    summary = test_basis_service.source_summary(basis)
    lines = ["", "## Test Basis", ""]
    if basis:
        lines.append("- basis_id: `" + str(basis.get("basis_id")) + "`")
        lines.append("- source_fingerprint: `" + str(summary.get("fingerprint_prefix")) + "`")
        lines.append("- git_revision: `" + str(summary.get("git_revision")) + "`"
                     + (" (dirty)" if summary.get("source_dirty") else ""))
        if summary.get("measured_at"):
            lines.append("- measured_at: " + str(summary["measured_at"]))
        lines.append("- test_assets.manifest_hash: `"
                     + str((basis.get("test_assets") or {}).get("manifest_hash")) + "`")
        execution_run = meta.get("execution_run_id") or summary.get("run_id")
        if execution_run:
            lines.append("- execution_run: `" + str(execution_run) + "`")
    judged = meta.get("live_verdict") or {}
    if judged.get("state"):
        texts = _TSR_BASIS_VALIDITY.get(locale) or _TSR_BASIS_VALIDITY["ko"]
        text = texts.get(judged["state"], judged["state"])
        if not basis and judged["state"] == "valid":
            # F134: no Basis and nothing to measure (a project without a source worktree) is "valid" only as "the
            # record stands"; the report must not claim it matches a source that does not exist.
            text = (_TSR_NO_SOURCE.get(locale) or _TSR_NO_SOURCE["ko"])
        reasons = judged.get("reasons") or []
        lines.append("- current_source: " + text + (" (" + ", ".join(reasons) + ")" if reasons else ""))
    return "\n".join(lines) + "\n"


def _tsr_title(doc: dict, locale: str = "ko") -> str:
    title_template = _TSR_TITLE_TEMPLATES.get(locale) or _TSR_TITLE_TEMPLATES["ko"]
    return title_template.format(name=doc.get("title") or doc["doc_id"])


def _write_tsr(doc: dict, *, run: dict, kind="result", state=None, reason=None, cases=None,
               locale="ko", run_chain=True) -> str:
    from flowgate.flow.graph.ports.card_document_ports import dedicated_write
    return dedicated_write("tsr", doc, run=run, kind=kind, state=state, reason=reason, cases=cases,
                           locale=locale, run_chain=run_chain)


def _kept_verdicts(doc: dict, revision_no: int, selected_case_ids) -> dict:
    """Verdicts an earlier record of this TS revision holds for Cases this run does not run."""
    selected = {test_spec_service.case_id_key(case_id) for case_id in selected_case_ids or []}
    latest = db_test_runs.latest_spec_run(doc["doc_id"], revision_no)
    if latest is None or test_spec_service.load_result_meta(latest.get("result_meta")).get("stale"):
        return {}
    kept = {}
    for stored in db_test_runs.list_cases(latest["run_id"]):
        if stored.get("case_status") is None:
            continue
        row = test_spec_service.stored_case_to_row(stored)
        key = test_spec_service.case_id_key(row["case_id"] or "")
        if row.get("result_origin") != "missing" and key not in selected:
            kept[key] = row["status"]
    return kept


def _pending_report(doc: dict, run: dict, cases: list[dict], *, state: str,
                    reason: Optional[str] = None, locale: str = "ko") -> tuple[str, str]:
    meta = test_spec_service.load_result_meta(run.get("result_meta"))
    title = _tsr_title(doc, locale)
    selected = meta.get("selected_case_ids") or []
    reported = {
        test_spec_service.case_id_key(stored["case_no"]): stored["case_status"]
        for stored in db_test_runs.list_cases(run["run_id"])
        if (stored.get("kind") or "case") == "case" and stored.get("case_status") is not None
    }
    if state == "queued" and reported:
        state = "running"
    from flowgate.delivery.verify.runs.card_changes import scenario_name as card_changes_scenario_name  # noqa: PLC0415
    content = test_spec_service.render_pending_report_markdown(
        doc=doc, run=run, cases=cases, selected_case_ids=selected, title=title, state=state,
        reason=reason, kept=_kept_verdicts(doc, run.get("revision_no") or 0, selected),
        reported=reported, locale=locale, ts_name=card_changes_scenario_name(doc, locale),
    )
    return content, title


def open_execution_tsr(doc: dict, cases: list[dict], run: dict, *, locale: str = "ko") -> str:
    from flowgate.flow.graph.ports.card_document_ports import dedicated_write
    return dedicated_write("tsr_open", doc, cases, run, locale=locale)


def _open_execution_tsr_in_guard(doc: dict, cases: list[dict], run: dict, *, locale: str = "ko") -> str:
    """Open (or reuse) the TS's report for a just-admitted spec run.

    The report says "test queued/running" with every selected Case PENDING -- a display
    state, no verdict -- and the run is linked to it so the report view follows the run.
    Results replace this body when they are recorded (finalize_spec_results); a run that
    ends without results settles it (_settle_execution_tsr). Inside the approval
    transaction a failure must leave no report behind, so a revised file is restored and a
    new one removed before the exception reaches the caller's rollback.
    """
    from flowgate.flow.workflow.repository import workflow_sequences as db_wfseq
    tsr_doc_id = _write_tsr(doc, run=run, kind="pending", state="queued", cases=cases,
                            locale=locale, run_chain=False)
    db_test_runs.set_run_tsr_doc(run["run_id"], tsr_doc_id)
    paired = db_docs.get_by_id(tsr_doc_id)
    if not paired or paired.get("target_id") != doc["doc_id"]:
        raise RuntimeError("tsr_pair_missing")
    slot = _tsr_slot_item(doc, db_wfseq)
    if slot is not None and not db_wfseq.get_item_by_result_doc_id(tsr_doc_id):
        raise RuntimeError("tsr_workflow_pair_missing")
    from flowgate.ai.invoke import spec_execution as spec_execution_service
    spec_execution_service.merge_run_meta(run["run_id"], tsr_doc_id=tsr_doc_id)
    return tsr_doc_id


def record_execution_progress(doc: dict, run_id: str, items: list[dict]) -> None:
    """Keep the Case results a live spec run just reported and refresh its report.

    a finished Case shows its result in the report and in /test-document
    while the remaining Cases still run. The result is kept on the run's own Case row --
    the run's result record (finalize_spec_results) still decides the overall verdict --
    and the report the run opened is rewritten with it unless it is no longer this run's.
    """
    if any(item.get("status") == "FAIL" for item in items):
        from flowgate.delivery.verify.runs.card_changes import reopen
        reopen(doc)
    stored = {test_spec_service.case_id_key(row["case_no"]): row
              for row in db_test_runs.list_cases(run_id) if (row.get("kind") or "case") == "case"}
    for item in items:
        row = stored.get(test_spec_service.case_id_key(item.get("case_id") or ""))
        if row is None:
            continue
        db_test_runs.set_execution_case_result(
            case_row_id=row["id"], status=item.get("status") or "NOT_RUN",
            actual=item.get("actual") or None,
            case_meta=test_spec_service.case_row_to_meta(
                {**item, "result_origin": item.get("result_origin") or "automated"}),
        )
    try:
        run = db_test_runs.get_run(run_id) or {}
        meta = test_spec_service.load_result_meta(run.get("result_meta"))
        tsr_doc_id = run.get("tsr_doc_id") or meta.get("tsr_doc_id")
        if not tsr_doc_id or run.get("status") != "running":
            return
        latest = db_test_runs.latest_by_tsr_doc(tsr_doc_id)
        if latest is None or latest.get("run_id") != run_id:
            return
        tsr = db_docs.get_by_id(tsr_doc_id)
        if tsr is None:
            return
        ts_doc = db_docs.get_by_id(doc["doc_id"]) or doc
        _write_tsr(ts_doc, run=run, kind="pending", state="running",
                   locale=run.get("locale") or "ko", run_chain=False)
        _broadcast("group_view_refresh", ts_doc,
                   {"group_id": ts_doc.get("group_id"), "reason": "test_case_recorded"})
    except Exception:
        logger.warning("refreshing the report of %s failed", run_id, exc_info=True)


def _settle_execution_tsr(doc: dict, run: dict) -> None:
    """Rewrite the report of a spec run that ended without recording results.

    Prepare refusal, cancel, abort or a superseded run leave the report the run opened
    saying "queued/running"; it now says why nothing was recorded. A run whose results
    were recorded is not touched: the result record owns the report from then on.
    """
    try:
        meta = test_spec_service.load_result_meta(run.get("result_meta"))
        if (run.get("contract_version") != test_spec_service.CONTRACT_SPEC
                or meta.get("run_kind") != "spec_execution"):
            return
        tsr_doc_id = run.get("tsr_doc_id") or meta.get("tsr_doc_id")
        if not tsr_doc_id or run.get("status") in ("running", "cancelling"):
            return
        latest = db_test_runs.latest_by_tsr_doc(tsr_doc_id)
        if latest is None or latest.get("run_id") != run.get("run_id"):
            return
        tsr = db_docs.get_by_id(tsr_doc_id)
        if tsr is None:
            return
        refused = meta.get("prepare_refused") or {}
        if refused:
            state = "prepare_refused"
            reason = ": ".join(part for part in (refused.get("error"), refused.get("reasons")) if part)
        elif run.get("status") == "cancelled":
            state, reason = "cancelled", None
        else:
            state, reason = "failed", run.get("error") or "no_results"
        ts_doc = db_docs.get_by_id(doc["doc_id"]) or doc
        _write_tsr(ts_doc, run=run, kind="pending", state=state, reason=reason,
                   locale=run.get("locale") or "ko", run_chain=False)
    except Exception:
        logger.warning("settling the report of %s failed", run.get("run_id"), exc_info=True)


def _card_tsr_for_ts(doc: dict) -> Optional[dict]:
    """Prefer the scenario's own card report, including an untouched revision-zero slot."""
    from flowgate.flow.card.documents import repository
    rows = repository.rows(doc.get("group_id"))
    keys = {r["node_key"] for r in rows if r["slot"] == "scenario"
            and r["doc_type"] == "TS" and r["doc_id"] == doc["doc_id"]}
    reports = [r for r in rows if r["node_key"] in keys and r["slot"] == "report" and r["doc_type"] == "TSR"]
    if not reports:
        return None
    if len(reports) != 1:
        raise RuntimeError("tsr_card_slot_ambiguous")
    report = db_docs.get_by_id(reports[0]["doc_id"])
    if (not report or report.get("group_id") != doc.get("group_id")
            or report.get("project_id") != doc.get("project_id") or report.get("type_code") != "TSR"
            or report.get("target_id") not in (None, doc["doc_id"])
            or report.get("superseded_by") or report.get("status") in {"cancelled", "archived"}):
        raise RuntimeError("tsr_card_slot_invalid")
    return report


def _active_tsr_for_ts(doc: dict) -> Optional[dict]:
    """The TSR document already holding this TS's report slot, if any.

    A TSR is assembled for exactly one TS and records it as target_id, so the TS doc_id is
    the slot key. Superseded reports are ignored. When a group already carries the the regression
    duplicate, the slot-bound report wins over the orphan so a rerun converges back onto
    the document the workflow actually tracks (cleaning up the existing orphan is the review
    admin work, deliberately not automated here).
    """
    bound = _card_tsr_for_ts(doc)
    if bound is not None:
        return bound
    existing = [
        candidate
        for candidate in db_docs.get_documents_by_target_id(doc["doc_id"], types=("TSR",))
        if not candidate.get("superseded_by")
    ]
    if not existing:
        return None
    from flowgate.flow.workflow.repository import workflow_sequences as db_wfseq

    for candidate in existing:
        if db_wfseq.get_item_by_result_doc_id(candidate["doc_id"]) is not None:
            return candidate
    return existing[-1]




_TSR_STRINGS = {
    "ko": {
        "target_ts": "> 대상 TS: {doc_id} (revision {revision})",
        "run_seq": "> 실행 회차: {run_id}",
        "run_time": "> 실행 시각: {started} ~ {now}",
        "result_summary": "> 결과: 통과 {passed}/{total}",
        "env_heading": "## 실행 환경",
        "project_line": "- 프로젝트: {project} / 문서 브랜치: {branch}",
        "src_root_line": "- 실행 위치: {src_root}",
        "port_line": "- 할당 포트: {port} / 스크래치: 회차 전용 (종료 시 삭제됨)",
        "actor_line": "- 실행 주체: FlowGate 서버 (워커 로컬 환경 불개입)",
        "prep_heading": "## 준비 / 정리",
        "prep_table_header": "| 단계 | 종류 | 명령 | 결과 | 소요 |",
        "case_heading": "## 케이스별 결과",
        "case_table_header": "| 케이스 | 이름 | 결과 | exit | 소요 |",
        "excerpt_heading": "## 케이스별 출력 발췌",
        "footer": "*이 레포트는 실행 회차 {run_id} 의 기록으로부터 FlowGate가 자동 조립했다.*",
    },
    "en": {
        "target_ts": "> Target TS: {doc_id} (revision {revision})",
        "run_seq": "> Run: {run_id}",
        "run_time": "> Run time: {started} ~ {now}",
        "result_summary": "> Result: {passed}/{total} passed",
        "env_heading": "## Execution Environment",
        "project_line": "- Project: {project} / Document branch: {branch}",
        "src_root_line": "- Executed at: {src_root}",
        "port_line": "- Allocated port: {port} / Scratch: run-scoped (deleted on completion)",
        "actor_line": "- Executed by: FlowGate server (no worker-local environment involved)",
        "prep_heading": "## Setup / Teardown",
        "prep_table_header": "| Step | Kind | Command | Result | Duration |",
        "case_heading": "## Case Results",
        "case_table_header": "| Case | Name | Result | exit | Duration |",
        "excerpt_heading": "## Case Output Excerpts",
        "footer": "*This report was auto-assembled by FlowGate from run {run_id}'s record.*",
    },
    "ja": {
        "target_ts": "> 対象TS: {doc_id} (revision {revision})",
        "run_seq": "> 実行回次: {run_id}",
        "run_time": "> 実行時刻: {started} ~ {now}",
        "result_summary": "> 結果: 合格 {passed}/{total}",
        "env_heading": "## 実行環境",
        "project_line": "- プロジェクト: {project} / 文書ブランチ: {branch}",
        "src_root_line": "- 実行場所: {src_root}",
        "port_line": "- 割り当てポート: {port} / スクラッチ: 回次専用（終了時に削除）",
        "actor_line": "- 実行主体: FlowGateサーバー（ワーカーのローカル環境は関与しません）",
        "prep_heading": "## 準備 / 後片付け",
        "prep_table_header": "| 段階 | 種類 | コマンド | 結果 | 所要 |",
        "case_heading": "## ケース別結果",
        "case_table_header": "| ケース | 名前 | 結果 | exit | 所要 |",
        "excerpt_heading": "## ケース別出力抜粋",
        "footer": "*このレポートは実行回次 {run_id} の記録からFlowGateが自動組み立てしました。*",
    },
}


def _tsr_content(doc: dict, run: dict, cases: list[dict], title: str, locale: str = "ko") -> str:
    strings = _TSR_STRINGS.get(locale) or _TSR_STRINGS["ko"]
    setup = [case for case in cases if (case.get("kind") or "case") in {"setup", "service", "wait"}]
    case_rows = [case for case in cases if (case.get("kind") or "case") == "case"]
    teardown = [case for case in cases if (case.get("kind") or "case") == "teardown"]
    prep_rows = []
    for step in [*setup, *teardown]:
        duration = step.get("duration_ms")
        duration_text = "-" if duration is None else f"{round(duration / 1000, 1)}s"
        result = step.get("result") or (
            _kind_label("service", locale) if (step.get("kind") or "") == "service" else ""
        )
        prep_rows.append(
            f"| {step.get('case_no')} | {_kind_label(step.get('kind'), locale)} | "
            f"{step.get('cmd')} | {result} | {duration_text} |"
        )
    result_rows = []
    for case in case_rows:
        exit_text = "" if case.get("exit_code") is None else str(case.get("exit_code"))
        duration = case.get("duration_ms") or 0
        result_rows.append(
            f"| {case.get('case_no')} | {case.get('case_title')} | {case.get('result')} | "
            f"{exit_text} | {round(duration / 1000, 1)}s |"
        )
    excerpts: list[str] = []
    for case in case_rows:
        duration = case.get("duration_ms") or 0
        output = (case.get("output_tail") or "")[-TSR_CASE_EXCERPT_CHARS:]
        excerpts.extend(
            [
                f"### {case.get('case_no')}: {case.get('case_title')} "
                f"({case.get('result')}, {round(duration / 1000, 1)}s)",
                "",
                "```",
                output,
                "```",
                "",
            ]
        )
    return "\n".join(
        [
            f"# {title}",
            "",
            strings["target_ts"].format(doc_id=doc["doc_id"], revision=run.get("revision_no")),
            strings["run_seq"].format(run_id=run["run_id"]),
            strings["run_time"].format(started=run.get("started_at"), now=now_iso()),
            strings["result_summary"].format(passed=len(case_rows), total=len(case_rows)),
            "",
            strings["env_heading"],
            "",
            strings["project_line"].format(
                project=doc.get("project_id"), branch=doc.get("branch") or "main"
            ),
            strings["src_root_line"].format(src_root=_src_root_label(run, locale)),
            strings["port_line"].format(port=run.get("port")),
            strings["actor_line"],
            "",
            strings["prep_heading"],
            "",
            strings["prep_table_header"],
            "|---|---|---|---|---|",
            *prep_rows,
            "",
            strings["case_heading"],
            "",
            strings["case_table_header"],
            "|---|---|---|---|---|",
            *result_rows,
            "",
            strings["excerpt_heading"],
            "",
            *excerpts,
            strings["footer"].format(run_id=run["run_id"]),
            "",
        ]
    )


# A: the execution-environment block used to print doc['branch'] (always "main",
# it is the *document's* branch, not the worktree's) next to the hardcoded string
# the project source root (src_root). A run that executed correctly in the group worktree
# was therefore reported as having run in main — the direct source of the repeated
# "tests run in main" reports. These labels render what the run actually recorded.
_SRC_ROOT_REASON_LABELS = {
    "ko": {
        "git_integration_off": "이 프로젝트는 git 통합이 꺼져 있다",
        "no_group_git_state": "git 통합은 켜져 있으나 그룹의 git 상태 기록이 없다",
        "worktree_unregistered": "그룹 워크트리가 등록돼 있지 않다 (머지/푸시 후 해제된 경우 포함)",
        "state_branch_empty": "그룹 git 상태에 브랜치 값이 없다",
        "project_name_missing": "프로젝트명을 확인할 수 없다",
        "worktree_dir_missing": "등록된 워크트리 디렉터리가 실제로 존재하지 않는다",
        "no_group_context": "그룹 정보 없이 실행됐다",
        "resolution_error": "워크트리 해석 중 오류가 발생했다",
    },
    "en": {
        "git_integration_off": "this project has git integration turned off",
        "no_group_git_state": "git integration is on but the group has no recorded git state",
        "worktree_unregistered": "the group worktree is not registered (including after a merge/push release)",
        "state_branch_empty": "the group's git state has no branch value",
        "project_name_missing": "the project name could not be resolved",
        "worktree_dir_missing": "the registered worktree directory does not actually exist",
        "no_group_context": "run without group context",
        "resolution_error": "an error occurred while resolving the worktree",
    },
    "ja": {
        "git_integration_off": "このプロジェクトはgit連携がオフになっている",
        "no_group_git_state": "git連携はオンだが、グループのgit状態が記録されていない",
        "worktree_unregistered": "グループワークツリーが登録されていない（マージ/プッシュ後に解除された場合を含む）",
        "state_branch_empty": "グループのgit状態にブランチ値がない",
        "project_name_missing": "プロジェクト名を確認できない",
        "worktree_dir_missing": "登録済みのワークツリーディレクトリが実際には存在しない",
        "no_group_context": "グループ情報なしで実行された",
        "resolution_error": "ワークツリー解決中にエラーが発生した",
    },
}

_SRC_ROOT_TEMPLATES = {
    "ko": {
        "no_record": "기록 없음 (이 회차는 실행 루트를 기록하지 않았다)",
        "worktree": "그룹 워크트리 `{stored}` — 작업 브랜치에서 실행됨",
        "unknown": "`{stored}` (워크트리 여부 미상)",
        "base_tree": "프로젝트 base 트리 `{stored}` — 워크트리 미사용: {reason}",
    },
    "en": {
        "no_record": "no record (this run did not record its execution root)",
        "worktree": "group worktree `{stored}` — executed on the working branch",
        "unknown": "`{stored}` (worktree status unknown)",
        "base_tree": "project base tree `{stored}` — worktree not used: {reason}",
    },
    "ja": {
        "no_record": "記録なし（この回次は実行ルートを記録しなかった）",
        "worktree": "グループワークツリー `{stored}` — 作業ブランチで実行された",
        "unknown": "`{stored}` （ワークツリーかどうか不明）",
        "base_tree": "プロジェクトbaseツリー `{stored}` — ワークツリー未使用: {reason}",
    },
}


def _src_root_label(run: dict, locale: str = "ko") -> str:
    """Render the run's recorded execution root for the TSR execution-environment block."""
    templates = _SRC_ROOT_TEMPLATES.get(locale) or _SRC_ROOT_TEMPLATES["ko"]
    reason_labels = _SRC_ROOT_REASON_LABELS.get(locale) or _SRC_ROOT_REASON_LABELS["ko"]
    stored = run.get("source_root")
    kind = run.get("source_root_kind")
    if not stored:
        # Runs predating the earlier implementation, and runs whose bookkeeping failed. Say so
        # rather than repeating the old guess.
        return templates["no_record"]
    if kind == "worktree":
        return templates["worktree"].format(stored=stored)
    if kind == "unknown":
        return templates["unknown"].format(stored=stored)
    reason = reason_labels.get(kind, kind)
    return templates["base_tree"].format(stored=stored, reason=reason)


_KIND_LABELS = {
    "ko": {"setup": "cmd", "service": "기동", "wait": "대기", "teardown": "cmd"},
    "en": {"setup": "cmd", "service": "start", "wait": "wait", "teardown": "cmd"},
    "ja": {"setup": "cmd", "service": "起動", "wait": "待機", "teardown": "cmd"},
}


def _kind_label(kind: Optional[str], locale: str = "ko") -> str:
    labels = _KIND_LABELS.get(locale) or _KIND_LABELS["ko"]
    return labels.get(kind or "", kind or "")


def _register_tsr_result(doc: dict, tsr_doc_id: str, path: Path, run_chain: bool) -> None:
    # The historical three-argument call stays the default path (seams patched with that
    # exact shape keep working); only the specification intake asks to defer the chain.
    if run_chain:
        _register_tsr_workflow_result(doc, tsr_doc_id, path)
    else:
        _register_tsr_workflow_result(doc, tsr_doc_id, path, run_chain=False)


def _register_tsr_workflow_result(
    doc: dict, tsr_doc_id: str, path: Path, *, run_chain: bool = True
) -> None:
    try:
        from flowgate.flow.workflow.repository import workflow_sequences as db_wfseq
        from flowgate.flow.workflow.pipeline.service import (
            register_workflow_result,
            transition_document_review,
        )
        from flowgate.flow.workflow.pipeline.transition_rules import get_doc_review_rule

        item = _tsr_slot_item(doc, db_wfseq)
        if item is not None and item.get("result_doc_id") != tsr_doc_id:
            register_workflow_result(
                item_id=item["id"],
                registered_path=storage_paths.to_storage_relative(path, doc.get("project_id")),
                registered_doc_id=tsr_doc_id,
                registered_at=now_iso(),
                actor_user_id=doc.get("owner_id") or "system",
            )
        # Submit only from a state the review matrix accepts. A report reused while still
        # awaiting review is already in the right state; re-submitting it raised an invalid
        # transition that the except below swallowed, hiding real failures behind a warning.
        review_status = (db_docs.get_by_id(tsr_doc_id) or {}).get("doc_review_status") or ""
        if get_doc_review_rule(review_status, "submit") is not None:
            transition_document_review(
                doc_id=tsr_doc_id,
                action="submit",
                actor_user_id=doc.get("owner_id") or "system",
                user_permissions={"document.update"},
            )
    except Exception:
        logger.warning("TSR workflow registration failed for %s", tsr_doc_id, exc_info=True)
    if run_chain:
        _maybe_chain_auto_approve_tsr(doc, tsr_doc_id)


def _tsr_slot_item(doc: dict, db_wfseq) -> Optional[dict]:
    """The sequence slot that holds this TS's report.

    Resolved from the TS's own sequence, not the pending head: the head only names a TSR
    while the first report is outstanding, so a rerun's report used to find no slot and was
    left unbound — the orphan document of the regression. The workflow builder attaches TSR directly
    after its TS (AUTO_REPORT_MAP), so the slot is the first TSR item past the TS's own.
    Falls back to the pending head when the TS is not a registered slot result.
    """
    seq = db_wfseq.get_sequence_for_member_doc(doc["doc_id"])
    if seq is not None:
        items = sorted(
            db_wfseq.get_sequence_items(seq["id"]), key=lambda it: it.get("sort_order") or 0
        )
        ts_at = next(
            (i for i, it in enumerate(items) if it.get("result_doc_id") == doc["doc_id"]), None
        )
        if ts_at is not None:
            for item in items[ts_at + 1:]:
                if (item.get("type") or "").upper() == "TSR":
                    return item
    head = db_wfseq.get_pending_head_by_group(doc.get("group_id"), doc.get("project_id"))
    if head is not None and (head.get("type") or "").upper() == "TSR":
        return head
    return None


def _maybe_chain_auto_approve_tsr(doc: dict, tsr_doc_id: str) -> None:
    """Unmanned-chain gate passage for an auto-assembled TSR (the earlier change).

     deliberately left the TSR gate to "a human or an unmanned-chain approval procedure"; this is
    the latter. Chain detection is the consumed test_run token for this TS: only the
    token minted by advance_workflow's TSR-head wiring carries continuation_target_seq
    (the manned test-run-request token leaves it NULL, so manned delegation keeps its
    human approval gate). Approval uses the token issuer's REAL resolved permissions —
    the same resolver as the inbox self-chain (approve is never bypassed, the plan);
    lacking document.approve degrades to a submitted TSR, never an error.
    """
    try:
        from flowgate.account.identity.repository import tokens as db_tokens

        token_rec = db_tokens.get_latest_consumed_by_scope_doc_ref(
            "test_run", doc["doc_id"]
        )
        if token_rec is None or token_rec.get("continuation_target_seq") is None:
            return  # manned delegation (or UI) run — human keeps the TSR gate
        actor_user_id = token_rec.get("issued_to") or "system"
        # a TSR can exist without the gate being passed. The chain never
        # approves a report whose server-computed overall is not PASS; the approval guard in
        # transition_document_review would refuse it anyway, this just keeps it quiet.
        gate = tsr_gate_state(db_docs.get_by_id(tsr_doc_id))
        if gate["applies"] and not gate["passed"]:
            logger.info(
                "chain TSR auto-approve skipped for %s: test gate %s",
                tsr_doc_id, gate.get("overall"),
            )
            return

        from flowgate.account.identity.repository import users as db_users
        from flowgate.flow.workflow.pipeline.routes import (
            _get_user_permissions as _resolve_user_permissions,
        )

        actor_user = db_users.get_by_id(actor_user_id) or {
            "user_id": actor_user_id, "is_admin": 0,
        }
        approver_perms = _resolve_user_permissions(actor_user)
        if "document.approve" not in approver_perms:
            logger.warning(
                "chain TSR auto-approve skipped for %s: issuer %s lacks document.approve",
                tsr_doc_id, actor_user_id,
            )
            return
        from flowgate.flow.workflow.pipeline.service import transition_document_review

        transition_document_review(
            doc_id=tsr_doc_id,
            action="approve",
            actor_user_id=actor_user_id,
            user_permissions=approver_perms,
        )
        # the chain no longer "ends here by design". What happens next — end at
        # a TSR target, or resume the next workflow head with a fresh worker — is decided by
        # continue_chain_after_test_gate once the run row is terminal (the caller invokes it
        # after finish_run / after the specification result is recorded).
    except Exception:
        logger.warning(
            "chain TSR auto-approve failed for %s (TSR left submitted)",
            tsr_doc_id, exc_info=True,
        )



def _continuation_token_for_doc(doc: dict, run: Optional[dict] = None) -> Optional[dict]:
    """Return the consumed unmanned-chain token, never an ordinary/manual token."""
    if run is not None and run.get("triggered_via") == "ui":
        return None
    try:
        from flowgate.account.identity.repository import tokens as db_tokens

        token_rec = db_tokens.get_latest_consumed_by_scope_doc_ref(
            "test_run", doc["doc_id"]
        )
        if token_rec is not None and token_rec.get("continuation_target_seq") is not None:
            return token_rec
    except Exception:
        logger.warning("test-run continuation lookup failed", exc_info=True)
    return None


def _maybe_notify_chain_failure(
    doc: dict, run: dict, *, auto_reopen: Optional[dict] = None
) -> None:
    """Emit one persistent failure signal for an unmanned-chain terminal run."""
    try:
        from flowgate.flow.workflow.pipeline import event_logger

        token_rec = _continuation_token_for_doc(doc, run)
        if token_rec is None:
            return
        actor_user_id = token_rec.get("issued_to") or "system"
        doc_row = db_docs.get_by_id(doc["doc_id"]) or {}
        # Worker completion may be delivered twice. Keep the persistent failure feed
        # once-per-run even when the state-transition hook correctly no-ops the duplicate.
        try:
            from flowgate.infra.db.connection import get_store

            event_run_id = run.get("run_id")
            existing = get_store()._fetch_one(
                "SELECT id FROM workflow_events WHERE event_type = ? AND metadata LIKE ? "
                "ORDER BY id DESC LIMIT 1",
                ["continuous_work_failed", f'%"run_id": "{event_run_id}"%'],
            )
            if existing is not None:
                return
        except Exception:
            pass
        extra = None
        target_seq = token_rec.get("continuation_target_seq")
        if auto_reopen is not None:
            target_seq = auto_reopen.get("target_seq")
            extra = {
                "auto_reopened": bool(auto_reopen.get("auto_reopened")),
                "target_doc_id": auto_reopen.get("target_doc_id") or doc.get("doc_id"),
                "auto_reopen_skipped": auto_reopen.get("auto_reopen_skipped"),
            }
        event_logger.log_continuous_work_failed(
            project_id=doc.get("project_id"),
            actor_user_id=actor_user_id,
            document_id=doc_row.get("id"),
            doc_id=doc["doc_id"],
            group_id=doc.get("group_id"),
            run_id=run.get("run_id"),
            case_passed=run.get("case_passed"),
            case_failed=run.get("case_failed"),
            error=run.get("error"),
            target_seq=target_seq,
            extra=extra,
        )
    except Exception:
        logger.warning(
            "continuous_work_failed signal failed for run %s (ignored)",
            run.get("run_id"), exc_info=True,
        )


def _emit_auto_reopen_refresh(doc: dict, run: dict, result: dict) -> None:
    """Refresh every watching browser only after the rework transaction committed.

    Carries the reason code (not a rendered sentence) so the client localizes the
    "returned to the pre-approval step" notice from its own locale bundle.
    """
    _broadcast(
        "group_view_refresh",
        doc,
        {
            "group_id": doc.get("group_id"),
            "reason": "test_run_code_failure_auto_reopen",
            "doc_id": result.get("target_doc_id") or doc.get("doc_id"),
            "target_seq": result.get("target_seq"),
            "run_id": run.get("run_id"),
        },
    )




def _emit_started(doc: dict, run: dict) -> None:
    if run.get("contract_version") == test_spec_service.CONTRACT_SPEC:
        from flowgate.flow.workflow.repository import events as db_events
        meta = test_spec_service.load_result_meta(run.get("result_meta"))
        db_events.insert_event(doc["doc_id"], "test_spec_execution_started",
                               note=json.dumps({"run_id": run["run_id"],
                                                "basis_id": meta.get("basis_id"),
                                                "case_ids": meta.get("selected_case_ids"),
                                                "actor": run.get("runner_id")}, ensure_ascii=False))
    items = db_test_runs.list_cases(run["run_id"])
    _broadcast(
        "test_run_started",
        doc,
        {
            "doc_id": doc["doc_id"],
            "run_id": run["run_id"],
            "case_total": run.get("case_total"),
            "setup_total": run.get("setup_total")
            if run.get("setup_total") is not None
            else len([item for item in items if (item.get("kind") or "") in {"setup", "service", "wait"}]),
            "teardown_total": run.get("teardown_total")
            if run.get("teardown_total") is not None
            else len([item for item in items if (item.get("kind") or "") == "teardown"]),
        },
    )


def _emit_stage_finished(
    doc: dict,
    run: dict,
    stage: str,
    *,
    ok: bool,
    total: int,
    failed: int,
    duration_ms: int,
    failed_step: Optional[str] = None,
) -> None:
    payload = {
        "doc_id": doc["doc_id"],
        "run_id": run["run_id"],
        "stage": stage,
        "ok": ok,
        "steps_total": total,
        "steps_failed": failed,
        "duration_ms": duration_ms,
    }
    if failed_step:
        payload["failed_step"] = failed_step
    _broadcast("test_stage_finished", doc, payload)


def _emit_case_finished(doc: dict, run: dict, case: dict, idx: int, total: int) -> None:
    _broadcast(
        "test_case_finished",
        doc,
        {
            "doc_id": doc["doc_id"],
            "run_id": run["run_id"],
            "case_no": case.get("case_no"),
            "case_title": case.get("case_title"),
            "case_index": idx,
            "case_total": total,
            "result": case.get("result"),
            "exit_code": case.get("exit_code"),
            "duration_ms": case.get("duration_ms"),
        },
    )


def _emit_phase(doc: dict, run: dict, phase: str) -> None:
    """queued → preparing → executing → finalizing, as it happens."""
    _broadcast("test_run_phase", doc, {"doc_id": doc["doc_id"], "run_id": run["run_id"],
                                       "phase": phase})


def _emit_finished(doc: dict, run: dict, tsr_doc_id: Optional[str]) -> None:
    if run.get("contract_version") == test_spec_service.CONTRACT_SPEC:
        _settle_execution_tsr(doc, db_test_runs.get_run(run["run_id"]) or run)
        from flowgate.flow.workflow.repository import events as db_events
        meta = test_spec_service.load_result_meta(run.get("result_meta"))
        kind = meta.get("run_kind")
        event = ("test_spec_execution_cancelled" if run.get("status") == "cancelled" else
                 "test_spec_execution_completed" if kind == "spec_execution" else
                 "test_spec_result_recorded")
        db_events.insert_event(doc["doc_id"], event,
                               note=json.dumps({"run_id": run["run_id"],
                                                "basis_id": meta.get("basis_id"),
                                                "tsr_doc_id": tsr_doc_id,
                                                "overall": run.get("overall"),
                                                "status": run.get("status"),
                                                "actor": run.get("runner_id")}, ensure_ascii=False))
    _broadcast(
        "test_run_finished",
        doc,
        {
            "doc_id": doc["doc_id"],
            "run_id": run["run_id"],
            "status": run.get("status"),
            "case_total": run.get("case_total"),
            "case_passed": run.get("case_passed"),
            "case_failed": run.get("case_failed"),
            "error": run.get("error"),
            "tsr_doc_id": tsr_doc_id,
        },
    )
    _broadcast(
        "group_view_refresh",
        doc,
        {"group_id": doc.get("group_id"), "reason": "test_run_finished"},
    )


def _broadcast(event_type: str, doc: dict, payload: dict) -> None:
    try:
        from flowgate.infra.events.publisher import (
            FlowEvent,
            broadcast_event_threadsafe,
        )

        broadcast_event_threadsafe(
            FlowEvent(
                event_type=event_type,
                payload=payload,
                audience="*",
                project=doc.get("project_id"),
                group_id=doc.get("group_id"),
                doc_id=doc.get("doc_id"),
            )
        )
    except Exception:
        logger.warning("test run SSE broadcast failed", exc_info=True)


def user_can_run_tests(user_id: str, project_id: str, is_admin: bool = False) -> bool:
    return bool(is_admin) or has_permission(user_id, project_id, "project.run")


def token_can_run_tests(user_id: str, project_id: str) -> bool:
    """project.run gate for worker-token callers (inbox action:test_run).

    Same semantics as the UI routes' user_can_run_tests — is_admin bypass first. The
    inbox handler previously called has_permission alone, which re-created the 0086
    unpopulated-RBAC trap for admin-issued chain tokens (the earlier change).
    """
    from flowgate.account.identity.repository import users as db_users

    user = db_users.get_by_id(user_id) or {}
    return user_can_run_tests(user_id, project_id, bool(user.get("is_admin")))


class TestRunWorker:
    def __init__(self, poll_interval: float = RUNNER_POLL_SEC) -> None:
        self._poll_interval = poll_interval
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True, name="test-run-worker")
        self._thread.start()
        logger.info("[TestRunWorker] started")

    def stop(self, timeout: float = 10.0) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=timeout)

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                run = db_test_runs.pick_next_running()
                if run is not None:
                    execute_run(run)
            except Exception:
                logger.exception("[TestRunWorker] processing failed")
            self._stop.wait(self._poll_interval)


_worker: Optional[TestRunWorker] = None
_worker_lock = threading.Lock()


def get_worker() -> TestRunWorker:
    global _worker
    with _worker_lock:
        if _worker is None:
            _worker = TestRunWorker()
        return _worker


def _resume_failure_origin_after_restart() -> None:
    """Recover pending/classified CODE state without selecting a different failed run."""
    from flowgate.delivery.report.review import failure_origin_review as failure_origin_review_service

    for run in db_test_runs.list_failure_origin_recovery_candidates():
        doc = db_docs.get_by_id(run.get("doc_id"))
        if doc is None:
            continue
        if run.get("failure_origin"):
            resume_failure_origin_branch(doc, run)
            continue
        try:
            failure_origin_review_service.dispatch_failure_origin_review(
                doc=doc, run=run,
                issued_to=run.get("runner_id") or doc.get("owner_id") or "system",
                api_base_url="/flowgate/api/v1",
            )
        except Exception:
            logger.warning("failure-origin restart issuance failed for %s", run.get("run_id"), exc_info=True)


def startup() -> None:
    try:
        orphaned = db_test_runs.list_active_spec_runs()
        db_test_runs.mark_orphaned_running()
        for row in orphaned:
            run = db_test_runs.get_run(row["run_id"])
            doc = db_docs.get_by_id(row["doc_id"])
            if run is not None and doc is not None:
                _settle_execution_tsr(doc, run)
                # the disposable run copy a restart left behind.
                _remove_scratch(_scratch_dir(doc, run["run_id"]))
        _resume_failure_origin_after_restart()
    except Exception:
        logger.warning("failed to recover test runs", exc_info=True)
    get_worker().start()
