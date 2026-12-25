"""The login API of the tools screen: who may use it, the three logins, refusals, and what ends a login."""
import os
import stat
from pathlib import Path

import pytest

from flowgate.infra.process import process_runner
from testkit import wait
from testkit.fakes.tools_login import CALLBACK, GOOD_CODE, LINK, NEW_TOKEN, USER_CODE

pytestmark = pytest.mark.skipif(os.name == "nt", reason="the fake commands are shell scripts")


def reach(client, login: dict, *states: str) -> dict:
    """The answer about ``login`` once it is in one of ``states``."""
    def look():
        body = client.get(f"/api/v1/system/tools/logins/{login['id']}").json()
        return body if body["state"] in states else None

    return wait.until(look, timeout=20, message=f"the login did not reach {states}")


def ready(client, tool: str) -> dict:
    """A login that waits for the person."""
    response = client.post("/api/v1/system/tools/logins", json={"tool": tool})
    assert response.status_code == 200, response.text
    return reach(client, response.json(), "waiting")


def install(server, logins, tool: str) -> None:
    """FlowGate has installed ``tool``, and it can sign in."""
    server.world.install(tool)
    logins.command(tool, server.world.engine._managed_exe(server.world.tools_dir, tool))


def refused(response) -> tuple:
    return response.status_code, response.json()


def refusal(status: int, code: str) -> tuple:
    return status, {"ok": False, "error": code}


def test_only_administrators_sign_a_tool_in(server_logins, client, worker_client, api_client):
    server_logins.command("claude")
    login = ready(client, "claude")

    started = worker_client.post("/api/v1/system/tools/logins", json={"tool": "claude"})
    seen = worker_client.get(f"/api/v1/system/tools/logins/{login['id']}")
    sent = worker_client.post(f"/api/v1/system/tools/logins/{login['id']}/code", json={"code": GOOD_CODE})
    cancelled = worker_client.delete(f"/api/v1/system/tools/logins/{login['id']}")
    guest = api_client().get(f"/api/v1/system/tools/logins/{login['id']}")

    assert [answer.status_code for answer in (started, seen, sent, cancelled, guest)] == [403] * 4 + [401]
    assert reach(client, login, "waiting", "checking", "done", "cancelled")["state"] == "waiting"


def test_claude_is_signed_in_with_a_pasted_code(server_logins, client):
    server_logins.command("claude")
    started = client.post("/api/v1/system/tools/logins", json={"tool": "claude"})
    assert started.status_code == 200
    assert set(started.json()) == {"ok", "id", "tool", "state", "url", "user_code", "error", "detail"}
    login = reach(client, started.json(), "waiting")
    assert (login["ok"], login["url"], login["user_code"]) == (True, LINK["claude"], None)

    cut = client.post(f"/api/v1/system/tools/logins/{login['id']}/code", json={"code": "cut-short"})
    assert (cut.status_code, cut.json()["ok"]) == (200, True)
    assert reach(client, login, "waiting")["error"] == "code_incomplete"
    sent = client.post(f"/api/v1/system/tools/logins/{login['id']}/code", json={"code": GOOD_CODE})

    assert (sent.status_code, sent.json()["error"]) == (200, None)
    assert reach(client, login, "done", "failed")["state"] == "done"
    assert server_logins.token("claude") == NEW_TOKEN["claude"]


def test_codex_is_signed_in_with_a_one_time_code_into_the_folder_of_the_runs(server_logins, client, monkeypatch):
    server_logins.command("codex")
    folder = server_logins.folder / "ai-login" / "codex"
    monkeypatch.setenv("CODEX_HOME", str(folder))

    login = ready(client, "codex")
    assert (login["url"], login["user_code"]) == (LINK["codex"], USER_CODE)
    server_logins.approve()

    assert reach(client, login, "done", "failed")["state"] == "done"
    assert NEW_TOKEN["codex"] in (folder / "auth.json").read_text() and server_logins.real_files() == {}


def test_gemini_is_signed_in_in_the_environment_and_the_home_of_an_ai_run(server_logins, client, monkeypatch):
    server_logins.command("gemini")
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", "unix:path=/nowhere")
    monkeypatch.setenv("XDG_DATA_HOME", str(server_logins.folder / "data-home"))
    of_a_run = process_runner.child_env(policy=process_runner.CHILD_ENV_POLICY_CLI)

    login = ready(client, "gemini")
    assert (login["url"], login["user_code"]) == (LINK["gemini"], None)
    sent = client.post(f"/api/v1/system/tools/logins/{login['id']}/code", json={"code": CALLBACK})

    assert (sent.status_code, sent.json()["error"]) == (200, None)
    assert reach(client, login, "done", "failed")["state"] == "done"
    assert server_logins.token("gemini") == NEW_TOKEN["gemini"]
    for call in server_logins.calls():
        assert (call["home"], call["data"]) == (of_a_run["HOME"], of_a_run["XDG_DATA_HOME"])
        assert set(of_a_run) <= set(call["env"]) and "DBUS_SESSION_BUS_ADDRESS" not in call["env"]


