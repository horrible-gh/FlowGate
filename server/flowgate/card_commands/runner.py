"""Runs one command list in order.

Each command is one line a person registered. It is split into a program and its arguments like a shell would split
it and started directly, with no shell: a pipe, ``&&`` or ``$(...)`` is passed to the program as plain text. The
working directory is a folder inside the Flow's worktree, the environment is the scrubbed one the other server-run
commands use, and the last part of the combined output is kept with secret-looking values masked
(``output_truncated``: the output was longer than that part).

A command that fails either stops the list (``on_failure`` ``stop``: the commands after it are not run) or lets the
next one run (``continue``). Once the run is asked to stop, no further command starts whatever ``on_failure`` says, and
the run ends interrupted.
"""
from __future__ import annotations

import os
import re
import shlex
import shutil
import time
import uuid
from pathlib import Path
from typing import Callable, Optional

from flowgate.card_commands import repository

STOP, CONTINUE = "stop", "continue"
PENDING, RUNNING, SUCCEEDED, FAILED, TIMED_OUT, SKIPPED = "pending", "running", "succeeded", "failed", "timed_out", "skipped"
OUTPUT_TAIL_CHARS = 4000
_READ_CHUNK = 8192
_SECRET_RE = re.compile(r"(?i)\b([A-Z0-9_.-]*(?:token|secret|password|passwd|api[_-]?key)\s*[:=]\s*)[^\s\"']+")
MASK = "********"


def split(line: str) -> list[str]:
    """Program and arguments of a command line; ``ValueError`` when it cannot be split (an open quote)."""
    return shlex.split(line, posix=os.name != "nt")


def redact(text: Optional[str]) -> str:
    """The stored form of an output: the server's own masking, then every ``token=`` / ``password=`` like value."""
    from flowgate.delivery.report.self_check.service import _redact
    return _SECRET_RE.sub(lambda m: m.group(1) + MASK, _redact(text or ""))


def blank_results(commands: list) -> list[dict]:
    return [{"index": i + 1, "command": c["command"], "cwd": c["cwd"], "on_failure": c["on_failure"],
             "timeout_seconds": c["timeout_seconds"], "status": PENDING, "exit_code": None, "started_at": None,
             "finished_at": None, "duration_ms": None, "output_tail": "", "output_truncated": False}
            for i, c in enumerate(commands)]


def _folder(worktree: Path, cwd: str) -> Path:
    root = worktree.resolve(strict=True)
    target = (root / cwd).resolve(strict=True)
    if (target != root and root not in target.parents) or not target.is_dir():
        raise ValueError("cwd_outside_worktree")
    return target


class Stopped(Exception):
    """The run was asked to stop before the command was registered: it is not run."""


def _run_one(argv: list[str], cwd: Path, env_ref: str, timeout_seconds: int, source: str,
             register: Callable, locale: str = "ko") -> tuple[Optional[int], bool, str, Optional[str]]:
    """``(exit code, timed out, output, error code)`` of one process.

    the command is registered on the command queue (card command line) through ``register`` (``run``) and waited
    for; the queue's controller starts it under the line's limits (``command_queue``). The error code
    is ``command_<reason>`` when it could not start (refused, waited too long) or went over its
    RAM ceiling (``command_memory_exceeded``, output ending with the memory note in the run's ``locale``).
    ``Stopped``: not registered."""
    from flowgate.infra.process import command_limits, command_queue, command_requests

    request = register(lambda: command_queue.enqueue(
        command_limits.CARD, argv, cwd, env_ref=env_ref, timeout_seconds=timeout_seconds, source_ref=source))
    if request is None:
        raise Stopped()
    result = command_requests.outcome(command_queue.wait(request["run_id"]))
    if result.refusal is not None:
        return None, False, command_requests.refusal_text(result.refusal, locale), "command_" + result.refusal
    if result.error_code == command_queue.INTERRUPTED:      # its process ended with the server
        return None, False, INTERRUPTED_TEXT, command_queue.INTERRUPTED
    if result.spawn_failed:
        return None, False, "process owner unavailable", "command_process_owner_unavailable"
    text = result.stdout_tail + result.stderr_tail
    if result.memory_exceeded:          # the queue ends stderr with the note
        return result.exit_code, False, text, "command_" + command_limits.MEMORY_EXCEEDED
    if result.unfinished:
        return None, False, result.error_code or "command_failed", result.error_code or "command_failed"
    return result.exit_code, result.timed_out, text, None


