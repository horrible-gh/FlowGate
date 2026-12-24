"""The tools step of the install wizard: its addresses, the data folder of each request, and the end of the wizard."""
import os

import pytest

import tools_install

pytestmark = pytest.mark.skipif(os.name == "nt", reason="the fake tools are shell scripts")

ADDRESSES = [("GET", "/tools"), ("POST", "/tools/installs"), ("GET", "/tools/installs/any"),
             ("DELETE", "/tools/installs/any")]
ALL_TOOLS = list(tools_install.TOOLS)


def states(answer) -> dict:
    return {row["tool"]: row["state"] for row in answer.json()["tools"]}


@pytest.mark.parametrize("token", [None, "wrong"])
@pytest.mark.parametrize("method, path", ADDRESSES)
def test_request_without_the_install_token_is_refused(wizard, installer, method, path, token):
    options = {"json": {"storage_dir": str(installer.data_dir), "tools": ["node"]}} if method == "POST" else {}

    answer = wizard.call(method, path, token=token, **options)

    assert (answer.status_code, answer.json()["error"]) == (403, "invalid_token")
    assert not tools_install.is_busy() and not installer.tools_dir.exists()


@pytest.mark.parametrize("folder, error", [("file/below", "dir_not_writable"), (None, "dir_not_absolute")])
def test_unusable_data_folder_is_refused(wizard, installer, tmp_path, folder, error):
    (tmp_path / "file").write_text("", encoding="utf-8")
    storage = str(tmp_path / folder) if folder else "relative/folder"

    answers = [wizard.tools(storage), wizard.start_tools(storage, ["node"]),
               wizard.call("GET", "/tools/installs/any", params={"storage_dir": storage})]

    for answer in answers:
        assert (answer.status_code, answer.json()) == (422, {"ok": False, "field": "storage_dir", "error": error})
    assert installer.server.requests == []


def test_answers_are_those_of_the_installer(wizard, installer):
    started = wizard.start_tools(installer.data_dir, ["node"]).json()
    done = installer.finish(started)

    read = wizard.call("GET", f"/tools/installs/{started['id']}", params={"storage_dir": str(installer.data_dir)})
    assert started["ok"] is True and set(started) == {"ok", *done}
    assert read.json() == {"ok": True, **done} and done["state"] == "done"
    assert wizard.tools(installer.data_dir).json() == {"ok": True, **tools_install.snapshot(installer.data_dir)}


def test_recheck_looks_for_administrator_rights_again(wizard, installer):
    installer.linux("ID=debian\n", administrator=False)
    folder = {"storage_dir": str(installer.data_dir)}
    before = wizard.tools(installer.data_dir).json()["tools"][0]
    installer.allow_sudo()

    remembered = wizard.tools(installer.data_dir).json()["tools"][0]
    again = wizard.call("GET", "/tools", params={**folder, "recheck": "true"}).json()["tools"][0]

    assert before == remembered and before["guide"]["reason"] == "needs_admin"
    assert (again["can_install"], again["guide"]) == (True, None)


def test_refusals_of_the_installer_keep_their_code_and_status(wizard, installer):
    unknown = wizard.start_tools(installer.data_dir, ["vim"])
    no_list = wizard.call("POST", "/tools/installs", json={"storage_dir": str(installer.data_dir), "tools": "node"})
    missing = wizard.call("DELETE", "/tools/installs/any")

    assert (unknown.status_code, unknown.json()) == (422, {"ok": False, "error": "unknown_tool"})
    assert (no_list.status_code, no_list.json()) == (422, {"ok": False, "error": "unknown_tool"})
    assert (missing.status_code, missing.json()) == (404, {"ok": False, "error": "install_not_found"})


def test_changed_data_folder_shows_the_state_of_the_new_folder(wizard, installer, tmp_path):
    installer.finish(wizard.start_tools(installer.data_dir, ["node"], ["git"]).json())
    before, after = wizard.tools(installer.data_dir), wizard.tools(tmp_path / "other")

    assert states(before)["node"] == "installed" and before.json()["tools"][0]["skipped"] is True
    assert states(after)["node"] == "missing" and after.json()["tools"][0]["skipped"] is False
    assert after.json()["data_dir"] == str(tmp_path / "other") and after.json()["install"] is None


def test_container_uses_its_own_data_folder(wizard, installer):
    wizard.enter_container()

    assert wizard.tools("ignored").json()["data_dir"] == str(wizard.default_storage)
    started = wizard.start_tools(installer.data_dir, [], ["git"])
    assert started.status_code == 200
    assert (wizard.default_storage / "tools" / "installed.json").exists() and not installer.tools_dir.exists()


def test_wizard_cannot_be_finished_during_a_tool_install(wizard, installer):
    installer.server.hold_at = 60
    job = wizard.start_tools(installer.data_dir, ["node"]).json()

    refused = wizard.finish(installer.data_dir)
    assert (refused.status_code, refused.json()) == (409, {"ok": False, "error": "tools_installing"})
    assert not wizard.result_file.exists() and wizard.restarts == 0

    cancelled = wizard.call("DELETE", f"/tools/installs/{job['id']}")
    assert (cancelled.status_code, cancelled.json()["cancellable"]) == (200, False)
    installer.server.gate.set()
    assert installer.finish(job)["state"] == "cancelled"
    assert wizard.finish(installer.data_dir).status_code == 200


def test_no_tool_install_starts_while_the_wizard_is_being_finished(wizard, installer):
    with wizard.module._install_lock:
        answer = wizard.start_tools(installer.data_dir, ["node"])

    assert (answer.status_code, answer.json()["error"]) == (409, "install_busy")
    assert not tools_install.is_busy()


def test_wizard_finishes_with_every_tool_skipped(wizard, installer):
    path = os.environ["PATH"]
    skipped = wizard.start_tools(installer.data_dir, [], ALL_TOOLS).json()
    assert (skipped["state"], skipped["items"]) == ("done", [])

    done = wizard.finish(installer.data_dir)

    assert (done.status_code, done.json()["ok"], wizard.restarts) == (200, True, 1)
    assert "INSTALL_LOCK=true" in wizard.result_file.read_text(encoding="utf-8")
    assert [installer.view(tool)["skipped"] for tool in ALL_TOOLS] == [True] * len(ALL_TOOLS)
    assert os.environ["PATH"] == path and installer.calls() == []
    assert wizard.tools(installer.data_dir).status_code == 404


def test_main_app_does_not_inherit_the_tools_of_an_abandoned_folder(wizard, installer, tmp_path):
    installer.finish(wizard.start_tools(installer.data_dir, ["node"]).json())
    assert str(installer.tools_dir) in os.environ["PATH"]

    assert wizard.finish(tmp_path / "other").status_code == 200

    assert str(installer.tools_dir) not in os.environ["PATH"]
