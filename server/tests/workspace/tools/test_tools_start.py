"""What the start of the server does with installed tools: PATH, ``system_paths``, AI providers, and starting anyway."""
import json
import os
import subprocess
import sys

import pytest

from flowgate.account.settings.ai import service as ai_settings
from flowgate.infra.git import command
from flowgate.infra.process import process_runner
from flowgate.workspace.project.repository import env_vars, system_paths
from flowgate.workspace.tools import providers
from testkit import seed

pytestmark = pytest.mark.skipif(os.name == "nt", reason="the fake tools are shell scripts")


def registered() -> list[dict]:
    return ai_settings.get_system_settings(include_catalog=False)["providers"]


def drop_providers() -> None:
    """A person deletes every AI provider in the AI settings."""
    ai_settings.save_system_settings([], None, None)


def path_entries() -> list[str]:
    return os.environ["PATH"].split(os.pathsep)


def test_tools_of_the_wizard_join_both_paths_once(tools_server):
    world = tools_server.world
    world.offer_git()
    world.install("git", "claude")

    for _ in range(2):
        tools_server.restart()

    tools = world.tools_dir
    folders = [str(tools / "node" / "bin"), str(tools / "claude" / "node_modules" / ".bin"), str(tools / "git" / "cmd")]
    assert tools_server.path_at_bootstrap == [str(world.bin), *folders]
    assert path_entries() == [str(world.bin), *folders]
    assert system_paths.list_dirs() == folders
    assert tools_server.service.snapshot()["startup_errors"] == []


def test_git_that_only_flowgate_has_is_found_by_the_server(tools_server):
    tools_server.world.offer_git()
    tools_server.world.install("git")
    os.environ["PATH"] = str(tools_server.world.bin)
    assert command.git_available() is False

    tools_server.restart()

    done = command._run_git(["--version"])
    assert (done.returncode, done.stdout.strip()) == (0, "git version 2.56.1.windows.2")


def test_installed_ai_tools_become_providers_with_the_commands_of_the_catalog(tools_server):
    tools_server.world.install("claude", "codex", "gemini")

    for _ in range(2):
        tools_server.restart()

    found = registered()
    assert [(row["kind"], row["name"], row["enabled"]) for row in found] == [
        ("claude", "Claude Code (CLI)", True), ("codex", "Codex (CLI)", True), ("gemini", "Gemini (CLI)", True)]
    assert [row["cli_command"] for row in found] == [
        providers.default_cli_command(ai_settings, "claude"), providers.default_cli_command(ai_settings, "codex"),
        "agy --output-format stream-json --dangerously-skip-permissions --model gemini-3.8-flash-medium "
        "--print-timeout 30m"]
    assert found[2]["cli_command"] == ai_settings.compose_cli_preset("gemini")["cli_command"]
    assert [ai_settings.has_permission_skip(row["kind"], row["cli_command"]) for row in found] == [False, False, True]


def test_provider_with_the_same_command_is_not_added_again(tools_server):
    command_line = providers.default_cli_command(ai_settings, "claude")
    seed.providers.register_provider(name="By hand", kind="claude", cli_command=command_line)
    tools_server.world.install("claude")

    tools_server.restart()

    assert [row["name"] for row in registered()] == ["By hand"]
    drop_providers()
    tools_server.restart()
    assert registered() == []


@pytest.mark.parametrize("tool", ["claude", "gemini"])
def test_deleted_provider_does_not_come_back(tools_server, tool):
    tools_server.world.install(tool)
    tools_server.restart()
    assert len(registered()) == 1

    drop_providers()
    tools_server.restart()
    tools_server.world.install(tool, reinstall=True)
    tools_server.restart()

    assert registered() == []
    assert tools_server.world.installed_json()["tools"][tool]["provider_registered"] is True


def test_python_packages_reach_ai_runs_after_a_restart_and_no_other_command(tools_server):
    tools_server.world.install("excel")

    tools_server.restart()

    folder = str(tools_server.world.tools_dir / "python")
    assert process_runner.child_env(policy=process_runner.CHILD_ENV_POLICY_CLI)["PYTHONPATH"] == folder
    assert folder not in process_runner.child_env().get("PYTHONPATH", "")
    assert registered() == [] and system_paths.list_dirs() == []


