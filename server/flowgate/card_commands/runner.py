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
import signal
import subprocess
import tempfile
import threading
import time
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
    from modules.flow_gate.services.tr_self_check_service import _redact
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


def _kill(proc: subprocess.Popen) -> None:
    try:
        if os.name == "nt":
            proc.kill()
        else:
            os.killpg(proc.pid, signal.SIGKILL)
    except (OSError, ProcessLookupError):
        pass


def _run_one(argv: list[str], cwd: Path, env: dict, timeout_seconds: int) -> tuple[Optional[int], bool, str]:
    """``(exit code, timed out, output tail)`` of one process; its whole group is ended on a timeout."""
    proc = subprocess.Popen(argv, cwd=str(cwd), env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, shell=False, start_new_session=os.name != "nt")
    tail = bytearray()

    def read() -> None:
        for chunk in iter(lambda: proc.stdout.read(_READ_CHUNK), b""):
            tail.extend(chunk)
            if len(tail) > OUTPUT_TAIL_CHARS * 4:
                del tail[:len(tail) - OUTPUT_TAIL_CHARS * 4]

    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    timed_out = False
    try:
        proc.wait(timeout=timeout_seconds)
    except subprocess.TimeoutExpired:
        timed_out = True
        _kill(proc)
        proc.wait(timeout=10)
    reader.join(timeout=5)
    proc.stdout.close()
    text = bytes(tail).decode("utf-8", errors="replace")[-OUTPUT_TAIL_CHARS:]
    return proc.returncode, timed_out, text


WORKTREE_UNAVAILABLE = "worktree_unavailable"


def run(commands: list, results: list, worktree: Optional[Path],
        progress: Callable[[list, int], None], missing: str = "") -> tuple[str, int, Optional[int]]:
    """Run ``commands`` in order, filling ``results`` in place. ``progress(results, succeeded)`` is called when a
    command starts and when it ends. Answers ``(run status, succeeded count, the 1-based command it stopped at)``.
    Without a ``worktree`` the first command fails with ``worktree_unavailable: <missing>`` (the screen words it)."""
    from modules.flow_gate.services import tr_self_check_policy as policy
    from modules.flow_gate.storage import filesystem as storage_fs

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
            code, timed_out, output = None, False, ""
            try:
                if worktree is None:
                    raise ValueError(f"{WORKTREE_UNAVAILABLE}: {missing}" if missing else WORKTREE_UNAVAILABLE)
                argv = split(command["command"])
                if not argv:
                    raise ValueError("empty_command")
                program = shutil.which(argv[0], path=path_value)
                if not program:
                    raise ValueError("program_not_found: " + argv[0])
                code, timed_out, output = _run_one([program, *argv[1:]], _folder(worktree, command["cwd"]), env,
                                                   int(command["timeout_seconds"]))
            except (ValueError, OSError) as exc:
                output = str(exc)
            ok = code == 0 and not timed_out
            entry.update(status=SUCCEEDED if ok else (TIMED_OUT if timed_out else FAILED), exit_code=code,
                         finished_at=repository.now(), duration_ms=int((time.monotonic() - began) * 1000),
                         output_tail=redact(output))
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
