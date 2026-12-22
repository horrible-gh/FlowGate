"""What the tool installer remembers and reports: ``installed.json``, interrupted jobs, removal, PATH and login commands."""
import ast
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import tools_install
from testkit import wait

pytestmark = pytest.mark.skipif(os.name == "nt", reason="the fake tools are shell scripts")

SERVER = Path(tools_install.__file__).resolve().parent


def path_entries() -> list[str]:
    return os.environ["PATH"].split(os.pathsep)


def refusal(call, *args) -> tuple:
    with pytest.raises(tools_install.ToolsError) as refused:
        call(*args)
    return refused.value.code, refused.value.status


def test_module_imports_only_the_standard_library():
    tree = ast.parse((SERVER / "tools_install.py").read_text(encoding="utf-8"))
    names = {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
    names |= {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
    assert {name.split(".")[0] for name in names} <= set(sys.stdlib_module_names)

    code = "import sys, tools_install; sys.exit(bool({'config', 'flowgate'} & set(sys.modules)))"
    assert subprocess.run([sys.executable, "-c", code], cwd=SERVER, timeout=60,
                          env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}).returncode == 0


def test_shipped_catalog_pins_every_archive():
    catalog = json.loads((SERVER / "tools_catalog.json").read_text(encoding="utf-8"))

    assert {tool: sorted(entry["builds"]) for tool, entry in catalog.items()} == {
        "git": ["windows-x64"], "node": ["linux-arm64", "linux-x64", "windows-x64"]}
    for entry in catalog.values():
        for build in entry["builds"].values():
            assert build["url"].startswith("https://") and build["url"].endswith("/" + build["filename"])
            assert re.fullmatch(r"[0-9a-f]{64}", build["sha256"]) and build["size_bytes"] > 0


def test_snapshot_of_a_new_computer_has_the_agreed_shape(installer):
    shot = tools_install.snapshot(installer.data_dir)

    assert (shot["data_dir"], shot["tools_dir"], shot["install"]) == (
        str(installer.data_dir), str(installer.tools_dir), None)
    assert isinstance(shot["in_container"], bool)
    assert [(row["tool"], row["state"]) for row in shot["tools"]] == [
        ("git", "missing"), ("node", "missing"), ("claude", "missing"), ("codex", "missing"), ("gemini", "manual")]
    assert set(shot["tools"][0]) == {
        "tool", "state", "version", "path", "managed", "can_install", "can_remove", "update_version", "skipped",
        "error", "manual_command", "login_command"}
    assert [row["can_install"] for row in shot["tools"][1:]] == [True, True, True, False]
    assert not installer.tools_dir.exists()


def test_job_has_the_agreed_shape(installer):
    job = installer.finish(tools_install.start_install(installer.data_dir, ["node"]))

    assert set(job) == {"id", "state", "cancellable", "items"}
    assert set(job["items"][0]) == {"tool", "stage", "state", "received", "total", "error", "log_tail"}
    assert tools_install.snapshot(installer.data_dir)["install"] == job
    json.dumps(job)


def test_gemini_is_only_looked_up(installer):
    installer.system("agy", "agy 1.4.2")

    gemini = installer.view("gemini")
    assert (gemini["state"], gemini["version"], gemini["can_install"], gemini["can_remove"]) == ("system", "1.4.2", False, False)
    assert refusal(tools_install.start_install, installer.data_dir, ["gemini"]) == ("unknown_tool", 422)


def test_only_known_tool_names_are_accepted(installer):
    assert refusal(tools_install.start_install, installer.data_dir, ["node; reboot"]) == ("unknown_tool", 422)
    assert refusal(tools_install.start_install, installer.data_dir, [], ["vim"]) == ("unknown_tool", 422)
    assert refusal(tools_install.remove_tool, installer.data_dir, "../data") == ("unknown_tool", 422)
    assert refusal(tools_install.get_install, installer.data_dir, "nothing") == ("install_not_found", 404)


def test_skipped_tools_are_recorded_until_they_are_chosen(installer):
    job = tools_install.start_install(installer.data_dir, [], skipped=["git", "claude", "gemini"])

    assert (job["state"], job["items"]) == ("done", [])
    assert [row["skipped"] for row in tools_install.snapshot(installer.data_dir)["tools"]] == [True, False, True, False, True]
    installer.install("claude")
    assert installer.view("claude")["skipped"] is False and installer.view("git")["skipped"] is True


@pytest.mark.parametrize("content", [None, "", "{broken", "[]", '{"tools": 3}', '{"tools": {"node": "x", "claude": {"version": 5}}}'])
def test_missing_or_broken_installed_json_is_no_error(installer, content):
    installer.install("claude")
    path = installer.tools_dir / "installed.json"
    path.unlink()
    if content is not None:
        path.write_text(content, encoding="utf-8")

    claude = installer.view("claude")

    assert (claude["state"], claude["version"], claude["error"]) == ("installed", "2.0.1", None)
    installer.install("claude", reinstall=True)
    assert installer.installed_json()["tools"]["claude"]["version"] == "2.0.1"


def test_fields_of_others_in_installed_json_survive(installer):
    installer.install("claude")
    data = installer.installed_json()
    data["note"], data["tools"]["claude"]["provider_registered"] = {"a": 1}, True
    (installer.tools_dir / "installed.json").write_text(json.dumps(data), encoding="utf-8")

    installer.install("claude", reinstall=True)
    tools_install.remove_tool(installer.data_dir, "claude")

    data = installer.installed_json()
    assert data["note"] == {"a": 1}
    assert data["tools"]["claude"] == {"version": None, "path": None, "managed": False, "error": None, "skipped": False,
                                       "provider_registered": True}


def test_job_cut_off_by_a_restart_is_failed_and_can_be_repeated(installer):
    installer.server.hold_at = 50
    job = tools_install.start_install(installer.data_dir, ["node", "claude"])
    after_restart = installer.folder / "after-restart"
    (after_restart / "tools").mkdir(parents=True)
    # What a server that ended here leaves on disk, seen from a data folder without a live job.
    shutil.copy(installer.tools_dir / "install.json", after_restart / "tools" / "install.json")
    installer.server.gate.set()
    installer.finish(job)
    installer.server.hold_at = None

    found = tools_install.get_install(after_restart, job["id"])

    assert (found["state"], found["cancellable"]) == ("failed", False)
    assert [(item["state"], item["error"]) for item in found["items"]] == [("failed", "interrupted")] * 2
    rows = tools_install.snapshot(after_restart)["tools"]
    assert [row["error"] for row in rows if row["tool"] in ("node", "claude")] == ["interrupted"] * 2
    again = tools_install.start_install(after_restart, ["node"])
    wait.until(lambda: not tools_install.is_busy(), timeout=30)
    assert tools_install.get_install(after_restart, again["id"])["state"] == "done"


def test_node_stays_while_an_ai_tool_needs_it(installer):
    installer.install("claude")

    assert installer.view("node")["can_remove"] is False
    assert refusal(tools_install.remove_tool, installer.data_dir, "node") == ("needed_by_ai_tools", 409)

    tools_install.remove_tool(installer.data_dir, "claude")
    tools_install.remove_tool(installer.data_dir, "node")
    assert [installer.view(tool)["state"] for tool in ("node", "claude")] == ["missing", "missing"]
    assert tools_install.path_dirs(installer.data_dir) == []


def test_only_installed_tools_that_are_not_in_use_are_removed(installer):
    installer.system("codex", "codex-cli 0.1.0")
    assert refusal(tools_install.remove_tool, installer.data_dir, "codex") == ("not_managed", 409)
    installer.install("claude")
    installer.lock_folders()

    assert refusal(tools_install.remove_tool, installer.data_dir, "claude") == ("in_use", 409)
    assert installer.view("claude")["state"] == "installed"


def test_path_is_unchanged_without_installed_tools(installer, monkeypatch):
    monkeypatch.setenv("PATH", f"{installer.bin}::/opt/x:")

    tools_install.apply_process_path(installer.data_dir)

    assert os.environ["PATH"] == f"{installer.bin}::/opt/x:"


def test_installed_tools_join_path_once_behind_the_computer(installer):
    installer.offer_git()
    installer.install("git", "claude")

    for _ in range(3):
        tools_install.apply_process_path(installer.data_dir)

    tools = installer.tools_dir
    folders = [str(tools / "node" / "bin"), str(tools / "claude" / "node_modules" / ".bin"), str(tools / "git" / "cmd")]
    assert tools_install.path_dirs(installer.data_dir) == folders
    assert path_entries() == [str(installer.bin), *folders]


def test_tools_of_a_data_folder_chosen_earlier_do_not_count(installer):
    installer.install("claude")
    other = installer.folder / "other-data"

    assert [row["state"] for row in tools_install.snapshot(other)["tools"]] == ["missing"] * 4 + ["manual"]

    tools_install.apply_process_path(other)
    assert path_entries() == [str(installer.bin)]


def test_own_node_comes_before_an_old_node_of_the_computer(installer):
    installer.system("node", "v16.20.0")
    installer.system_npm()

    installer.install("claude")

    assert path_entries()[:2] == [str(installer.tools_dir / "node" / "bin"), str(installer.bin)]
    assert installer.view("node")["state"] == "installed"


def test_login_command_works_in_a_terminal_without_the_tools(installer):
    installer.install("claude", "codex")

    node = installer.tools_dir / "node" / "bin"
    claude, codex = installer.view("claude"), installer.view("codex")
    assert claude["login_command"] == f'PATH={node}:"$PATH" {claude["path"]} auth login'
    assert codex["login_command"] == f'PATH={node}:"$PATH" {codex["path"]} login'


def test_login_command_leaves_out_node_when_the_computer_has_one(installer):
    installer.system("node", "v22.3.0")
    installer.system_npm()
    installer.install("codex")

    assert installer.view("codex")["login_command"] == installer.view("codex")["path"] + " login"
    assert installer.view("git")["login_command"] is None


@pytest.mark.parametrize("tool, arguments", [("claude", "auth login"), ("codex", "login")])
def test_login_command_names_the_own_node_when_the_node_of_the_computer_has_no_npm(installer, tool, arguments):
    installer.system("node", "v22.3.0")
    installer.install(tool)

    view, node = installer.view(tool), installer.tools_dir / "node" / "bin"
    assert view["login_command"] == f'PATH={node}:"$PATH" {view["path"]} {arguments}'


def test_login_command_follows_the_minimum_of_each_tool(installer):
    installer.system("node", "v16.20.0")
    installer.system_npm()
    installer.install("claude", "codex")

    assert installer.view("claude")["login_command"].startswith("PATH=")
    assert installer.view("codex")["login_command"] == installer.view("codex")["path"] + " login"


def test_default_data_folder_is_the_one_of_the_install_app(monkeypatch, tmp_path):
    monkeypatch.setenv("FLOWGATE_STORAGE_DIR", str(tmp_path))
    assert tools_install.default_data_dir() == tmp_path
    monkeypatch.delenv("FLOWGATE_STORAGE_DIR")
    assert tools_install.default_data_dir() == SERVER.parent / "storage"
