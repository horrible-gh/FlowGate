"""The command, environment, time limit and shown output of one spec Case.

Moved out of ``spec_execution`` unchanged; ``spec_execution`` re-exports every name, so
``spec_execution.<name>`` keeps working. ``_queued_case`` and ``ExistingRunnerAdapter`` stay in
``spec_execution``.
"""
from __future__ import annotations

import posixpath
import shutil
import sys
from pathlib import Path

from flowgate.workspace.document.repository import documents as db_docs
from flowgate.delivery.verify.repository import ts_runs as db_test_runs
from flowgate.delivery.verify.runs import basis as test_basis_service, spec as test_spec_service
from flowgate.delivery.report.self_check import policy as command_policy


def _python(env: dict) -> str:
    return shutil.which("python", path=env.get("PATH")) or sys.executable


def _env_path(env: dict) -> str:
    return next((value for key, value in env.items() if key.upper() == "PATH"), "")


def command_env(env: dict, root: Path) -> dict:
    """A run_command Case's env: the spec run's env with the controlled PATH of ``root`` (also
    built again where the queued command starts, ``command_requests`` ``testrun``)."""
    path_value, _ = command_policy.controlled_path(root, _env_path(env))
    out = {key: value for key, value in env.items() if key.upper() != "PATH"}
    out["PATH"] = path_value
    return out


def _not_run(result, locale: str | None = None) -> str | None:
    """Why a queued Case never gave a result (refused, could not start, interrupted), else None.
    ``locale``: the run's language, for a refusal."""
    from flowgate.infra.process import command_requests
    if result.refusal is not None:
        return command_requests.refusal_text(result.refusal, locale)
    if result.spawn_failed:
        return "process owner unavailable: " + (result.stderr_tail or result.error_code or "")
    if result.unfinished and not result.timed_out and not result.cancelled:
        return str(result.error_code or "command_failed")
    return None


# The end of a code Case's output its 「actual result」 shows (the evidence file keeps it whole).
ACTUAL_OUTPUT_CHARS = 1000
ACTUAL_CHARS = 4000


def _with_output(actual: str, output: str) -> str:
    """A code Case's 「actual result」 with the output the command printed (``_shown_output``: the stream its
    output evidence file holds) after its exit line; a long output keeps its end and says it was cut. No output: as is."""
    if not output:
        return actual[:ACTUAL_CHARS]
    if len(output) > ACTUAL_OUTPUT_CHARS:
        part = (f"\noutput (last {ACTUAL_OUTPUT_CHARS} of {len(output)} chars, truncated):\n"
                + output[-ACTUAL_OUTPUT_CHARS:])
    else:
        part = "\noutput:\n" + output
    return actual[:ACTUAL_CHARS - len(part)] + part


def _shown_output(raw: bytes | None, text: str) -> str:
    """The output a code Case's 「actual result」 shows -- the bytes of the stream its output evidence
    file keeps, decoded as UTF-8 with each byte that is not UTF-8 written ``\\xNN`` (nothing is dropped, so
    a stream with any byte shows something). Without bytes (a run that kept none): the stream's text tail."""
    if raw is None:
        return text or ""
    return bytes(raw).decode("utf-8", "backslashreplace")


def _execution_ms(outcome) -> int:
    """How long a queued Case command ran -- its worker's measure from the process start
    (``command_runs.duration_ms``), never the wait in the queue. 0 when no process ran."""
    return int(getattr(outcome, "duration_ms", None) or 0)


def _command_args(loc: dict, junit_path: Path) -> list[str]:
    """run_command arguments with the placeholders filled; ``{target}`` is cwd-relative."""
    command = loc["command"]
    folder = command["cwd"]
    path = loc.get("path") or ""
    target = path if folder == "." or not path else posixpath.relpath(path, folder)
    node = loc.get("node") or ""
    args = []
    for arg in command["args"]:
        if arg == test_basis_service.PLACEHOLDER_NODE and not node:
            continue
        args.append(arg.replace(test_basis_service.PLACEHOLDER_TARGET, target)
                    .replace(test_basis_service.PLACEHOLDER_NODE, node)
                    .replace(test_basis_service.PLACEHOLDER_JUNIT, str(junit_path)))
    return args


def _automatic_timeout(active) -> int:
    """A Case saved before its own time limit existed: the value its card had (else the default)."""
    from flowgate.delivery.verify.runs import service as runner
    run_id = getattr(active, "run_id", None)
    run = db_test_runs.get_run(run_id) if run_id else None
    doc = db_docs.get_by_id(run["doc_id"]) if run else None
    return runner.automatic_case_timeout(doc) if doc else test_spec_service.CASE_TIMEOUT_DEFAULT


def _case_timeout(case: dict | None, active) -> int:
    """the seconds this Case's command may run -- the Case's own ``timeout_sec``."""
    if case and case.get("timeout_sec") not in (None, ""):
        return test_spec_service.case_timeout(case)
    return test_spec_service.case_timeout({}, _automatic_timeout(active))
