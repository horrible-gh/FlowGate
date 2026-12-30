"""Where the server starts processes.

* A command that FlowGate runs for a person or an AI goes through the command queue. Inside ``flowgate/`` a call of
  ``subprocess.Popen`` / ``subprocess.run`` / ``process_runner.run_command`` / ``executor.spawn`` (import aliases
  followed) is allowed only in the files of ``PERMITTED``: git internals, voice input, the terminal (pty), the AI
  CLI itself and provider checks, the help site build at the start, and the queue controller and executor.
* A remote git command (fetch, push, pull, ls-remote, clone) runs only through ``infra/git/command.py``'s
  ``_run_git``, which retries it: no other file runs one directly or calls ``_run_git_once``.

Violations that exist today are listed in ``allowlist/structure/`` and only shrink.
"""
import ast
from collections import Counter

import pytest

GIT, VOICE, TERMINAL, AI_CLI, CONTROLLER, HELP_SITE = "git", "voice", "terminal", "ai_cli", "controller", "help_site"
PERMITTED = {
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
    "ai/invoke/engine/oracle.py": GIT,
    "account/settings/system/service.py": GIT,
    "delivery/report/self_check/service.py": GIT,
    "workspace/voice/runtime.py": VOICE,
    "workspace/voice/service.py": VOICE,
    "workspace/voice/sherpa_runtime.py": VOICE,
    "workspace/terminal/pty.py": TERMINAL,
    "ai/invoke/engine/providers/cli.py": AI_CLI,
    "ai/providers/provider_probe.py": AI_CLI,
    "workspace/question/qa_routes.py": AI_CLI,
    "workspace/project/settings/env_vars_routes.py": AI_CLI,
    "account/settings/system/help_build.py": HELP_SITE,
    "infra/process/command_queue.py": CONTROLLER,
    "infra/process/process_runner.py": CONTROLLER,
    "delivery/report/self_check/executor.py": CONTROLLER,
    "delivery/report/self_check/supervisor.py": CONTROLLER,
    "infra/process/stdout_copy.py": CONTROLLER,
}
SUBPROCESS_START = {"Popen", "run"}
RUNNER = "flowgate.infra.process.process_runner"
EXECUTOR = "flowgate.delivery.report.self_check.executor"
SUBPROCESS_CALLS = {"run", "Popen", "call", "check_call", "check_output", "create_subprocess_exec"}
GIT_COMMAND = "flowgate/infra/git/command.py"


