"""Shared parts of the remote TS test runs: imports, limits, run locks, the active-run registry and small helpers."""
from __future__ import annotations
from flowgate.ai.prompt import terminal_prompt
from flowgate.flow.graph.ports import card_document_ports as document_write_ports

import logging
import subprocess
import threading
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


class _ActiveRun:
    """In-memory handle for a run currently executing.

    Nothing outside this package reaches into these fields directly; process_runner's
    kill_process_tree is always called through the helpers below so cancel and
    the executing worker never race on ``proc``/``service_procs`` without the per-entry
    lock held. Defined here (and re-exported by ``service``) so the split modules can
    resolve their ``_ActiveRun`` annotations at runtime without importing ``service``.
    """

    __slots__ = ("run_id", "cancel_event", "lock", "proc", "service_procs", "control", "locale")

    def __init__(self, run_id: str) -> None:
        self.run_id = run_id
        # the run's stored language (``test_runs.locale``), for what the server adds to a command's output
        self.locale: Optional[str] = None
        self.cancel_event = threading.Event()
        self.lock = threading.Lock()
        self.proc: Optional[subprocess.Popen] = None
        self.service_procs: set = set()
        # a spec run's Case process, owned by the shared execution layer
        # (tr_self_check_executor.ProcessControl: Job Object / supervised group).
        self.control = None


# Every part of the split service logs under the logger name the single service module had.
logger = logging.getLogger("flowgate.delivery.verify.runs.service")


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


def _kill_process_tree(proc) -> None:
    from flowgate.infra.process import command_requests
    if isinstance(proc, command_requests.QueueHandle):
        proc.cancel()                        # a queued service: its worker ends the tree
        return
    process_runner.kill_process_tree(proc)


def _safe_decode(data) -> str:
    return process_runner.safe_decode(data)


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
    unpopulated-RBAC trap for admin-issued chain tokens.
    """
    from flowgate.account.identity.repository import users as db_users

    user = db_users.get_by_id(user_id) or {}
    return user_can_run_tests(user_id, project_id, bool(user.get("is_admin")))