WORKTREE_UNAVAILABLE = "worktree_unavailable"
INTERRUPTED_TEXT = "interrupted: the server stopped while this command ran"


def source_ref(command_run_id: str) -> str:
    """the queue requests' ``source_ref`` of one card run (``engine.recover`` cancels them by it)."""
    return f"card:{command_run_id}"


def run(commands: list, results: list, worktree: Optional[Path],
        progress: Callable[[list, int], None], missing: str = "",
        source: Optional[str] = None, *, project_id: Optional[str], group_id: str,
        run_id: str, stopped: Callable[[], bool] = lambda: False,
        register: Callable = lambda enqueue: enqueue(), locale: str = "ko") -> tuple[str, int, Optional[int]]:
    """Run ``commands`` in order, filling ``results`` in place. ``progress(results, succeeded)`` is called when a
    command starts and when it ends. Answers ``(run status, succeeded count, the 1-based command it stopped at)``.
    Without a ``worktree`` the first command fails with ``worktree_unavailable: <missing>`` (the screen words it).
    ``source``: the queue requests' ``source_ref`` (``source_ref``). The commands share one run folder of the Flow
    ``group_id`` (``run_folders``), named by ``run_id`` and removed when the list ends. ``stopped()``: the run is to end
    now; asked before each command and after each one, however it ended. ``locale``: the language the run was started
    in, for the texts the server adds to an output. ``register(enqueue)`` puts one command on the
    queue and answers its request, or None when the run is to end: the last look, in one step with the registration
    (``service.registering``). That command and the ones after it are skipped."""
    from flowgate.delivery.gate import run_folders
    from flowgate.delivery.report.self_check import policy

    from flowgate.infra.process import command_queue, command_requests

    succeeded, stopped_at, interrupted = 0, None, False
    runtime = run_folders.make(project_id, group_id, "card", run_id) if worktree is not None else None
    source = source or f"card:{uuid.uuid4().hex[:12]}"
    try:
        path_value = policy.controlled_path(worktree)[0] if worktree is not None else ""
        env_ref = command_requests.env_ref("scrubbed", worktree=str(worktree), runtime=str(runtime), locale=locale)
        for i, command in enumerate(commands):
            entry = results[i]
            interrupted = interrupted or (stopped_at is None and stopped())
            if interrupted or stopped_at is not None:
                entry["status"] = SKIPPED
                continue
            entry.update(status=RUNNING, started_at=repository.now())
            progress(results, succeeded)
            began = time.monotonic()
            code, timed_out, output, error = None, False, "", None
            try:
                if worktree is None:
                    raise ValueError(f"{WORKTREE_UNAVAILABLE}: {missing}" if missing else WORKTREE_UNAVAILABLE)
                argv = split(command["command"])
                if not argv:
                    raise ValueError("empty_command")
                program = shutil.which(argv[0], path=path_value)
                if not program:
                    raise ValueError("program_not_found: " + argv[0])
                code, timed_out, output, error = _run_one([program, *argv[1:]], _folder(worktree, command["cwd"]),
                                                          env_ref, int(command["timeout_seconds"]), source, register,
                                                          locale)
            except Stopped:
                interrupted = True
                entry.update(status=SKIPPED, started_at=None)
                progress(results, succeeded)
                continue
            except (ValueError, OSError) as exc:
                output = str(exc)
            ok = code == 0 and not timed_out and error is None
            entry.update(status=SUCCEEDED if ok else (TIMED_OUT if timed_out else FAILED), exit_code=code,
                         finished_at=repository.now(), duration_ms=int((time.monotonic() - began) * 1000),
                         output_tail=redact(output[-OUTPUT_TAIL_CHARS:]),
                         output_truncated=len(output) > OUTPUT_TAIL_CHARS)
            if error is not None:
                entry["error_code"] = error
            if ok:
                succeeded += 1
            if stopped():               # also when the command ended by itself before its cancel reached it
                interrupted = True
                if not ok:
                    entry.setdefault("error_code", command_queue.INTERRUPTED)
            elif not ok and command["on_failure"] != CONTINUE:
                stopped_at = i + 1
            progress(results, succeeded)
    finally:
        if runtime is not None:
            run_folders.remove(runtime)
    if interrupted:
        return repository.INTERRUPTED, succeeded, None
    if stopped_at is not None:
        return repository.FAILED, succeeded, stopped_at
    return (repository.SUCCEEDED if succeeded == len(commands) else repository.PARTIAL), succeeded, None
