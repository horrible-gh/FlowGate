"""What the places that run commands share to go through the queue.

- env builders (``command_queue.register_env``): a request stores only the builder name and the
  paths it needs, never env values; the env is built again where and when the command starts.
    ``scrubbed:{worktree, runtime, git_prompt}``  the Self-check scrubbed env (chat, card commands)
    ``child:{tmp}``                               the server env filtered for a child (TR approval);
        ``tmp``: its temp folder, when given
    ``testrun:{port, scratch, root, command, path}``  a test card's env (``_execution_env``);
        ``command``: a step whose text carries registered values -- resolved here into
        ``FLOWGATE_RUN_COMMAND`` so the secret never reaches the queue row; ``path``: the spec
        run's controlled PATH for ``root``
    ``evalcheck:{home, tmp}``                     an AI evaluation's checks: ``child`` with HOME/temp in its Scratch
    ``evaltarget:{home, tmp}``                    an AI evaluation target's command: no server variables, HOME/temp in its Scratch
- ``shell_argv``: what ``shell=True`` ran, as an argv (``/bin/sh -c`` / ``cmd.exe /c``).
- ``stdout_copy_argv``: the same command with its whole stdout also kept in a file (test card grading).
- ``QueueHandle``: a queued request as a process control (``cancel`` / ``close``).
- ``outcome``: a finished request row as the callers read it.
- ``cancel_in``: the requests that use one of the given run folders, cancelled (server start).
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Iterable

from flowgate.infra.process import command_queue

RUN_COMMAND_ENV = "FLOWGATE_RUN_COMMAND"


def env_ref(name: str, **arg) -> str:
    """``arg["locale"]``: the run's language (``command_queue.env_locale``); ko is the default and is left out."""
    if arg.get("locale") in (None, "ko"):
        arg.pop("locale", None)
    return f"{name}:{json.dumps(arg, sort_keys=True, ensure_ascii=False)}" if arg else name


def _arg(raw: str | None) -> dict:
    return json.loads(raw) if raw else {}


def _scrubbed(raw: str | None) -> dict[str, str]:
    from flowgate.delivery.report.self_check import policy
    arg = _arg(raw)
    worktree = arg.get("worktree")
    path_value = policy.controlled_path(Path(worktree))[0] if worktree else ""
    env = policy.scrubbed_env(path_value, Path(arg["runtime"]))
    if not arg.get("git_prompt", True):
        env["GIT_TERMINAL_PROMPT"] = "0"
    return env


def _child(raw: str | None) -> dict[str, str]:
    from flowgate.infra.process import process_runner
    tmp = _arg(raw).get("tmp")
    if tmp:
        Path(tmp).mkdir(parents=True, exist_ok=True)
    return process_runner.child_env({"TMPDIR": tmp, "TEMP": tmp, "TMP": tmp} if tmp else None,
                                    policy=process_runner.CHILD_ENV_POLICY_DEFAULT)


def _testrun(raw: str | None) -> dict[str, str]:
    from flowgate.delivery.verify.runs import service as runner
    from flowgate.infra.process import process_runner
    arg = _arg(raw)
    scratch = Path(arg["scratch"])
    port = int(arg["port"])
    env = process_runner.child_env(runner._execution_env(port, scratch),
                                   policy=process_runner.CHILD_ENV_POLICY_DEFAULT)
    if arg.get("path"):
        from flowgate.ai.invoke import spec_execution
        env = spec_execution.command_env(env, Path(arg["root"]))
    if arg.get("command") is not None:
        cmd, _mask = runner._resolve_test_command(arg["command"], port, scratch)
        env[RUN_COMMAND_ENV] = process_runner.unc_safe_shell(cmd, Path(arg["root"]))[0]
    return env


def _evalcheck(raw: str | None) -> dict[str, str]:
    from flowgate.infra.process import process_runner
    arg = _arg(raw)
    return process_runner.child_env({"HOME": arg["home"], "TMPDIR": arg["tmp"], "TEMP": arg["tmp"],
                                     "TMP": arg["tmp"], "PYTHONDONTWRITEBYTECODE": "1"},
                                    policy=process_runner.CHILD_ENV_POLICY_DEFAULT)


# The few host variables Windows needs to start an interpreter at all; nothing else of the server's.
_EVALTARGET_HOST_KEYS = frozenset({"SYSTEMROOT", "WINDIR", "SYSTEMDRIVE"})


def _evaltarget(raw: str | None) -> dict[str, str]:
    """An AI evaluation target's command: none of the server's variables (not even the
    filtered ``child`` set), only HOME/temp in its Scratch; the interpreter runs with -I."""
    import sys
    arg = _arg(raw)
    env = {key: value for key, value in os.environ.items() if key.upper() in _EVALTARGET_HOST_KEYS}
    env.update({"PATH": os.path.dirname(sys.executable), "HOME": arg["home"], "USERPROFILE": arg["home"],
                "TMPDIR": arg["tmp"], "TEMP": arg["tmp"], "TMP": arg["tmp"]})
    return env


command_queue.register_env("scrubbed", _scrubbed)
command_queue.register_env("child", _child)
command_queue.register_env("testrun", _testrun)
command_queue.register_env("evalcheck", _evalcheck)
command_queue.register_env("evaltarget", _evaltarget)


# The argument of an env reference that is the request's run folder.
_FOLDER_ARG = {"scrubbed": "runtime", "child": "tmp", "testrun": "scratch"}


