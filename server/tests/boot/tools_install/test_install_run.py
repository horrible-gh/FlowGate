"""Install jobs from start to end: what is installed, in which order, and what one failure leaves for the others."""
import os

import pytest

import tools_install
from testkit import wait

pytestmark = pytest.mark.skipif(os.name == "nt", reason="the fake tools are shell scripts")

DEBIAN = 'ID=ubuntu\nID_LIKE="debian"\n'
REDHAT = 'ID="rocky"\nID_LIKE="rhel centos fedora"\n'
ALPINE = 'NAME="Alpine Linux"\nID=alpine\n'


def test_ai_tools_are_installed_with_their_own_node(installer):
    items = installer.install("claude", "codex")

    assert [(name, item["state"], item["stage"]) for name, item in items.items()] == [
        ("node", "done", "done"), ("claude", "done", "done"), ("codex", "done", "done")]
    assert (items["node"]["received"], items["claude"]["received"]) == (items["node"]["total"], None)
    claude = installer.view("claude")
    assert (claude["state"], claude["version"], claude["managed"], claude["can_remove"]) == ("installed", "2.0.1", True, True)
    assert claude["path"] == str(installer.tools_dir / "claude" / "node_modules" / ".bin" / "claude")
    assert installer.view("codex")["path"].startswith(str(installer.tools_dir / "codex"))
    assert installer.view("node")["version"] == "20.1.0"
    assert os.path.islink(installer.tools_dir / "node" / "bin" / "npm")


def test_npm_gets_the_package_and_its_node_but_no_server_settings(installer, monkeypatch):
    monkeypatch.setenv("FLOWGATE_INSTALL_ENV_FILE", "/data/server.env")
    monkeypatch.setenv("DB_PASSWORD", "hidden")

    installer.install("claude")

    call = installer.calls()[0]
    assert call["args"][0] == "install" and call["args"][-1] == "@anthropic-ai/claude-code@latest"
    assert not {"--ignore-scripts", "--omit=optional"} & set(call["args"])
    assert call["node"] == str(installer.tools_dir / "node" / "bin" / "node")
    assert not [name for name in call["env"] if name.startswith(("FLOWGATE_", "DB_", "SECRET_KEY"))]


def test_log_keeps_the_last_lines_without_secrets(installer):
    item = installer.install("claude")["claude"]

    text = "\n".join(item["log_tail"])
    assert "registry.test/claude" in text
    assert "very-secret" not in text and "user:pw" not in text
    assert len(item["log_tail"]) <= 40


def test_recent_node_of_the_computer_is_used(installer):
    installer.system("node", "v22.3.0")
    installer.system_npm()

    items = installer.install("claude")

    assert list(items) == ["claude"] and items["claude"]["state"] == "done"
    node = installer.view("node")
    assert (node["state"], node["version"], node["can_install"], node["can_remove"]) == ("system", "22.3.0", False, False)


def test_node_without_npm_does_not_count(installer):
    installer.system("node", "v22.3.0")

    assert list(installer.install("codex")) == ["node", "codex"]


@pytest.mark.parametrize("tool, installed", [("codex", ["codex"]), ("claude", ["node", "claude"])])
def test_minimum_node_version_is_the_one_of_the_chosen_tool(installer, tool, installed):
    installer.system("node", "v16.20.0")
    installer.system_npm()

    assert list(installer.install(tool)) == installed


def test_tool_of_the_computer_is_left_alone(installer):
    installer.system("claude", "1.9.0 (Claude Code)")

    items = installer.install("claude", reinstall=True)

    assert items["claude"]["state"] == "done" and installer.calls() == []
    view = installer.view("claude")
    assert (view["state"], view["version"], view["managed"], view["can_install"], view["can_remove"]) == (
        "system", "1.9.0", False, False, False)


def test_failed_node_fails_the_ai_tools_without_trying_them(installer):
    installer.server.files.clear()

    items = installer.install("node", "claude", "codex")

    assert [item["error"] for item in items.values()] == ["download_failed", "node_failed", "node_failed"]
    assert installer.calls() == []
    assert (installer.view("claude")["state"], installer.view("claude")["error"]) == ("failed", "node_failed")


def test_one_failed_tool_does_not_stop_the_next(installer):
    installer.npm_mode("claude", "fail")

    job = installer.finish(tools_install.start_install(installer.data_dir, ["claude", "codex"]))

    assert job["state"] == "failed" and job["cancellable"] is False
    assert [(item["tool"], item["error"]) for item in job["items"]] == [
        ("node", None), ("claude", "npm_failed"), ("codex", None)]


@pytest.mark.parametrize("mode, error", [("fail", "npm_failed"), ("broken", "test_failed")])
def test_failed_reinstall_keeps_the_working_tool(installer, mode, error):
    installer.install("claude")
    installer.npm_version("claude", "3.0.0 (Claude Code)")
    installer.npm_mode("claude", mode)

    items = installer.install("claude", reinstall=True)

    assert items["claude"]["error"] == error
    view = installer.view("claude")
    assert (view["state"], view["version"], view["error"]) == ("installed", "2.0.1", error)
    assert os.access(view["path"], os.X_OK)


