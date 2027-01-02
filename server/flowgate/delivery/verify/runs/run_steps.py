"""Execution of a run's setup, cases, services and teardown, with their processes and scratch folder."""
from __future__ import annotations

import os
import socket
import time
import uuid
from pathlib import Path
from typing import Optional

from flowgate.delivery.gate import run_folders
from flowgate.delivery.verify.runs.run_state import (
    CANCEL_TEARDOWN_BUDGET_SEC, CANCEL_TEARDOWN_STEP_TIMEOUT_SEC, CASE_EXIT_PASS, CASE_TIMEOUT_SEC, _ActiveRun,
    OUTPUT_TAIL_CHARS, RUN_TIMEOUT_SEC, SETUP_STEP_TIMEOUT_SEC, TEARDOWN_STEP_TIMEOUT_SEC, UnresolvedVariableError,
    WAIT_POLL_SEC, WAIT_TIMEOUT_SEC, _add_service_proc, _clear_current_control, _get_run_lock, _remove_service_proc,
    _safe_decode, _set_current_control, db_test_runs, document_write_ports, logger, no_mask, output_mask,
    process_runner, resolve_for_run, storage_fs, storage_paths, test_command_service,
)
from flowgate.infra.storage import src_layout_migration
from flowgate.delivery.verify.runs.ts_parser import (
    _evaluate_case_assertion,
)
from flowgate.delivery.verify.runs.run_events import (
    _emit_case_finished, _emit_finished, _emit_stage_finished,
)
from flowgate.delivery.verify.runs.run_view import (
    automatic_case_timeout,
)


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
    argv, cwd, env_ref = _test_request(cmd, case["cmd"], mask, port, scratch, root, getattr(active, "locale", None))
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
    argv, cwd, env_ref = _test_request(cmd, step["cmd"], mask, port, scratch, root, getattr(active, "locale", None))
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
    """A long-running service: registered on the command queue (test card line, no time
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
    locale = getattr(active, "locale", None)
    argv, cwd, env_ref = _test_request(cmd, step["cmd"], mask, port, scratch, root, locale)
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
            output_tail=mask(command_requests.refusal_text(reason, locale) if reason
                             else str(queued.get("error_code")))[-OUTPUT_TAIL_CHARS:],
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
                  root: Path, locale: Optional[str] = None) -> tuple[list[str], str, str]:
    """``(argv, cwd, env_ref)`` of a test card shell command. A command carrying registered values
    (``mask``) is resolved again where it starts (``testrun`` env builder), so those values never
    reach the queue row."""
    from flowgate.infra.process import command_requests
    masked = mask is not no_mask
    env_ref = command_requests.env_ref("testrun", port=port, scratch=str(scratch), root=str(root),
                                       command=template if masked else None, locale=locale)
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

    registered on the command queue (test card line) and waited for; ``request`` is the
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
        return "fail", None, command_requests.refusal_text(result.refusal, getattr(active, "locale", None)), ""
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
    """The run's folder: in its Flow's work folder, or ``_flowless_scratch_dir`` for a document without a Flow."""
    if doc.get("group_id"):
        return run_folders.test_card_dir(doc.get("project_id"), doc["group_id"], run_id)
    return _flowless_scratch_dir(doc, run_id)


def _flowless_scratch_dir(doc: dict, run_id: str) -> Path:
    return storage_paths.get_storage_root(doc.get("project_id"), create=True) / "runtime" / "test" / run_id


def _earlier_flowless_scratch_dir(doc: dict, run_id: str) -> Path:
    """Where earlier runs without a Flow were; no new run is made there."""
    return storage_paths.get_storage_root(doc.get("project_id"), create=True) / "test_runs" / run_id


def _remove_empty_earlier_test_runs() -> None:
    """``rmdir`` the emptied ``test_runs`` folder of the global storage root and of each project's."""
    for root in src_layout_migration.storage_roots():
        storage_fs.remove_if_empty(root / "test_runs")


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
    TMPDIR / TMP / TEMP are ``tmp`` in the run's folder, made here: it exists before a command starts.
    """
    tmp = scratch / "tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    return {
        "FLOWGATE_TEST_PORT": str(port),
        "FLOWGATE_TEST_SCRATCH": str(scratch),
        "TMPDIR": str(tmp),
        "TMP": str(tmp),
        "TEMP": str(tmp),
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


def _finalize_services(services: list[dict], active: Optional[_ActiveRun] = None) -> None:
    """each service is a queued request; one still running is cancelled and waited for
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
    return run_folders.remove(path)
