"""Replacing an installed tool: the folder and its record change together or not at all, also after write errors,
a server that ends in between, and a cancel at any moment."""
import json
import os
import subprocess

import pytest

import tools_install
from testkit import wait

pytestmark = pytest.mark.skipif(os.name == "nt", reason="the fake tools are shell scripts")

OLD, NEW = "2.0.1 (Claude Code)", "3.0.0 (Claude Code)"


def disk_full():
    raise OSError(28, "No space left on device")


def claude_on_disk(installer) -> tuple:
    """``(state, recorded version, error, what the installed file itself answers)``."""
    view = installer.view("claude")
    answer = subprocess.run([view["path"]], capture_output=True, text=True, timeout=20).stdout.strip()
    assert installer.installed_json()["tools"]["claude"]["version"] == view["version"]
    return view["state"], view["version"], view["error"], answer


def cancel_action(installer, seen: list):
    """Asks for a cancel from inside the job and notes ``cancellable`` and the answer."""
    def cancel():
        job_id = json.loads((installer.tools_dir / "install.json").read_text(encoding="utf-8"))["id"]
        seen.append(tools_install.get_install(installer.data_dir, job_id)["cancellable"])
        try:
            tools_install.cancel_install(job_id)
            seen.append("accepted")
        except tools_install.ToolsError as refused:
            seen.append(refused.code)
    return cancel


@pytest.fixture
def replacing(installer):
    """Claude 2.0.1 is installed and npm now offers 3.0.0."""
    installer.install("claude")
    installer.npm_version("claude", NEW)
    return installer


@pytest.mark.parametrize("step", ["announced", "moved away", "in place", "recording", "recorded"])
def test_write_error_brings_the_old_tool_and_its_record_back(replacing, step):
    replacing.at_step(step, disk_full)

    item = replacing.install("claude", reinstall=True)["claude"]

    assert (item["state"], item["error"]) == ("failed", "write_failed")
    assert claude_on_disk(replacing) == ("installed", "2.0.1", "write_failed", OLD)
    assert list((replacing.tools_dir / ".old").glob("*.json")) == []
    assert replacing.install("claude", reinstall=True)["claude"]["state"] == "done"
    assert claude_on_disk(replacing) == ("installed", "3.0.0", None, NEW)


@pytest.mark.parametrize("step", ["announced", "moved away", "in place", "recorded"])
def test_server_that_ends_while_replacing_finds_the_old_tool_again(replacing, step):
    replacing.at_step(step, replacing.copy_disk)
    replacing.install("claude", reinstall=True)
    assert claude_on_disk(replacing) == ("installed", "3.0.0", None, NEW)

    replacing.restart_from_copy()

    assert tools_install.snapshot(replacing.data_dir)["install"]["state"] == "failed"
    assert claude_on_disk(replacing) == ("installed", "2.0.1", "interrupted", OLD)
    assert replacing.install("claude", reinstall=True)["claude"]["state"] == "done"
    assert claude_on_disk(replacing) == ("installed", "3.0.0", None, NEW)


def test_server_that_ends_after_the_last_tool_keeps_the_new_one(replacing):
    replacing.at_step("finished", replacing.copy_disk)
    replacing.install("claude", reinstall=True)

    replacing.restart_from_copy()

    assert tools_install.snapshot(replacing.data_dir)["install"]["state"] == "done"
    assert claude_on_disk(replacing) == ("installed", "3.0.0", None, NEW)


@pytest.mark.parametrize("step", ["in place", "recorded"])
def test_first_install_cut_off_before_it_counts_leaves_nothing_behind(installer, step):
    installer.install("node")
    installer.at_step(step, installer.copy_disk)
    installer.install("claude")

    installer.restart_from_copy()

    view = installer.view("claude")
    assert (view["state"], view["version"], view["path"], view["error"]) == ("failed", None, None, "interrupted")
    record = installer.installed_json()["tools"]["claude"]
    assert (record["version"], record["path"], record["managed"]) == (None, None, False)
    assert not (installer.tools_dir / "claude").exists()


