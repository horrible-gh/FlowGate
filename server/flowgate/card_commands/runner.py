"""Runs one command list in order.

Each command is one line a person registered. It is split into a program and its arguments like a shell would split
it and started directly, with no shell: a pipe, ``&&`` or ``$(...)`` is passed to the program as plain text. The
working directory is a folder inside the Flow's worktree, the environment is the scrubbed one the other server-run
commands use, and the last part of the combined output is kept with secret-looking values masked.

A command that fails either stops the list (``on_failure`` ``stop``: the commands after it are not run) or lets the
next one run (``continue``).
"""
from __future__ import annotations

import os
import re
import shlex
import shutil
import tempfile
import threading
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
             "finished_at": None, "duration_ms": None, "output_tail": ""} for i, c in enumerate(commands)]


def _folder(worktree: Path, cwd: str) -> Path:
    root = worktree.resolve(strict=True)
    target = (root / cwd).resolve(strict=True)
    if (target != root and root not in target.parents) or not target.is_dir():
        raise ValueError("cwd_outside_worktree")
    return target


def _run_one(argv: list[str], cwd: Path, env: dict, timeout_seconds: int) -> tuple[Optional[int], bool, str, Optional[str]]:
    """``(exit code, timed out, output tail, error code)`` of one process.

    F127-3: the process runs through the shared execution layer (``self_check.executor``: a
    supervised process group on POSIX, a Job Object on Windows) under the card command line's
    limits -- it waits for the line's concurrency and the command RAM budget first, and its whole
    tree gets the line's CPU count and RAM ceiling. The error code is ``command_<reason>`` when it
    could not start (``command_limits.LimitRefused``) or went over its RAM ceiling
    (``command_memory_exceeded``, output ending with "메모리 초과로 중단")."""
    from flowgate.delivery.report.self_check import executor
    from flowgate.infra.process import command_limits

    try:
        slot = command_limits.acquire(command_limits.CARD)
    except command_limits.LimitRefused as refused:
        return None, False, refused.text, refused.code("command")
    control = None
    try:
        with slot.bind():
            control, _ownership = executor.spawn(argv, cwd, env, timeout_seconds, f"cmdcard-{uuid.uuid4().hex[:12]}")
        result = executor.wait(control, timeout_seconds, threading.Event())
    except executor.OwnershipError:
        return None, False, "process owner unavailable", "command_process_owner_unavailable"
    finally:
        if control is not None:
            try:
                control.close()
            except Exception:  # noqa: BLE001
                pass
        slot.release()
    text = (result.stdout_tail or "") + (result.stderr_tail or "")
    if result.memory_exceeded:
        note = command_limits.memory_note(slot)
        text = (text[-(OUTPUT_TAIL_CHARS - len(note) - 1):] + "\n" if text else "") + note
        return result.exit_code, False, text, "command_" + command_limits.MEMORY_EXCEEDED
    return result.exit_code, result.timed_out, text[-OUTPUT_TAIL_CHARS:], None


WORKTREE_UNAVAILABLE = "worktree_unavailable"


def run(commands: list, results: list, worktree: Optional[Path],
        progress: Callable[[list, int], None], missing: str = "") -> tuple[str, int, Optional[int]]:
    """Run ``commands`` in order, filling ``results`` in place. ``progress(results, succeeded)`` is called when a
    command starts and when it ends. Answers ``(run status, succeeded count, the 1-based command it stopped at)``.
    Without a ``worktree`` the first command fails with ``worktree_unavailable: <missing>`` (the screen words it)."""
    from flowgate.delivery.report.self_check import policy
    from flowgate.infra.storage import filesystem as storage_fs

    succeeded, stopped_at = 0, None
    runtime = Path(tempfile.mkdtemp(prefix="flowgate-cmdcard-"))
    try:
        path_value = policy.controlled_path(worktree)[0] if worktree is not None else ""
        env = policy.scrubbed_env(path_value, runtime) if worktree is not None else {}
        for i, command in enumerate(commands):
            entry = results[i]
            if stopped_at is not None:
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
                                                          env, int(command["timeout_seconds"]))
            except (ValueError, OSError) as exc:
                output = str(exc)
            ok = code == 0 and not timed_out and error is None
            entry.update(status=SUCCEEDED if ok else (TIMED_OUT if timed_out else FAILED), exit_code=code,
                         finished_at=repository.now(), duration_ms=int((time.monotonic() - began) * 1000),
                         output_tail=redact(output))
            if error is not None:
                entry["error_code"] = error
            if ok:
                succeeded += 1
            elif command["on_failure"] != CONTINUE:
                stopped_at = i + 1
            progress(results, succeeded)
    finally:
        try:
            storage_fs.remove_managed_tree(runtime, Path(tempfile.gettempdir()), missing_ok=True)
        except Exception:  # noqa: BLE001 - a left-over runtime folder never changes the run's result
            shutil.rmtree(runtime, ignore_errors=True)
    if stopped_at is not None:
        return repository.FAILED, succeeded, stopped_at
    return (repository.SUCCEEDED if succeeded == len(commands) else repository.PARTIAL), succeeded, None