def test_command_gets_the_environment_of_an_ai_run_with_the_node_of_the_installer(tools_server, server_logins, client):
    tools_server.world.system("node", "v16.20.0")
    tools_server.world.system_npm()
    install(tools_server, server_logins, "claude")

    ready(client, "claude")

    call = server_logins.calls()[-1]
    assert call["node"] == str(tools_server.world.tools_dir / "node" / "bin" / "node")
    assert "HOME" in call["env"]
    assert not [name for name in call["env"] if name.startswith(("FLOWGATE_", "DB_")) or name == "SECRET_KEY"]


def test_login_that_cannot_start_is_refused(tools_server, server_logins, client):
    unknown = client.post("/api/v1/system/tools/logins", json={"tool": "git"})
    missing = client.post("/api/v1/system/tools/logins", json={"tool": "codex"})
    tools_server.world.server.hold_at = 50
    client.post("/api/v1/system/tools/installs", json={"tools": ["node"]})
    server_logins.command("claude")
    busy = client.post("/api/v1/system/tools/logins", json={"tool": "claude"})

    assert refused(unknown) == refusal(422, "unknown_tool")
    assert refused(missing) == refusal(409, "tool_missing")
    assert refused(busy) == refusal(409, "install_busy")


def test_unknown_login_is_refused(server_logins, client):
    seen = client.get("/api/v1/system/tools/logins/nothing")
    sent = client.post("/api/v1/system/tools/logins/nothing/code", json={"code": GOOD_CODE})
    cancelled = client.delete("/api/v1/system/tools/logins/nothing")

    assert [refused(answer) for answer in (seen, sent, cancelled)] == [refusal(404, "login_not_found")] * 3


def test_code_is_refused_when_it_is_not_expected_or_not_one_line(server_logins, client):
    server_logins.command("claude")
    server_logins.command("codex")
    claude, codex = ready(client, "claude"), ready(client, "codex")

    unexpected = client.post(f"/api/v1/system/tools/logins/{codex['id']}/code", json={"code": GOOD_CODE})
    invalid = [client.post(f"/api/v1/system/tools/logins/{claude['id']}/code", json={"code": code})
               for code in ("", "a#b\nc", "x" * 4097)]

    assert refused(unexpected) == refusal(409, "code_not_expected")
    assert [refused(answer) for answer in invalid] == [refusal(422, "code_invalid")] * 3
    assert reach(client, claude, "waiting")["error"] is None


def test_new_login_of_a_tool_cancels_the_one_before(server_logins, client):
    server_logins.command("claude")
    first = ready(client, "claude")

    second = ready(client, "claude")

    assert reach(client, first, "cancelled")["id"] != second["id"]


def test_login_can_be_cancelled(server_logins, client):
    server_logins.command("codex")
    server_logins.sign_in_before("codex")
    before = server_logins.real_files()
    login = ready(client, "codex")

    response = client.delete(f"/api/v1/system/tools/logins/{login['id']}")

    assert (response.status_code, response.json()["ok"], response.json()["state"]) == (200, True, "cancelled")
    assert server_logins.real_files() == before and server_logins.own_folders() == []


@pytest.mark.parametrize("tool", ["claude", "gemini"])
@pytest.mark.parametrize("change", ["remove", "reinstall"])
def test_removing_or_reinstalling_a_tool_cancels_its_login_only(tools_server, server_logins, client, change, tool):
    install(tools_server, server_logins, tool)
    server_logins.command("codex")
    changed, codex = ready(client, tool), ready(client, "codex")

    if change == "remove":
        response = client.delete(f"/api/v1/system/tools/{tool}")
    else:
        response = client.post("/api/v1/system/tools/installs", json={"tools": [tool], "reinstall": True})

    assert response.status_code == 200
    states = [client.get(f"/api/v1/system/tools/logins/{login['id']}").json()["state"] for login in (changed, codex)]
    assert states == ["cancelled", "waiting"]


