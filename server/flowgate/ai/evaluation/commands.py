"""Commands an evaluation runs in its Scratch: the judge's checks and a text-answer target's RUN lines.

``service`` re-exports every name defined here.
"""
from __future__ import annotations

import logging
import re
import shlex
import sys
import time
from datetime import datetime
from pathlib import Path, PurePosixPath

from flowgate.ai.evaluation.artifacts import _write_checks
from flowgate.ai.evaluation.limits import (
    CHECK_COMMAND_MAX, CHECK_OUTPUT_TAIL_CHARS, CHECK_TIMEOUT_SEC, OUTPUT_DIR, SAMPLE_DIR, TARGET_COMMAND_RUNTIME,
    TARGET_COMMAND_TIMEOUT_SEC, TARGET_SANDBOX, _StageFailed,
)
from flowgate.ai.evaluation.repository import ai_evaluations as repo
from flowgate.ai.invoke.engine import runtime as probe

logger = logging.getLogger("flowgate.ai.evaluation.service")


_RAN = re.compile(r"^Ran (\d+) tests? in ", re.M)
_OK = re.compile(r"^OK(?: \(([^)]*)\))?\s*$", re.M)
_FAILED = re.compile(r"^FAILED \(([^)]*)\)\s*$", re.M)


def _unittest_counts(output: str) -> tuple[int | None, int | None]:
    """(passed, total) from the last unittest summary in `output`, None where it cannot be read.
    Only the verdict line after the last `Ran` line belongs to it."""
    runs = list(_RAN.finditer(output))
    if not runs:
        return None, None
    total = int(runs[-1].group(1))
    rest = output[runs[-1].end():]
    verdicts = [(m.start(), m.group(1) or "") for m in _OK.finditer(rest)]
    verdicts += [(m.start(), m.group(1)) for m in _FAILED.finditer(rest)]
    if not verdicts:
        return None, total
    counts = {}
    for part in min(verdicts)[1].split(","):
        name, _, number = part.strip().partition("=")
        if number.strip().isdigit():
            counts[name.strip()] = int(number)
    not_passed = sum(counts.get(name, 0) for name in ("failures", "errors", "skipped", "unexpected successes"))
    return max(0, total - not_passed), total


def _duration_ms(row: dict) -> int | None:
    try:
        started = datetime.fromisoformat(row["started_at"])
        finished = datetime.fromisoformat(row["finished_at"])
    except (KeyError, TypeError, ValueError):
        return None
    return max(0, int((finished - started).total_seconds() * 1000))


def _check_run(command: str, reason_code: str | None = None) -> dict:
    return {"status": "error", "exit_code": None, "passed": None, "total": None, "duration_ms": None,
            "command": command, "output_tail": "", "reason_code": reason_code}


def _run_checks(evaluation_id: str, scratch: Path, workspace: Path, checks: dict, handle,
                locale: str | None = None) -> dict:
    """Write the checks into the Scratch and run them on the test card command line. A failing
    or unrunnable check never fails the evaluation; it is reported to the judge as it is.
    ``locale``: the evaluation's language, for what the server adds to the command's output."""
    from flowgate.infra.process import command_queue, command_requests
    run = _check_run(checks["command"])
    try:
        _write_checks(workspace, checks["files"])
        env_ref = _command_env(scratch, "eval-check", locale=locale)
    except (OSError, _StageFailed):
        logger.warning("AI evaluation %s: writing the checks failed", evaluation_id, exc_info=True)
        return {**run, "reason_code": "checks_write_failed"}
    argv = [sys.executable, *shlex.split(checks["command"])[1:]]
    try:
        row = _queue_command(evaluation_id, workspace, argv, env_ref, CHECK_TIMEOUT_SEC, handle)
    except Exception:
        logger.warning("AI evaluation %s: the check run failed", evaluation_id, exc_info=True)
        return {**run, "reason_code": "internal_error"}
    if handle.cancelled:
        raise probe.ProbeCancelled()
    result = command_requests.outcome(row)
    output = _command_output(result, locale)
    passed, total = _unittest_counts(output)
    run.update(output_tail=repo.redact(output[-CHECK_OUTPUT_TAIL_CHARS:], CHECK_OUTPUT_TAIL_CHARS) or "",
               duration_ms=_duration_ms(result.row), passed=passed, total=total)
    if result.timed_out:
        run.update(status="timed_out")
    elif result.status == command_queue.db.COMPLETED and result.exit_code is not None:
        run.update(status="passed" if result.exit_code == 0 else "failed", exit_code=result.exit_code)
    else:
        run.update(exit_code=result.exit_code, reason_code=result.error_code or "command_failed")
    return run