@pytest.mark.parametrize("source", ["registered", "explicit"])
@pytest.mark.parametrize("ending", ["", "raise RuntimeError('broken')\n"])
def test_python_of_an_ai_run_finds_the_packages_behind_another_sitecustomize(tools_server, source, ending):
    tools_server.world.install("excel", "browser")
    tools_server.restart()
    other = tools_server.world.folder / "other"
    other.mkdir()
    (other / "sitecustomize.py").write_text("import sys\nsys.seen = __file__\n" + ending, encoding="utf-8")
    own = {"PYTHONPATH": str(other)}
    if source == "registered":
        env_vars.create({"name": "PYTHONPATH", "value": str(other)})
        own = None
    show = "import sys, openpyxl, playwright; print(sys.seen, openpyxl.OWNER, playwright.__file__)"

    env = process_runner.child_env(own, policy=process_runner.CHILD_ENV_POLICY_CLI)
    done = subprocess.run([sys.executable, "-c", show], env=env, capture_output=True, text=True, timeout=50)

    playwright = tools_server.world.tools_dir / "browser" / "lib" / "playwright" / "__init__.py"
    assert (done.returncode, done.stdout.split()) == (
        0, [str(other / "sitecustomize.py"), "flowgate", str(playwright)]), done.stderr
    assert ("broken" in done.stderr) == bool(ending)


@pytest.mark.parametrize("moment", ["before", "after"])
def test_provider_that_cannot_be_noted_is_not_kept_and_comes_once(tools_server, moment):
    tools_server.world.install("claude")
    tools_server.refuse_provider_mark(moment)

    tools_server.restart()

    assert registered() == [] and tools_server.service.snapshot()["startup_errors"] == ["ai_providers"]
    assert tools_server.world.installed_json()["tools"]["claude"].get("provider_registered") is not True
    tools_server.refuse_provider_mark(None)
    tools_server.restart()
    assert [row["kind"] for row in registered()] == ["claude"]
    drop_providers()
    tools_server.restart()
    assert registered() == []


def test_removal_cut_off_by_a_server_exit_is_finished_at_the_next_start(tools_server):
    tools_server.world.install("claude")
    tools_server.restart()
    assert len(system_paths.list_dirs()) == 2
    tools_server.world.engine.remove_tool(tools_server.world.data_dir, "claude")

    tools_server.restart()

    assert system_paths.list_dirs() == [str(tools_server.world.tools_dir / "node" / "bin")]


def test_ai_tool_of_the_computer_is_not_registered(tools_server):
    tools_server.world.system("claude", "2.0.0 (Claude Code)")
    tools_server.world.install("claude")

    tools_server.restart()

    assert registered() == [] and system_paths.list_dirs() == []


def test_without_installed_json_nothing_changes(tools_server):
    tools_server.world.install("claude")
    (tools_server.world.tools_dir / "installed.json").unlink()

    tools_server.restart()

    assert path_entries() == [str(tools_server.world.bin)]
    assert system_paths.list_dirs() == [] and registered() == []
    assert tools_server.service.snapshot()["startup_errors"] == []


@pytest.mark.parametrize("content", ["", "{broken", "[]", '{"tools": 3}'])
def test_damaged_installed_json_registers_no_provider_and_the_server_starts(tools_server, client, content):
    tools_server.world.install("claude")
    (tools_server.world.tools_dir / "installed.json").write_text(content, encoding="utf-8")

    tools_server.restart()

    body = client.get("/api/v1/system/tools").json()
    assert (body["ok"], body["startup_errors"]) == (True, ["ai_providers"])
    assert registered() == [] and len(system_paths.list_dirs()) == 2


def test_failed_step_is_reported_until_it_succeeds(tools_server, client):
    tools_server.world.install("claude")
    tools_server.refuse_system_paths()

    tools_server.restart()

    assert client.get("/api/v1/system/tools").json()["startup_errors"] == ["system_paths"]
    assert [row["kind"] for row in registered()] == ["claude"]
    tools_server.refuse_system_paths(False)
    tools_server.restart()
    assert client.get("/api/v1/system/tools").json()["startup_errors"] == []
    assert len(system_paths.list_dirs()) == 2


def test_replacement_cut_off_by_a_server_exit_is_put_back_before_path_is_read(tools_server):
    world = tools_server.world
    world.offer_git()
    world.install("git")
    world.at_step("moved away", world.copy_disk)
    world.install("git", reinstall=True)
    world.restart_from_copy()
    assert not (world.tools_dir / "git").exists()

    tools_server.restart()

    assert path_entries()[-1] == str(world.tools_dir / "git" / "cmd")
    assert json.loads((world.tools_dir / "installed.json").read_text(encoding="utf-8"))["tools"]["git"]["managed"] is True