@pytest.mark.parametrize("change", ["remove", "reinstall"])
def test_tool_stays_while_processes_of_its_login_run(tools_server, server_logins, client, change):
    install(tools_server, server_logins, "claude")
    login = ready(client, "claude")
    server_logins.limits(end=0.2)
    allow = server_logins.refuse_ending()

    if change == "remove":
        response = client.delete("/api/v1/system/tools/claude")
    else:
        response = client.post("/api/v1/system/tools/installs", json={"tools": ["claude"], "reinstall": True})

    assert refused(response) == refusal(409, "in_use")
    assert (tools_server.world.tools_dir / "claude").exists()
    allow()
    assert reach(client, login, "cancelled")["error"] is None


def test_start_of_the_server_finishes_the_save_of_a_killed_one(tools_server, server_logins):
    server_logins.sign_in_before("claude")
    server_logins.killed_while_saving("claude", 1)
    assert server_logins.token("claude") == "old"

    tools_server.restart()

    assert server_logins.token("claude") == NEW_TOKEN["claude"] and server_logins.own_folders() == []
    assert "new@example.test" in server_logins.state_file().read_text()


def test_refused_removal_leaves_the_login_alone(server_logins, client):
    server_logins.command("claude")
    login = ready(client, "claude")

    response = client.delete("/api/v1/system/tools/claude")

    assert refused(response) == refusal(409, "not_managed")
    assert reach(client, login, "waiting", "cancelled")["state"] == "waiting"


def test_start_of_the_server_creates_the_named_folders_and_clears_leftovers(tools_server, server_logins, monkeypatch):
    claude, codex = server_logins.folder / "ai" / "claude", server_logins.folder / "ai" / "codex"
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(claude))
    monkeypatch.setenv("CODEX_HOME", str(codex))
    (server_logins.own / "of-a-killed-server").mkdir(parents=True)

    tools_server.restart()

    assert [stat.S_IMODE(folder.stat().st_mode) for folder in (claude, codex)] == [0o700, 0o700]
    assert server_logins.own_folders() == []


def test_server_starts_without_the_folders(tools_server, server_logins, client, monkeypatch):
    tools_server.restart()
    assert list(server_logins.home.iterdir()) == []
    in_the_way = Path(server_logins.folder / "file")
    in_the_way.touch()
    monkeypatch.setenv("CODEX_HOME", str(in_the_way / "codex"))

    tools_server.restart()

    assert client.get("/api/v1/system/tools").json()["startup_errors"] == []


def test_start_in_a_container_keeps_the_gemini_folder_on_the_data_volume(tools_server, server_logins):
    tools_server.enter_container()

    for _ in range(2):
        tools_server.restart()

    link, kept = server_logins.home / ".gemini", tools_server.world.data_dir / "ai-login" / "gemini"
    assert link.is_symlink() and link.resolve() == kept.resolve()
    assert stat.S_IMODE(kept.stat().st_mode) == 0o700


def test_start_in_a_container_closes_a_kept_gemini_folder_to_others(tools_server, server_logins):
    kept = tools_server.world.data_dir / "ai-login" / "gemini"
    kept.mkdir(parents=True)
    (kept / "token").write_text("old", encoding="utf-8")
    kept.chmod(0o755)
    tools_server.enter_container()

    tools_server.restart()

    assert (server_logins.home / ".gemini" / "token").read_text(encoding="utf-8") == "old"
    assert stat.S_IMODE(kept.stat().st_mode) == 0o700


def test_start_in_a_container_leaves_a_gemini_folder_alone(tools_server, server_logins):
    server_logins.sign_in_before("gemini")
    tools_server.enter_container()

    tools_server.restart()

    assert not (server_logins.home / ".gemini").is_symlink() and server_logins.token("gemini") == "old"
    assert not (tools_server.world.data_dir / "ai-login").exists()


def test_server_in_a_container_starts_when_the_gemini_folder_cannot_be_kept(tools_server, server_logins, client):
    tools_server.enter_container()
    (tools_server.world.data_dir / "ai-login").touch()

    tools_server.restart()

    assert client.get("/api/v1/system/tools").json()["startup_errors"] == []
    assert list(server_logins.home.iterdir()) == []


def test_stop_of_the_server_ends_the_logins(tools_server, server_logins, client):
    server_logins.command("codex")
    server_logins.mode("codex", "child")
    login = ready(client, "codex")
    wait.until(server_logins.child_started, timeout=20)

    tools_server.service.end_logins()

    assert reach(client, login, "cancelled")["error"] is None
    assert not server_logins.child_running()