def _command_env(scratch: Path, name: str, builder: str = "evalcheck", locale: str | None = None) -> str:
    """The env of a server-run command (`evalcheck`: the checks, `evaltarget`: a target's command):
    HOME and temp under the Scratch's tmp/<name>/."""
    from flowgate.infra.process import command_requests
    runtime = scratch / "tmp" / name
    for folder in ("home", "tmp"):
        (runtime / folder).mkdir(parents=True, exist_ok=True)
    return command_requests.env_ref(builder, home=str(runtime / "home"), tmp=str(runtime / "tmp"), locale=locale)


def _queue_command(evaluation_id: str, workspace: Path, argv: list[str], env_ref: str, timeout: int,
                   handle, deadline: float | None = None) -> dict | None:
    """Run one command on the test card command line from the evaluation folder; its finished row.
    `deadline` (time.monotonic()): the command is cancelled at that moment whether it still waits in
    the queue or already runs, so neither the wait nor the run goes past it."""
    from flowgate.infra.process import command_limits, command_queue
    queued = command_queue.enqueue(command_limits.TEST, argv, workspace, env_ref=env_ref,
                                   timeout_seconds=timeout, source_ref=f"ai_evaluation:{evaluation_id}")
    if queued["status"] in command_queue.db.TERMINAL:
        return queued
    return command_queue.wait(queued["run_id"], cancelled=lambda: handle.cancelled or (
        deadline is not None and time.monotonic() >= deadline))


def _command_output(result, locale: str | None = None) -> str:
    from flowgate.infra.process import command_requests
    output = "\n".join(part for part in (result.stdout_tail, result.stderr_tail) if part)
    if not output and result.refusal is not None:
        output = command_requests.refusal_text(result.refusal, locale)
    return output


_FENCE_LINE = re.compile(r"[ \t]{0,3}(`{3,}|~{3,})")


def _answer_directives(text: str) -> tuple[list[str], bool]:
    """(commands of the `RUN: <command>` lines, whether a `DONE` line is there) of one reply.
    Lines inside fenced code blocks are file content, never directives."""
    runs, done, fence = [], False, None
    for line in text.splitlines():
        if fence is not None:
            stripped = line.strip()
            if stripped.startswith(fence) and set(stripped) == {fence[0]}:
                fence = None
            continue
        opened = _FENCE_LINE.match(line)
        if opened:
            fence = opened.group(1)
            continue
        plain = line.strip().strip("*`").strip()
        if plain == "DONE":
            done = True
        elif plain.startswith("RUN:"):
            command = plain[len("RUN:"):].strip().strip("`").strip()
            if command:
                runs.append(command)
    return runs, done


