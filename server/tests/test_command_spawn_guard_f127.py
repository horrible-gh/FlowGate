"""F127-6 (F127-1 R5): no command process is started outside the queue's controller.

Inside ``server/flowgate/`` a call of ``subprocess.Popen`` / ``subprocess.run`` /
``process_runner.run_command`` / ``executor.spawn`` (import aliases followed) fails this test unless
its file is on ``ALLOWED``: git internals, voice input, the terminal (pty), the AI CLI itself and
provider checks, and the controller / executor themselves. A command FlowGate runs for a person or
an AI goes through ``command_queue.enqueue`` / ``run``.
"""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

pytestmark = [pytest.mark.area("platform.settings")]

SERVER = Path(__file__).resolve().parents[1]
PACKAGE = SERVER / "flowgate"

GIT, VOICE, TERMINAL, AI_CLI, CONTROLLER = "git", "voice", "terminal", "ai_cli", "controller"
ALLOWED = {
    # git internals
    "infra/git/command.py": GIT,
    "infra/git/refs.py": GIT,
    "delivery/report/self_check/anchor.py": GIT,
    "delivery/report/self_check/baseline.py": GIT,
    "delivery/report/self_check/queue.py": GIT,
    "delivery/report/reflection/record.py": GIT,
    "delivery/gate/merge/review.py": GIT,
    "delivery/gate/merge/conflict.py": GIT,
    "flow/graph/time_machine/git_revert.py": GIT,
    "flow/graph/run/result/verify.py": GIT,
    "ai/invoke/engine/oracle.py": GIT,                  # git status of the run's source
    "account/settings/system/service.py": GIT,          # git rev-parse (build id)
    "delivery/report/self_check/service.py": GIT,       # its runs start through command_queue.spawn_selfcheck
    # voice input
    "workspace/voice/runtime.py": VOICE,
    "workspace/voice/service.py": VOICE,
    "workspace/voice/sherpa_runtime.py": VOICE,
    # terminal
    "workspace/terminal/pty.py": TERMINAL,
    # the AI CLI itself and provider checks
    "ai/invoke/engine/providers/cli.py": AI_CLI,
    "ai/providers/provider_probe.py": AI_CLI,
    "workspace/question/qa_routes.py": AI_CLI,          # a registered AI CLI command template
    "workspace/project/settings/env_vars_routes.py": AI_CLI,   # AI CLI command template test
    "ai/source/snapshot/access.py": AI_CLI,             # retired Snapshot execution (execute -> 410)
    # the controller and the executor
    "infra/process/command_queue.py": CONTROLLER,
    "infra/process/process_runner.py": CONTROLLER,
    "delivery/report/self_check/executor.py": CONTROLLER,
    "delivery/report/self_check/supervisor.py": CONTROLLER,
    "infra/process/stdout_copy.py": CONTROLLER,         # inside a queued command: copies its stdout
}

_SUBPROCESS = {"Popen", "run"}
_RUNNER = "flowgate.infra.process.process_runner"
_EXECUTOR = "flowgate.delivery.report.self_check.executor"


def spawn_calls(source: str) -> list[tuple[int, str]]:
    """``(line, call)`` of every process start in ``source``."""
    tree = ast.parse(source)
    modules = {"subprocess": set(), _RUNNER: set(), _EXECUTOR: set()}   # names bound to the module
    functions: dict[str, str] = {}                                    # name -> "module.attr"
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name in modules:
                    modules[alias.name].add(alias.asname or alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            for alias in node.names:
                full = f"{node.module}.{alias.name}"
                bound = alias.asname or alias.name
                if full in modules:
                    modules[full].add(bound)
                elif node.module == "subprocess" and alias.name in _SUBPROCESS:
                    functions[bound] = f"subprocess.{alias.name}"
                elif node.module == _RUNNER and alias.name == "run_command":
                    functions[bound] = "process_runner.run_command"
                elif node.module == _EXECUTOR and alias.name == "spawn":
                    functions[bound] = "executor.spawn"
    found = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if isinstance(func, ast.Name) and func.id in functions:
            found.append((node.lineno, functions[func.id]))
        elif isinstance(func, ast.Attribute):
            owner = func.value
            name = owner.id if isinstance(owner, ast.Name) else None
            if func.attr in _SUBPROCESS and name in modules["subprocess"]:
                found.append((node.lineno, f"subprocess.{func.attr}"))
            elif func.attr == "run_command" and name in modules[_RUNNER] | {"process_runner"}:
                found.append((node.lineno, "process_runner.run_command"))
            elif func.attr == "spawn" and (
                    name in modules[_EXECUTOR] or (name and "executor" in name.lower())
                    or (isinstance(owner, ast.Call) and "executor" in ast.unparse(owner.func).lower())):
                found.append((node.lineno, "executor.spawn"))
    return sorted(found)


def offenders(root: Path = PACKAGE, allowed: dict[str, str] = ALLOWED) -> list[str]:
    out = []
    for path in sorted(root.rglob("*.py")):
        rel = path.relative_to(root).as_posix()
        if rel in allowed or "__pycache__" in path.parts:
            continue
        for line, call in spawn_calls(path.read_text(encoding="utf-8")):
            out.append(f"{rel}:{line} {call}")
    return out


def test_no_command_process_outside_the_controller():
    assert offenders() == []


def test_allowlist_is_files_that_still_start_processes():
    stale = [rel for rel in ALLOWED if not (PACKAGE / rel).is_file()
             or not spawn_calls((PACKAGE / rel).read_text(encoding="utf-8"))]
    assert stale == []


def test_a_popen_outside_the_allowlist_fails(tmp_path):
    for rel in ALLOWED:
        target = tmp_path / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text((PACKAGE / rel).read_text(encoding="utf-8"), encoding="utf-8")
    assert offenders(tmp_path) == []
    leak = tmp_path / "card_commands" / "leak.py"
    leak.parent.mkdir(parents=True)
    leak.write_text("import subprocess\n\n\ndef go():\n    subprocess.Popen(['pytest'])\n", encoding="utf-8")
    assert offenders(tmp_path) == ["card_commands/leak.py:5 subprocess.Popen"]


def test_a_popen_added_to_a_moved_place_fails(tmp_path):
    # the card command runner (now queued) with one direct Popen added
    rel = "card_commands/runner.py"
    source = (PACKAGE / rel).read_text(encoding="utf-8")
    assert spawn_calls(source) == []
    target = tmp_path / rel
    target.parent.mkdir(parents=True)
    target.write_text(source + "\n\ndef _leak():\n    import subprocess\n    subprocess.Popen(['pytest'])\n",
                      encoding="utf-8")
    line = len((source + "\n\ndef _leak():\n    import subprocess\n").splitlines()) + 1
    assert offenders(tmp_path) == [f"{rel}:{line} subprocess.Popen"]


@pytest.mark.parametrize("source, call", [
    ("from subprocess import Popen as P\nP(['x'])\n", "subprocess.Popen"),
    ("import subprocess as sp\nsp.run(['x'])\n", "subprocess.run"),
    ("from flowgate.infra.process import process_runner as pr\npr.run_command('x', '.', 1, None)\n",
     "process_runner.run_command"),
    ("from flowgate.delivery.report.self_check import executor as ex\nex.spawn(['x'], '.', {}, 1, 'r')\n",
     "executor.spawn"),
    ("def f(backends):\n    backends.executor().spawn(['x'], '.', {}, 1, 'r')\n", "executor.spawn"),
])
def test_aliases_are_followed(source, call):
    assert [c for _, c in spawn_calls(source)] == [call]