def spawn_calls(tree: ast.Module) -> list[tuple[int, str]]:
    """``(line, call)`` of every process start in one syntax tree."""
    modules = {"subprocess": set(), RUNNER: set(), EXECUTOR: set()}
    functions: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name in modules:
                    modules[alias.name].add(alias.asname or alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            for alias in node.names:
                bound, full = alias.asname or alias.name, f"{node.module}.{alias.name}"
                if full in modules:
                    modules[full].add(bound)
                elif node.module == "subprocess" and alias.name in SUBPROCESS_START:
                    functions[bound] = f"subprocess.{alias.name}"
                elif node.module == RUNNER and alias.name == "run_command":
                    functions[bound] = "process_runner.run_command"
                elif node.module == EXECUTOR and alias.name == "spawn":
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
            if func.attr in SUBPROCESS_START and name in modules["subprocess"]:
                found.append((node.lineno, f"subprocess.{func.attr}"))
            elif func.attr == "run_command" and name in modules[RUNNER] | {"process_runner"}:
                found.append((node.lineno, "process_runner.run_command"))
            elif func.attr == "spawn" and (name in modules[EXECUTOR] or (name and "executor" in name.lower())
                                           or (isinstance(owner, ast.Call) and "executor" in ast.unparse(owner.func).lower())):
                found.append((node.lineno, "executor.spawn"))
    return sorted(found)


def spawns_outside_permitted(sources, permitted=PERMITTED) -> dict[str, int]:
    """``{"<path under flowgate/>::<call>": number of calls}`` in files that are not permitted to start processes."""
    found: Counter = Counter()
    for path in sources.paths("flowgate/"):
        tree = sources.tree(path)
        if tree is not None and path[len("flowgate/"):] not in permitted:
            for _line, call in spawn_calls(tree):
                found[f"{path[len('flowgate/'):]}::{call}"] += 1
    return dict(found)


def remote_git_commands(sources) -> frozenset:
    """The remote git subcommands, read from the literal in ``infra/git/command.py`` (no server import)."""
    for node in ast.walk(sources.tree(GIT_COMMAND)):
        if isinstance(node, ast.Assign) and any(getattr(target, "id", "") == "REMOTE_GIT_COMMANDS" for target in node.targets):
            return frozenset(ast.literal_eval(node.value.args[0]))
    raise AssertionError("REMOTE_GIT_COMMANDS is not a literal in infra/git/command.py")


def remote_git_misuse(path: str, tree: ast.Module, remote: frozenset) -> dict[str, int]:
    """``{"<path>::<kind>": count}``: direct runs of a remote git command and calls of ``_run_git_once``."""
    found: Counter = Counter()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", None)
        if name == "_run_git_once":
            found[f"{path}::_run_git_once"] += 1
        if name in SUBPROCESS_CALLS and node.args:
            words = [item.value for item in ast.walk(node.args[0]) if isinstance(item, ast.Constant) and isinstance(item.value, str)]
            if "git" in words and set(words) & remote:
                found[f"{path}::remote git without _run_git"] += 1
    return dict(found)


def test_processes_start_only_in_permitted_files(sources, ratchet):
    ratchet.check("process_spawning", spawns_outside_permitted(sources))


def test_every_permitted_file_still_starts_a_process(sources):
    stale = [name for name in PERMITTED
             if f"flowgate/{name}" not in sources.text or not spawn_calls(sources.tree(f"flowgate/{name}"))]

    assert stale == []


def test_remote_git_commands_run_only_through_the_common_runner(sources, ratchet):
    remote = remote_git_commands(sources)
    found: dict[str, int] = {}
    for path in sources.paths("flowgate/"):
        tree = sources.tree(path)
        if tree is not None and path != GIT_COMMAND:
            found.update(remote_git_misuse(path, tree, remote))

    assert {"fetch", "push"} <= remote
    ratchet.check("remote_git_commands", found)


def spawns_in(text: str) -> list[str]:
    return [call for _line, call in spawn_calls(ast.parse(text))]


@pytest.mark.parametrize("text, calls", [
    ("import subprocess\nsubprocess.Popen(['x'])\n", ["subprocess.Popen"]),
    ("import subprocess as sp\nsp.run(['x'])\n", ["subprocess.run"]),
    ("from subprocess import run as go\ngo(['x'])\n", ["subprocess.run"]),
    ("from flowgate.infra.process import process_runner\nprocess_runner.run_command('x')\n", ["process_runner.run_command"]),
    ("from flowgate.infra.process.process_runner import run_command as rc\nrc('x')\n", ["process_runner.run_command"]),
    ("def go(executor):\n    executor.spawn('x')\n", ["executor.spawn"]),
    ("import subprocess\nsubprocess.check_output(['x'])\n", []),
    ("import os\nos.system('x')\n", []),
])
def test_process_starts_are_found_under_the_names_they_are_imported_as(text, calls):
    assert spawns_in(text) == calls


def test_spawn_in_a_file_that_is_not_permitted_is_reported_with_its_path(tmp_path, sources):
    server = tmp_path / "flowgate" / "card_commands"
    server.mkdir(parents=True)
    (server / "leak.py").write_text("import subprocess\n\n\ndef go():\n    subprocess.Popen(['pytest'])\n", encoding="utf-8")
    (server / "ok.py").write_text("import subprocess\nsubprocess.run(['git'])\n", encoding="utf-8")

    found = spawns_outside_permitted(type(sources)(tmp_path), permitted={"card_commands/ok.py": GIT})

    assert found == {"card_commands/leak.py::subprocess.Popen": 1}


REMOTE = frozenset({"fetch", "push"})


@pytest.mark.parametrize("text, kinds", [
    ("import subprocess\nsubprocess.run(['git', 'fetch', 'origin'])\n", ["remote git without _run_git"]),
    ("import subprocess\nsubprocess.run(['git', 'status'])\n", []),
    ("import subprocess\nsubprocess.run(['pytest', 'fetch'])\n", []),
    ("def go(command):\n    command._run_git_once(['status'])\n", ["_run_git_once"]),
    ("def go(command):\n    command._run_git(['fetch'])\n", []),
])
def test_remote_git_misuse_is_found(text, kinds):
    found = remote_git_misuse("m.py", ast.parse(text), REMOTE)

    assert sorted(found) == [f"m.py::{kind}" for kind in kinds]
