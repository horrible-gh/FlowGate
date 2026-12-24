"""The tools screen API: who may use it, installing, cancelling, removing and what each does to PATH and AI providers."""
import os

import pytest

from flowgate.workspace.project.repository import system_paths
from testkit import wait

pytestmark = pytest.mark.skipif(os.name == "nt", reason="the fake tools are shell scripts")


def ended(client, job: dict) -> dict:
    """The answer about ``job`` once it has ended."""
    def look():
        body = client.get(f"/api/v1/system/tools/installs/{job['id']}").json()
        return body if body["state"] != "running" else None

    return wait.until(look, timeout=30, message="the install did not end")


def install(client, *tools: str) -> dict:
    response = client.post("/api/v1/system/tools/installs", json={"tools": list(tools)})
    assert response.status_code == 200, response.text
    return ended(client, response.json())


def rows(client) -> dict:
    return {row["tool"]: row for row in client.get("/api/v1/system/tools").json()["tools"]}


def cli_providers(client) -> list[tuple]:
    listed = client.get("/api/v1/system/ai-settings").json()["providers"]
    return [(row["name"], row["kind"]) for row in listed]


def test_only_administrators_reach_the_tools(tools_server, client, worker_client):
    install(client, "claude")

    seen = worker_client.get("/api/v1/system/tools")
    started = worker_client.post("/api/v1/system/tools/installs", json={"tools": ["codex"]})
    job = worker_client.get("/api/v1/system/tools/installs/any")
    cancelled = worker_client.delete("/api/v1/system/tools/installs/any")
    removed = worker_client.delete("/api/v1/system/tools/claude")

    assert [answer.status_code for answer in (seen, started, job, cancelled, removed)] == [403] * 5
    states = {tool: row["state"] for tool, row in rows(client).items()}
    assert (states["claude"], states["codex"]) == ("installed", "missing")


def test_request_without_a_login_is_refused(tools_server, api_client):
    guest_client = api_client()

    assert guest_client.get("/api/v1/system/tools").status_code == 401
    assert guest_client.post("/api/v1/system/tools/installs", json={"tools": ["node"]}).status_code == 401


def test_state_has_the_shape_of_the_installer_plus_two_fields(tools_server, client):
    response = client.get("/api/v1/system/tools")

    body = response.json()
    assert response.status_code == 200
    assert set(body) == {"ok", "data_dir", "tools_dir", "in_container", "install", "tools", "startup_errors"}
    assert (body["ok"], body["data_dir"], body["startup_errors"]) == (True, str(tools_server.world.data_dir), [])
    assert [row["tool"] for row in body["tools"] if "provider" in row] == ["claude", "codex", "gemini"]
    assert [row["provider"] for row in body["tools"] if "provider" in row] == [None, None, None]


def test_recheck_looks_for_administrator_rights_again(tools_server, client):
    tools_server.world.linux("ID=debian\n", administrator=False)
    assert rows(client)["git"]["guide"]["reason"] == "needs_admin"
    tools_server.world.allow_sudo()
    assert rows(client)["git"]["guide"]["reason"] == "needs_admin"

    answer = client.get("/api/v1/system/tools?recheck=true")

    git = next(row for row in answer.json()["tools"] if row["tool"] == "git")
    assert (answer.status_code, git["can_install"], git["guide"]) == (200, True, None)


def test_gemini_joins_the_paths_and_the_providers_and_can_be_replaced_and_removed(tools_server, client):
    folder = str(tools_server.world.tools_dir / "gemini")

    assert install(client, "gemini")["state"] == "done"

    assert system_paths.list_dirs() == [folder] and os.environ["PATH"].split(os.pathsep)[-1] == folder
    assert cli_providers(client) == [("Gemini (CLI)", "gemini")]
    assert rows(client)["gemini"]["provider"]["cli_command"].startswith("agy ")
    again = client.post("/api/v1/system/tools/installs", json={"tools": ["gemini"], "reinstall": True})
    assert ended(client, again.json())["state"] == "done"
    assert client.delete("/api/v1/system/tools/gemini").status_code == 200
    assert system_paths.list_dirs() == [] and cli_providers(client) == [("Gemini (CLI)", "gemini")]


def test_finished_install_is_usable_without_a_restart(tools_server, client):
    response = client.post("/api/v1/system/tools/installs", json={"tools": ["claude"], "skipped": ["git"]})
    started = response.json()
    assert (response.status_code, started["ok"], started["state"]) == (200, True, "running")

    job = ended(client, started)

    assert (job["ok"], job["state"], [item["tool"] for item in job["items"]]) == (True, "done", ["node", "claude"])
    tools = tools_server.world.tools_dir
    folders = [str(tools / "node" / "bin"), str(tools / "claude" / "node_modules" / ".bin")]
    assert os.environ["PATH"].split(os.pathsep)[-2:] == folders
    assert system_paths.list_dirs() == folders
    found = rows(client)
    provider = found["claude"]["provider"]
    assert set(provider) == {"id", "name", "kind", "exec_type", "cli_command"}
    assert (provider["name"], provider["kind"], provider["exec_type"]) == ("Claude Code (CLI)", "claude", "cli")
    assert found["codex"]["provider"] is None and found["git"]["skipped"] is True