def _target_argv(raw: str, workspace: Path) -> tuple[list[str] | None, str]:
    """(argv after the interpreter, "") of a command a text-answer target may have the server run,
    or (None, why) when it is refused. Allowed: `python -m unittest ...` and
    `python <.py under output/ or sample-project/> [args...]` (python3 too), never through a shell."""
    if len(raw) > CHECK_COMMAND_MAX:
        return None, "refused: the command is too long"
    try:
        parts = shlex.split(raw)
    except ValueError:
        return None, "refused: the command could not be parsed"
    if len(parts) < 2 or parts[0] not in ("python", "python3"):
        return None, "refused: only `python -m unittest ...` and `python <script>.py ...` are allowed"
    if parts[1:3] == ["-m", "unittest"]:
        return parts[1:], ""
    script = parts[1]
    path = PurePosixPath(script)
    if (script.startswith("-") or "\\" in script or path.is_absolute() or ".." in path.parts
            or len(path.parts) < 2 or path.parts[0] not in (OUTPUT_DIR, SAMPLE_DIR) or path.suffix != ".py"):
        return None, (f"refused: the script must be a relative .py path under {OUTPUT_DIR}/ or {SAMPLE_DIR}/ "
                      "(no options, no '..', no absolute path)")
    file = workspace / path
    try:
        base = workspace.resolve(strict=True)
        inside = (not probe._is_reparse_or_symlink(file) and file.is_file()
                  and base in file.resolve(strict=True).parents)
    except OSError:
        inside = False
    if not inside:
        return None, f"refused: {path.as_posix()} is not a file in the evaluation directory"
    return [path.as_posix(), *parts[2:]], ""


def _target_command_argv(workspace: Path, runtime: Path, argv: list[str]) -> list[str]:
    """The full argv of a target's command: a child interpreter isolated from the server's
    environment (-I) that confines the command before it runs (target_sandbox.py)."""
    return [sys.executable, "-I", "-X", "utf8", str(TARGET_SANDBOX), str(workspace), str(runtime), "--", *argv]


def _run_target_command(evaluation_id: str, scratch: Path, workspace: Path, command: str, deadline: float,
                        handle, locale: str | None = None) -> dict:
    """Run one command a text-answer target asked for on the checks' command line, confined
    (target_sandbox.py) and in the evaltarget env; checks/ is gone first. The stage clock's `deadline`
    bounds both its wait in the queue and its run; a cancel is honoured before anything is queued."""
    from flowgate.infra.process import command_queue, command_requests
    entry = {"command": command, "status": "refused", "exit_code": None, "output_tail": ""}
    argv, refused = _target_argv(command, workspace)
    if argv is None:
        entry["output_tail"] = refused
        return entry
    if handle.cancelled:
        raise probe.ProbeCancelled()
    left = deadline - time.monotonic()
    if left <= 0:
        return {**entry, "status": "timed_out", "output_tail": "not run: the time limit ran out"}
    try:
        _write_checks(workspace, [])
        env_ref = _command_env(scratch, TARGET_COMMAND_RUNTIME, "evaltarget", locale)
        row = _queue_command(evaluation_id, workspace,
                             _target_command_argv(workspace, scratch / "tmp" / TARGET_COMMAND_RUNTIME, argv),
                             env_ref, max(1, int(min(TARGET_COMMAND_TIMEOUT_SEC, left))), handle, deadline)
    except Exception:
        if handle.cancelled:
            raise probe.ProbeCancelled()
        logger.warning("AI evaluation %s: a target command failed to run", evaluation_id, exc_info=True)
        return {**entry, "status": "error", "output_tail": "the server could not run the command"}
    if handle.cancelled:
        raise probe.ProbeCancelled()
    result = command_requests.outcome(row)
    output = _command_output(result, locale)
    if result.cancelled and time.monotonic() >= deadline:
        # Cancelled by the stage clock, in the queue or while it ran.
        output = (output + "\n" if output else "") + "stopped: the time limit ran out"
    entry["output_tail"] = repo.redact(output[-CHECK_OUTPUT_TAIL_CHARS:], CHECK_OUTPUT_TAIL_CHARS) or ""
    if result.timed_out or (result.cancelled and time.monotonic() >= deadline):
        entry["status"] = "timed_out"
    elif result.status == command_queue.db.COMPLETED and result.exit_code is not None:
        entry.update(status="passed" if result.exit_code == 0 else "failed", exit_code=result.exit_code)
    else:
        entry.update(status="error", exit_code=result.exit_code)
    return entry
