"""The login relay: links and codes, saving a finished login, and leaving the old one alone in every other case."""
import ast
import json
import logging
import os
import stat
import sys
from pathlib import Path

import pytest

import tools_login
from testkit import wait
from testkit.fakes.tools_login import GOOD_CODE, LINK, NEW_TOKEN, SECRETS, USER_CODE, FakeOwner

pytestmark = pytest.mark.skipif(os.name == "nt", reason="the fake commands are shell scripts")
BOTH = pytest.mark.parametrize("tool", ["claude", "codex"])


def permissions(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def refusal(call, *args) -> tuple:
    with pytest.raises(tools_login.LoginError) as refused:
        call(*args)
    return refused.value.code, refused.value.status


def test_module_imports_only_the_standard_library():
    tree = ast.parse(Path(tools_login.__file__).read_text(encoding="utf-8"))
    names = {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
    names |= {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}

    assert {name.split(".")[0] for name in names} <= set(sys.stdlib_module_names)


def test_claude_gives_a_link_takes_the_code_and_is_signed_in(logins):
    login = logins.ready("claude")
    assert login == {"id": login["id"], "tool": "claude", "state": "waiting", "url": LINK["claude"], "user_code": None,
                     "error": None, "detail": None}

    done = logins.finish(login)

    assert (done["state"], done["error"], done["detail"]) == ("done", None, None)
    assert logins.token("claude") == NEW_TOKEN["claude"]
    assert json.loads(logins.state_file().read_text())["oauthAccount"] == {"emailAddress": "new@example.test"}


def test_codex_gives_a_link_and_a_one_time_code_without_colors(logins):
    login = logins.ready("codex")
    assert (login["url"], login["user_code"], login["error"]) == (LINK["codex"], USER_CODE, None)

    assert logins.finish(login)["state"] == "done"

    assert logins.token("codex") == NEW_TOKEN["codex"]


@BOTH
def test_command_runs_in_its_own_private_folder_and_opens_no_browser(logins, tool):
    logins.finish(logins.ready(tool))

    call = logins.calls()[0]
    assert call["args"] == {"claude": ["auth", "login"], "codex": ["login", "--device-auth"]}[tool]
    assert (Path(call["config"]).parent, call["mode"]) == (logins.own, 0o700)
    assert not logins.browser_opened() and logins.own_folders() == []


@BOTH
def test_saved_files_are_private_and_a_missing_folder_is_created(logins, tool):
    logins.finish(logins.ready(tool))

    assert permissions(logins.real_folder(tool)) == 0o700
    assert permissions(logins.login_file(tool)) == 0o600
    assert [path.name for path in logins.real_folder(tool).iterdir()] == [logins.login_file(tool).name]


@BOTH
def test_login_goes_to_the_folder_the_environment_names(logins, tool):
    logins.env[{"claude": "CLAUDE_CONFIG_DIR", "codex": "CODEX_HOME"}[tool]] = str(logins.folder / "chosen")

    logins.finish(logins.ready(tool))

    assert logins.token(tool) == NEW_TOKEN[tool] and logins.real_files() == {}
    assert (logins.folder / "chosen" / ".claude.json").exists() is (tool == "claude")


def test_other_content_of_the_claude_state_file_stays(logins):
    logins.sign_in_before("claude")
    before = json.loads(logins.state_file().read_text())

    logins.finish(logins.ready("claude"))

    after = json.loads(logins.state_file().read_text())
    assert after == {**before, "oauthAccount": {"emailAddress": "new@example.test"}} and list(after) == list(before)
    assert permissions(logins.state_file()) == 0o600


def test_link_to_the_login_file_stays_a_link(logins):
    logins.sign_in_before("codex")
    elsewhere = logins.folder / "elsewhere.json"
    logins.login_file("codex").rename(elsewhere)
    logins.login_file("codex").symlink_to(elsewhere)

    logins.finish(logins.ready("codex"))

    assert logins.login_file("codex").is_symlink() and logins.token("codex") == NEW_TOKEN["codex"]


@BOTH
@pytest.mark.parametrize("ending, error", [
    ("cancel", None), ("server exit", None), ("time limit", "login_timeout"), ("refused", "login_failed"),
    ("no file", "login_failed"), ("blank", "login_failed"), ("no link", "login_start_failed")])
def test_earlier_login_stays_unless_the_new_one_is_complete(logins, tool, ending, error):
    logins.sign_in_before(tool)
    before = logins.real_files()
    logins.mode(tool, ending if ending in ("refused", "no file", "blank", "no link") else "ok")

    if ending == "no link":
        login = logins.reach(logins.start(tool), "failed")
    else:
        login = logins.ready(tool)
        if ending == "cancel":
            tools_login.cancel(login["id"])
        elif ending == "server exit":
            tools_login.shutdown()
        elif ending == "time limit":
            logins.limits(login=0)
            logins.reach(login, "failed")
        else:
            logins.finish(login)

    ended = tools_login.get(login["id"])
    assert (ended["state"], ended["error"]) == ("failed" if error else "cancelled", error)
    assert logins.real_files() == before and logins.own_folders() == []


@pytest.mark.parametrize("wrong", ["cut-short", "https://claude.ai/oauth/code"])
def test_claude_asks_again_for_a_code_that_is_none(logins, wrong):
    login = logins.ready("claude")
    tools_login.send_code(login["id"], wrong)

    again = logins.reach(login, "waiting")

    assert (again["error"], again["detail"], again["url"]) == ("code_incomplete", None, LINK["claude"])
    done = logins.finish(login)
    assert (done["state"], done["error"]) == ("done", None)


def test_sent_code_is_checked_first(logins):
    login = logins.ready("claude")

    assert tools_login.send_code(login["id"], GOOD_CODE)["state"] in ("checking", "done")
    assert refusal(tools_login.send_code, login["id"], GOOD_CODE) == ("code_not_expected", 409)


@pytest.mark.parametrize("code", ["", "  ", "a#b\n", "a\nb", "a\rb", "a\u2028b", "\ud800", "x" * 4097],
                         ids=["empty", "blank", "line end", "two lines", "return", "separator", "surrogate", "long"])
def test_code_that_is_not_one_line_is_refused(logins, code):
    login = logins.ready("claude")

    assert refusal(tools_login.send_code, login["id"], code) == ("code_invalid", 422)
    assert tools_login.get(login["id"])["state"] == "waiting"


def test_codex_takes_no_code(logins):
    assert refusal(tools_login.send_code, logins.ready("codex")["id"], GOOD_CODE) == ("code_not_expected", 409)


@pytest.mark.parametrize("mode", ["silent", "plain http"])
def test_login_without_a_usable_link_fails(logins, mode):
    logins.limits(link=2)
    logins.mode("claude", mode)

    failed = logins.reach(logins.start("claude"), "failed")

    assert (failed["error"], failed["url"]) == ("login_start_failed", None)


def test_command_that_cannot_be_started_fails(logins):
    login = tools_login.start("claude", str(logins.folder / "gone"), logins.env, logins.own)

    failed = logins.reach(login, "failed")

    assert (failed["error"], failed["detail"], logins.own_folders()) == ("login_start_failed", None, [])


def test_detail_is_the_last_output_without_colors(logins):
    logins.mode("codex", "no link")

    assert logins.reach(logins.start("codex"), "failed")["detail"] == "Error: sign-in is switched off"


@BOTH
def test_detail_holds_no_link_and_no_code_and_is_short(logins, tool):
    logins.mode(tool, "refused")

    detail = logins.finish(logins.ready(tool))["detail"]

    assert detail.startswith("Login failed: status 400 for at x") and len(detail) == 160
    assert not any(secret in detail for secret in SECRETS)


@pytest.mark.parametrize("code", ["abc", "a", "ab#c", "b c", "https://x.test/cb"])
def test_detail_holds_no_part_of_a_pasted_code_however_short(logins, code):
    logins.refuse_with("claude", f"Login refused\nstatus 400: {code} ({code}) code={code.replace('#', '%23')}, '{code}'")
    login = logins.ready("claude")
    tools_login.send_code(login["id"], code)
    if "#" not in code:                 # the command asks again; the code is still one that was pasted
        logins.reach(login, "waiting")
        tools_login.send_code(login["id"], GOOD_CODE)

    failed = logins.reach(login, "failed")

    assert failed["error"] == "login_failed"
    assert not any(part in (failed["detail"] or "") for part in (code, *code.split("#")))


@BOTH
@pytest.mark.parametrize("words", ["{token} was refused", "token: s3cr3t", "Bearer s3cr3t", "access_token=s3cr3t",
                                   '{"refresh_token": "s3cr3t"}', "sk-ant-s3cr3t was refused"])
def test_detail_holds_no_token_however_short(logins, tool, words):
    logins.refuse_with(tool, "Login failed\nstatus 400 " + words.replace("{token}", NEW_TOKEN[tool]))

    detail = logins.finish(logins.ready(tool))["detail"]

    assert detail.startswith("status 400")
    assert "s3cr3t" not in detail and NEW_TOKEN[tool] not in detail


@pytest.mark.parametrize("child", ["child", "child with session", "child without environment", "child without parent"])
@pytest.mark.parametrize("end", ["cancel", "server exit", "time limit", "finish"])
def test_login_ends_after_every_process_of_the_command(logins, child, end):
    logins.limits(look=0)
    logins.mode("codex", child)
    login = logins.ready("codex")
    wait.until(logins.child_started, timeout=20)
    assert logins.child_running()

    if end == "cancel":
        tools_login.cancel(login["id"])
    elif end == "server exit":
        tools_login.shutdown()
    elif end == "time limit":
        logins.limits(login=0)
        logins.reach(login, "failed")
    else:
        wait.until(lambda: logins.child_known(login))
        logins.finish(login)

    assert not logins.child_running()


def test_no_login_starts_while_processes_of_the_one_before_run(logins):
    first = logins.ready("codex")
    logins.limits(end=0.2)
    allow = logins.refuse_ending()

    assert tools_login.cancel(first["id"])["state"] == "waiting"
    second = logins.start("codex")

    assert (second["state"], second["error"], second["detail"]) == ("failed", "login_start_failed", None)
    assert tools_login.cancel(second["id"])["state"] == "failed" and len(logins.calls()) == 1
    allow()
    logins.reach(first, "cancelled")
    assert logins.ready("codex")["state"] == "waiting"


def test_windows_processes_have_ended_only_when_the_job_says_so():
    owner = FakeOwner(None, frozenset({7}), frozenset())

    assert [tools_login._job_ended(owner) for _ in range(3)] == [False, False, True]


def test_second_login_of_a_tool_replaces_the_first_and_the_other_tool_goes_on(logins):
    first, other = logins.ready("claude"), logins.ready("codex")

    second = logins.ready("claude")

    states = [tools_login.get(login["id"])["state"] for login in (first, second, other)]
    assert states == ["cancelled", "waiting", "waiting"]


def test_ended_login_can_be_read_for_a_while(logins):
    login = logins.ready("claude")
    assert tools_login.cancel(login["id"])["state"] == "cancelled"
    assert tools_login.cancel(login["id"])["state"] == "cancelled"

    logins.limits(keep=0)

    assert refusal(tools_login.get, login["id"]) == ("login_not_found", 404)


@BOTH
@pytest.mark.parametrize("mode", ["ok", "refused"])
def test_secrets_are_not_logged_and_not_left_in_a_file(logins, caplog, tool, mode):
    caplog.set_level(logging.DEBUG)
    logins.mode(tool, mode)

    logins.finish(logins.ready(tool))

    # The state changes before the end is logged.
    wait.until(lambda: f"login of {tool} ended" in caplog.text, message="the end of the login was not logged")
    assert f"login of {tool}" in caplog.text
    assert not any(secret in caplog.text for secret in SECRETS)
    written = [path for path in logins.folder.rglob("*") if path.is_file() and path != logins.login_file(tool)
               and path.name not in ("login.json", "login_cli.py")]
    assert not any(secret.encode() in path.read_bytes() for path in written for secret in SECRETS)


def test_leftovers_go_and_the_named_folders_come(logins):
    (logins.own / "of-a-killed-server").mkdir(parents=True)
    in_the_way = logins.folder / "file"
    in_the_way.touch()
    codex = logins.folder / "a" / "codex"

    tools_login.clear_leftovers(logins.own)
    tools_login.make_config_folders({"CLAUDE_CONFIG_DIR": str(in_the_way / "claude"), "CODEX_HOME": str(codex)})

    assert logins.own_folders() == [] and permissions(codex) == 0o700