def test_install_is_registered_when_nobody_looks_at_the_screen(tools_server, client):
    started = client.post("/api/v1/system/tools/installs", json={"tools": ["codex"]})
    assert started.status_code == 200

    wait.until(lambda: cli_providers(client) == [("Codex (CLI)", "codex")], timeout=30)

    assert len(system_paths.list_dirs()) == 2


def test_running_install_can_be_cancelled_and_refuses_another_one(tools_server, client):
    tools_server.world.server.hold_at = 50
    job = client.post("/api/v1/system/tools/installs", json={"tools": ["node"]}).json()

    second = client.post("/api/v1/system/tools/installs", json={"tools": ["codex"]})
    cancelled = client.delete(f"/api/v1/system/tools/installs/{job['id']}")
    tools_server.world.server.gate.set()

    assert (second.status_code, second.json()) == (409, {"ok": False, "error": "install_busy"})
    assert (cancelled.status_code, cancelled.json()["ok"], cancelled.json()["cancellable"]) == (200, True, False)
    assert ended(client, job)["state"] == "cancelled"
    assert system_paths.list_dirs() == [] and cli_providers(client) == []


def test_refusals_of_the_installer_keep_their_code_and_status(tools_server, client):
    unknown = client.post("/api/v1/system/tools/installs", json={"tools": ["node; reboot"]})
    no_job = client.get("/api/v1/system/tools/installs/nothing")
    no_cancel = client.delete("/api/v1/system/tools/installs/nothing")
    not_managed = client.delete("/api/v1/system/tools/codex")

    assert (unknown.status_code, unknown.json()) == (422, {"ok": False, "error": "unknown_tool"})
    assert (no_job.status_code, no_job.json()) == (404, {"ok": False, "error": "install_not_found"})
    assert (no_cancel.status_code, no_cancel.json()) == (404, {"ok": False, "error": "install_not_found"})
    assert (not_managed.status_code, not_managed.json()) == (409, {"ok": False, "error": "not_managed"})


def test_data_folder_is_not_taken_from_the_request(tools_server, client, tmp_path):
    response = client.post("/api/v1/system/tools/installs", json={"tools": [], "data_dir": str(tmp_path / "other")})

    assert response.status_code == 422
    assert not (tmp_path / "other").exists() and not tools_server.world.tools_dir.exists()


def test_install_is_registered_before_the_next_one_starts(tools_server, client):
    first = tools_server.end_unseen("claude")
    tools_server.world.offer_git()
    tools_server.world.server.hold_at = 50
    tools_server.when_an_ended_job_is_read(lambda: tools_server.service.start_install(["git"], [], False))

    answer = client.get(f"/api/v1/system/tools/installs/{first}").json()

    assert (answer["id"], answer["state"]) == (first, "done")
    assert tools_server.world.engine.is_busy() is True
    assert len(system_paths.list_dirs()) == 2 and cli_providers(client) == [("Claude Code (CLI)", "claude")]


@pytest.mark.parametrize("added", ["before the install", "instead of the own row"])
def test_folder_registered_by_a_person_stays_after_the_removal(tools_server, client, added):
    folder = str(tools_server.world.tools_dir / "claude" / "node_modules" / ".bin")
    if added == "before the install":
        system_paths.add(folder)
        install(client, "claude")
    else:
        install(client, "claude")
        system_paths.delete(system_paths.get_by_dir(folder)["path_id"])
        system_paths.add(folder)
    by_hand = system_paths.get_by_dir(folder)

    response = client.delete("/api/v1/system/tools/claude")

    assert (response.status_code, response.json()) == (200, {"ok": True})
    assert system_paths.get_by_dir(folder) == by_hand


@pytest.mark.parametrize("again", ["read", "restart", "install"])
def test_folder_that_could_not_be_taken_out_is_taken_out_later(tools_server, client, again):
    install(client, "claude")
    tools_server.refuse_system_paths()
    response = client.delete("/api/v1/system/tools/claude")
    assert (response.status_code, response.json()) == (200, {"ok": True})
    assert client.get("/api/v1/system/tools").json()["startup_errors"] == ["system_paths"]
    assert len(system_paths.list_dirs()) == 2

    tools_server.refuse_system_paths(False)
    if again == "restart":
        tools_server.restart()
    elif again == "install":
        install(client, "node")

    assert client.get("/api/v1/system/tools").json()["startup_errors"] == []
    assert system_paths.list_dirs() == [str(tools_server.world.tools_dir / "node" / "bin")]


def test_removing_a_tool_takes_out_its_own_folder_only(tools_server, client):
    system_paths.add("/opt/by-hand/bin")
    install(client, "claude", "codex")

    response = client.delete("/api/v1/system/tools/claude")

    assert (response.status_code, response.json()) == (200, {"ok": True})
    tools = tools_server.world.tools_dir
    left = [str(tools / "node" / "bin"), str(tools / "codex" / "node_modules" / ".bin")]
    assert system_paths.list_dirs() == ["/opt/by-hand/bin", *left]
    assert os.environ["PATH"].split(os.pathsep)[-2:] == left
    found = rows(client)
    assert found["claude"]["state"] == "missing"
    assert found["claude"]["provider"]["name"] == "Claude Code (CLI)"