def run_folder(ref: str | None) -> str | None:
    """The run folder the env reference ``ref`` names, else None."""
    name, _, raw = (ref or "").partition(":")
    return _arg(raw).get(_FOLDER_ARG[name]) if name in _FOLDER_ARG else None


def cancel_in(folders: Iterable[Path]) -> set[Path]:
    """Cancel every queued / running request of this host whose run folder is one of ``folders``, so none starts (again)
    there. Returns the folders a request may still run in: it is not proved ended (``command_queue.cancel_where``)."""
    wanted = {str(folder): folder for folder in folders}
    rows = command_queue.cancel_where(lambda row: run_folder(row.get("env_ref")) in wanted)
    return {wanted[run_folder(row["env_ref"])] for row in rows if row["status"] not in command_queue.db.TERMINAL}


def _comspec() -> str:
    return os.environ.get("COMSPEC") or "cmd.exe"


def shell_argv(cmd: str) -> list[str]:
    """``cmd`` as ``subprocess`` runs it with ``shell=True`` (the executor joins a ``cmd.exe /c``
    argv the same way, ``executor.command_line``)."""
    if os.name == "nt":
        return [_comspec(), "/c", cmd]
    return ["/bin/sh", "-c", cmd]


def indirect_shell_argv() -> list[str]:
    """The shell runs ``FLOWGATE_RUN_COMMAND`` (built by the ``testrun`` env builder)."""
    if os.name == "nt":
        return shell_argv(f"%{RUN_COMMAND_ENV}%")
    return shell_argv(f'eval "${RUN_COMMAND_ENV}"')


def stdout_copy_argv(path: Path, argv: list[str]) -> list[str]:
    """``argv`` run so that its whole stdout is also written to ``path`` (``stdout_copy``); the
    queue row still keeps the output tail."""
    import sys
    script = Path(__file__).with_name("stdout_copy.py")
    return [sys.executable, "-I", str(script), str(path), *argv]


def shell_request(cmd: str, root: Path) -> tuple[list[str], str]:
    """``(argv, cwd)`` of a ``shell=True`` command in ``root`` (``unc_safe_shell``: a UNC root is
    entered by ``pushd`` and the server's own folder is the cwd)."""
    from flowgate.infra.process import process_runner
    eff_cmd, eff_cwd = process_runner.unc_safe_shell(cmd, root)
    return shell_argv(eff_cmd), eff_cwd or os.getcwd()


class QueueHandle:
    """A queued request where callers keep a process control: ``cancel`` cancels the request
    (waiting: at once; running: its worker ends the tree), ``close`` does nothing."""

    def __init__(self, run_id: str):
        self.run_id = run_id
        self._asked = False

    def cancel(self) -> bool:
        """Asked once; callers that repeat the stop while they wait write nothing more."""
        if not self._asked:
            command_queue.cancel(self.run_id)
            self._asked = True
        return True

    def close(self) -> None:
        return None

    # a test run's service list kills its entries like processes (``process_runner.kill_process_tree``)
    def kill(self) -> None:
        self.cancel()


def refusal(row: dict | None) -> str | None:
    """The ``command_limits`` refusal reason of a request that never started, else None."""
    from flowgate.infra.process import command_limits
    code = (row or {}).get("error_code")
    for reason, queue_code in ((command_limits.DISABLED, command_queue.DISABLED),
                               (command_limits.OVER_BUDGET, command_queue.OVER_BUDGET),
                               (command_limits.WAIT_EXPIRED, command_queue.WAIT_EXPIRED)):
        if code == queue_code:
            return reason
    return None


def refusal_text(reason: str, locale: str | None = None) -> str:
    from flowgate.infra.process import command_limits
    return command_limits.refusal_text(reason, locale)



class Outcome:
    """A finished request as the callers read it (``outcome``)."""

    def __init__(self, row: dict | None):
        row = row or {}
        self.row = row
        self.status = row.get("status")
        self.error_code = row.get("error_code")
        self.exit_code = row.get("exit_code")
        self.timed_out = bool(row.get("timed_out"))
        self.memory_exceeded = bool(row.get("memory_exceeded"))
        self.cancelled = self.status == command_queue.db.CANCELLED
        self.stdout_tail = row.get("stdout_tail") or ""
        self.stderr_tail = row.get("stderr_tail") or ""
        # How long the command's process ran (ms, measured by its worker); None when none ran
        duration = row.get("duration_ms")
        self.duration_ms = None if duration is None else int(duration)
        self.refusal = refusal(row)
        self.spawn_failed = self.error_code == command_queue.SPAWN_FAILED
        # ended without a result: refused, env unknown, interrupted by a restart, or no row
        self.unfinished = (not row or self.status not in command_queue.db.TERMINAL
                           or (self.status == command_queue.db.FAILED and not self.timed_out
                               and not self.memory_exceeded and self.exit_code is None))


def outcome(row: dict | None) -> Outcome:
    return Outcome(row)


def output_raw(result: Outcome) -> tuple[bytes | None, bytes | None]:
    """``(stdout, stderr)`` of a finished request as the bytes the command wrote -- each stream's
    last lines (``command_runs.output_raw``); None where the run kept none."""
    run_id = (result.row or {}).get("run_id")
    return command_queue.db.output_raw(run_id) if run_id else (None, None)