def test_old_tool_that_cannot_come_back_at_once_comes_back_later(replacing):
    def locked_and_full():
        replacing.lock_folders()
        disk_full()

    replacing.at_step("in place", locked_and_full)
    assert replacing.install("claude", reinstall=True)["claude"]["error"] == "write_failed"
    with pytest.raises(tools_install.ToolsError) as refused:
        tools_install.start_install(replacing.data_dir, ["codex"])
    assert refused.value.code == "in_use"

    replacing.lock_folders(False)

    assert claude_on_disk(replacing) == ("installed", "2.0.1", "write_failed", OLD)


def test_damaged_way_back_does_not_block_the_installer(replacing):
    left = replacing.tools_dir / ".old"
    left.mkdir(exist_ok=True)
    (replacing.tools_dir / "claude").rename(left / "claude-1")
    (left / "claude.json").write_text("{broken", encoding="utf-8")

    assert claude_on_disk(replacing) == ("installed", "2.0.1", None, OLD)
    assert not (left / "claude.json").exists()


def test_write_error_while_removing_keeps_the_tool(replacing):
    replacing.at_step("recording", disk_full)

    with pytest.raises(tools_install.ToolsError) as refused:
        tools_install.remove_tool(replacing.data_dir, "claude")

    assert (refused.value.code, refused.value.status) == ("write_failed", 500)
    assert claude_on_disk(replacing) == ("installed", "2.0.1", None, OLD)


@pytest.mark.parametrize("step", ["announced", "moved away", "in place", "recorded", "finished"])
def test_cancel_is_refused_once_the_folder_is_being_replaced(replacing, step):
    seen = []
    replacing.at_step(step, cancel_action(replacing, seen))

    job = replacing.finish(tools_install.start_install(replacing.data_dir, ["claude"], reinstall=True))

    assert seen == [False, "not_cancellable"]
    assert job["state"] == "done"
    assert claude_on_disk(replacing) == ("installed", "3.0.0", None, NEW)


def test_cancel_accepted_before_replacing_keeps_the_old_tool(replacing):
    seen = []
    replacing.at_step("test", cancel_action(replacing, seen))

    job = replacing.finish(tools_install.start_install(replacing.data_dir, ["claude"], reinstall=True))

    assert seen == [True, "accepted"]
    assert (job["state"], job["items"][0]["state"], job["items"][0]["error"]) == ("cancelled", "cancelled", None)
    assert claude_on_disk(replacing) == ("installed", "2.0.1", None, OLD)


def test_next_tool_of_the_job_can_be_cancelled_again(replacing):
    seen = []
    replacing.at_step("in place", cancel_action(replacing, seen))
    replacing.npm_mode("codex", "hang")
    job = tools_install.start_install(replacing.data_dir, ["claude", "codex"], reinstall=True)
    wait.until(replacing.npm_child_started, timeout=20)

    assert tools_install.get_install(replacing.data_dir, job["id"])["cancellable"] is True
    tools_install.cancel_install(job["id"])

    done = replacing.finish(job)
    assert seen == [False, "not_cancellable"] and done["state"] == "cancelled"
    assert [(item["tool"], item["state"]) for item in done["items"]] == [("claude", "done"), ("codex", "cancelled")]
    assert claude_on_disk(replacing) == ("installed", "3.0.0", None, NEW)


@pytest.mark.parametrize("step", ["test", "finished"])
def test_cancel_stays_refused_after_the_package_manager(installer, step):
    installer.linux("ID=debian\n")
    seen = []
    installer.at_step(step, cancel_action(installer, seen))

    job = installer.finish(tools_install.start_install(installer.data_dir, ["git"]))

    assert (seen, job["state"]) == ([False, "not_cancellable"], "done")