def test_reinstall_replaces_the_tool_and_clears_the_failure(installer):
    installer.npm_mode("claude", "fail")
    installer.install("claude")
    installer.npm_mode("claude", "ok")
    installer.install("claude")
    installer.npm_version("claude", "3.0.0 (Claude Code)")

    assert installer.install("claude")["claude"]["state"] == "done"
    assert installer.view("claude")["version"] == "2.0.1"
    installer.install("claude", reinstall=True)

    assert (installer.view("claude")["version"], installer.view("claude")["error"]) == ("3.0.0", None)


def test_folder_in_use_is_reported_and_kept(installer):
    installer.install("claude")
    installer.lock_folders()

    assert installer.install("claude", reinstall=True)["claude"]["error"] == "in_use"
    assert installer.view("claude")["state"] == "installed"


def test_newer_catalog_version_is_offered_and_installed(installer):
    installer.install("node")
    assert installer.view("node")["update_version"] is None

    installer.offer_node("20.10.0")
    assert installer.view("node")["update_version"] == "20.10.0"
    installer.install("node")

    assert (installer.view("node")["version"], installer.view("node")["update_version"]) == ("20.10.0", None)


def test_older_catalog_version_is_no_update(installer):
    installer.install("node")
    installer.offer_node("20.0.9")

    assert installer.view("node")["update_version"] is None


def test_second_install_is_refused_while_one_runs(installer):
    installer.server.hold_at = 10
    job = tools_install.start_install(installer.data_dir, ["node"])

    for tools in (["codex"], []):
        with pytest.raises(tools_install.ToolsError) as refused:
            tools_install.start_install(installer.data_dir, tools)
        assert (refused.value.code, refused.value.status) == ("install_busy", 409)
    with pytest.raises(tools_install.ToolsError) as refused:
        tools_install.remove_tool(installer.data_dir, "node")
    assert refused.value.code == "install_busy"

    installer.server.gate.set()
    assert installer.finish(job)["state"] == "done"


def test_cancel_ends_the_processes_npm_started(installer):
    installer.install("node")
    installer.npm_mode("claude", "hang")
    job = tools_install.start_install(installer.data_dir, ["claude", "codex"])
    wait.until(installer.npm_child_started, timeout=20)
    assert installer.npm_child_running()

    assert tools_install.cancel_install(job["id"])["cancellable"] is False

    done = installer.finish(job)
    assert done["state"] == "cancelled" and {item["state"] for item in done["items"]} == {"cancelled"}
    assert not installer.npm_child_running()
    assert installer.view("claude")["state"] == "missing"


def test_git_archive_is_installed_where_the_catalog_has_one(installer):
    installer.offer_git()

    assert installer.install("git")["git"]["state"] == "done"

    git = installer.view("git")
    assert (git["state"], git["version"], git["managed"], git["update_version"]) == ("installed", "2.56.1.2", True, None)
    assert git["path"] == str(installer.tools_dir / "git" / "cmd" / "git")


@pytest.mark.parametrize("tool, command, version", [("git", "git", "2.40.1"), ("libreoffice", "soffice", "24.2.7.2")])
@pytest.mark.parametrize("distribution, manager, steps", [
    (DEBIAN, "apt-get", [["update"], ["install", "-y"]]),
    (REDHAT, "dnf", [["install", "-y"]]),
    (ALPINE, "apk", [["update"], ["add"]])])
def test_tool_comes_from_the_package_manager_on_linux(installer, distribution, manager, steps, tool, command, version):
    installer.linux(distribution)
    assert (installer.view(tool)["can_install"], installer.view(tool)["guide"]) == (True, None)

    item = installer.install(tool)[tool]

    assert (item["state"], item["received"]) == ("done", None)
    assert [(call["command"], call["args"]) for call in installer.calls()] == [
        (manager, step if step == ["update"] else [*step, tool]) for step in steps]
    view = installer.view(tool)
    assert (view["state"], view["version"], view["path"]) == ("system", version, str(installer.bin / command))
    assert (view["managed"], view["can_install"], view["can_remove"], view["guide"]) == (False, False, False, None)
    assert tools_install.path_dirs(installer.data_dir) == []


def test_package_manager_runs_with_sudo_that_needs_no_password(installer):
    installer.linux(DEBIAN, administrator=False)
    installer.allow_sudo()

    assert installer.install("libreoffice")["libreoffice"]["state"] == "done"

    manager = installer.bin / "apt-get"
    assert installer.sudo_calls() == ["true", f"{manager} update", f"{manager} install -y libreoffice"]


def test_office_in_the_folder_of_its_installer_is_found(installer):
    path = installer.office_folder()

    office = installer.view("libreoffice")

    assert (office["state"], office["version"], office["path"]) == ("system", "25.8.1.1", str(path))
    assert installer.install("libreoffice")["libreoffice"]["state"] == "done" and installer.calls() == []


def test_office_without_a_version_is_there_all_the_same(installer):
    installer.system("soffice", "no answer")

    assert (installer.view("libreoffice")["state"], installer.view("libreoffice")["version"]) == ("system", None)


def test_failed_package_manager_is_reported(installer):
    installer.linux(DEBIAN)
    installer.break_package_manager()

    assert installer.install("git")["git"]["error"] == "package_manager_failed"


def test_package_without_administrator_rights_is_not_tried(installer):
    installer.linux(DEBIAN, administrator=False)

    items = installer.install("git", "libreoffice")

    assert [item["error"] for item in items.values()] == ["manual_required"] * 2 and installer.calls() == []
