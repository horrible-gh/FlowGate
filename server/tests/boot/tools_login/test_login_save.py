"""Saving a login: Claude's two files change together or not at all, also when the server is killed in between."""
import json
import os

import pytest

import tools_login
from testkit.fakes.tools_login import NEW_TOKEN

pytestmark = pytest.mark.skipif(os.name == "nt", reason="the fake commands are shell scripts")
NEW_ACCOUNT, OLD_ACCOUNT = {"emailAddress": "new@example.test"}, {"emailAddress": "old@example.test"}


def account(logins) -> "dict | None":
    return json.loads(logins.state_file().read_text(encoding="utf-8")).get("oauthAccount")


def outcome(login: dict) -> tuple:
    return login["state"], login["error"], login["detail"]


@pytest.mark.parametrize("mode", ["account missing", "account broken", "account no object", "account empty"])
@pytest.mark.parametrize("signed_in", [True, False])
def test_claude_login_without_its_account_is_not_saved(logins, mode, signed_in):
    if signed_in:
        logins.sign_in_before("claude")
    before = logins.real_files()
    logins.mode("claude", mode)

    failed = logins.finish(logins.ready("claude"))

    assert (failed["state"], failed["error"]) == ("failed", "login_failed")
    assert logins.real_files() == before and logins.own_folders() == []


@pytest.mark.parametrize("damage", ["state file broken", "state file in use", "login file in use"])
def test_login_that_cannot_be_saved_changes_nothing(logins, damage):
    logins.sign_in_before("claude")
    if damage == "state file broken":
        logins.state_file().write_text("{broken", encoding="utf-8")
    else:
        logins.refuse_replacing(logins.state_file() if damage == "state file in use" else logins.login_file("claude"))
    before = logins.real_files()

    failed = logins.finish(logins.ready("claude"))

    assert outcome(failed) == ("failed", "login_save_failed", None)
    assert logins.real_files() == before and logins.own_folders() == []


def test_first_login_that_cannot_be_saved_leaves_no_file(logins):
    logins.refuse_replacing(logins.login_file("claude"))

    assert outcome(logins.finish(logins.ready("claude"))) == ("failed", "login_save_failed", None)

    assert logins.real_files() == {} and logins.own_folders() == []


@pytest.mark.parametrize("tool, at", [("claude", 0), ("claude", 1), ("claude", 2), ("codex", 0), ("codex", 1)])
@pytest.mark.parametrize("signed_in", [True, False])
def test_save_of_a_killed_server_is_finished_at_the_next_start(logins, tool, at, signed_in):
    if signed_in:
        logins.sign_in_before(tool)
    names = {str(path.relative_to(logins.home)) for path in (
        [logins.login_file(tool)] + ([logins.state_file()] if tool == "claude" else []))}
    logins.killed_while_saving(tool, at)
    assert logins.own_folders() != []

    assert tools_login.clear_leftovers(logins.own)

    assert logins.token(tool) == NEW_TOKEN[tool]
    assert tool == "codex" or account(logins) == NEW_ACCOUNT
    assert set(logins.real_files()) == names and logins.own_folders() == []


def test_save_of_a_killed_server_that_cannot_be_finished_is_undone(logins):
    logins.sign_in_before("claude")
    before = logins.real_files()
    logins.killed_while_saving("claude", 1)
    assert account(logins) == NEW_ACCOUNT and logins.token("claude") == "old"
    logins.refuse_replacing(logins.login_file("claude"))

    assert tools_login.clear_leftovers(logins.own)

    assert logins.real_files() == before and logins.own_folders() == []


def interrupted_undo(logins):
    """The login file cannot be replaced, and after that the state file cannot be put back either."""
    logins.sign_in_before("claude")
    before = logins.real_files()
    logins.limits()
    logins.refuse_replacing(logins.login_file("claude"))
    allow = logins.refuse_replacing(logins.state_file(), after=1)
    assert outcome(logins.finish(logins.ready("claude"))) == ("failed", "login_save_failed", None)
    assert account(logins) == NEW_ACCOUNT and logins.token("claude") == "old"
    return before, allow


@pytest.mark.parametrize("next_step", ["start of the server", "next login"])
def test_undo_that_failed_is_repeated(logins, next_step):
    before, allow = interrupted_undo(logins)
    kept = [path for folder in logins.own_folders() for path in folder.iterdir()]
    assert len(kept) == 1 and NEW_TOKEN["claude"] not in kept[0].read_text()
    allow()

    if next_step == "start of the server":
        assert tools_login.clear_leftovers(logins.own)
        assert logins.own_folders() == []
    else:
        tools_login.cancel(logins.ready("claude")["id"])

    assert logins.real_files() == before


def test_no_claude_login_starts_before_the_undo_is_done(logins):
    before, allow = interrupted_undo(logins)

    refused = logins.start("claude")

    assert outcome(refused) == ("failed", "login_start_failed", None) and len(logins.calls()) == 1
    assert logins.ready("codex")["state"] == "waiting"
    allow()
    assert logins.ready("claude")["state"] == "waiting" and logins.real_files() == before


def test_undo_keeps_what_claude_has_written_since(logins):
    _, allow = interrupted_undo(logins)
    state = json.loads(logins.state_file().read_text(encoding="utf-8"))
    logins.state_file().write_text(json.dumps({**state, "numStartups": 8}), encoding="utf-8")
    allow()

    assert tools_login.clear_leftovers(logins.own)

    after = json.loads(logins.state_file().read_text(encoding="utf-8"))
    assert after == {**state, "numStartups": 8, "oauthAccount": OLD_ACCOUNT}
