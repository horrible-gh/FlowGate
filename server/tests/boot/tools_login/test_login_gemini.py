"""The login relay with Gemini: ``agy`` saves its login itself, in the home folder of the person."""
import logging
import os
from pathlib import Path

import pytest

import tools_login
from testkit import wait
from testkit.fakes.tools_login import CALLBACK, GOOGLE_CODE, LINK, NEW_TOKEN, SECRETS

pytestmark = pytest.mark.skipif(os.name == "nt", reason="the fake commands are shell scripts")

LOGIN, STATUS = ["login", "--no-browser"], ["login", "--status"]
NOT_SIGNED_IN = "Error: not signed in; run 'antigravity login' to sign in"


@pytest.mark.parametrize("code", [GOOGLE_CODE, CALLBACK], ids=["code", "callback address"])
def test_gemini_gives_a_link_takes_the_code_and_is_signed_in(logins, code):
    logins.sign_in_before("gemini")
    login = logins.ready("gemini")
    assert login == {"id": login["id"], "tool": "gemini", "state": "waiting", "url": LINK["gemini"], "user_code": None,
                     "error": None, "detail": None}

    tools_login.send_code(login["id"], code)
    done = logins.reach(login, "done", "failed")

    assert (done["state"], done["error"], done["detail"]) == ("done", None, None)
    assert logins.token("gemini") == NEW_TOKEN["gemini"]
    assert [call["args"] for call in logins.calls()] == [LOGIN, STATUS]


def test_both_commands_run_with_the_real_home_and_without_updates(logins):
    logins.env["XDG_DATA_HOME"] = str(logins.folder / "data")

    logins.finish(logins.ready("gemini"))

    for call in logins.calls():
        assert (call["home"], call["data"]) == (str(logins.home), str(logins.folder / "data"))
        assert (Path(call["cwd"]).parent, call["no update"]) == (logins.own, "true")
    assert len(logins.calls()) == 2
    assert not logins.browser_opened() and logins.own_folders() == []


@pytest.mark.parametrize("wrong", ["4/wrong", CALLBACK.replace("code=4", "code=5")], ids=["code", "callback address"])
def test_wrong_code_ends_the_login(logins, wrong):
    login = logins.ready("gemini")
    tools_login.send_code(login["id"], wrong)

    failed = logins.reach(login, "waiting", "failed")

    assert (failed["state"], failed["error"]) == ("failed", "login_failed")
    assert failed["detail"] == 'Error: token exchange failed: oauth2: "invalid_grant" "Bad Request"'
    assert [call["args"] for call in logins.calls()] == [LOGIN]


@pytest.mark.parametrize("code", ["", "a\nb", "x" * 4097], ids=["empty", "two lines", "long"])
def test_code_that_is_not_one_line_is_refused(logins, code):
    login = logins.ready("gemini")

    with pytest.raises(tools_login.LoginError) as refused:
        tools_login.send_code(login["id"], code)

    assert (refused.value.code, refused.value.status) == ("code_invalid", 422)
    assert tools_login.get(login["id"])["state"] == "waiting"


def test_login_the_status_does_not_find_has_failed(logins):
    logins.mode("gemini", "no login")

    failed = logins.finish(logins.ready("gemini"))

    assert (failed["state"], failed["error"], failed["detail"]) == ("failed", "login_failed", NOT_SIGNED_IN)
    assert [call["args"] for call in logins.calls()] == [LOGIN, STATUS]


def test_status_that_does_not_end_is_ended_with_its_processes(logins):
    logins.mode("gemini", "status hangs")
    login = logins.ready("gemini")
    logins.limits(status=5)

    failed = logins.finish(login)

    assert (failed["state"], failed["error"]) == ("failed", "login_failed")
    assert logins.child_started() and not logins.child_running()


def test_cancel_after_gemini_has_saved_the_login_does_not_hide_it(logins):
    logins.mode("gemini", "status waits")
    login = logins.ready("gemini")
    tools_login.send_code(login["id"], GOOGLE_CODE)
    wait.until(lambda: len(logins.calls()) == 2, timeout=20)
    logins.limits(end=0)

    assert tools_login.cancel(login["id"])["state"] == "checking"
    logins.approve()

    assert logins.reach(login, "done", "failed", "cancelled")["state"] == "done"


@pytest.mark.parametrize("ending, error", [
    ("cancel", None), ("server exit", None), ("time limit", "login_timeout"), ("wrong code", "login_failed"),
    ("no link", "login_start_failed")])
def test_earlier_login_stays_when_the_new_one_does_not_end_well(logins, ending, error):
    logins.sign_in_before("gemini")
    before = logins.real_files()
    if ending == "no link":
        logins.mode("gemini", ending)
        login = logins.reach(logins.start("gemini"), "failed")
    else:
        login = logins.ready("gemini")
        if ending == "cancel":
            tools_login.cancel(login["id"])
        elif ending == "server exit":
            tools_login.shutdown()
        elif ending == "time limit":
            logins.limits(login=0)
        else:
            tools_login.send_code(login["id"], "4/wrong")

    ended = logins.reach(login, "cancelled", "failed")

    assert (ended["state"], ended["error"]) == ("failed" if error else "cancelled", error)
    assert logins.real_files() == before and logins.own_folders() == []


def test_detail_after_the_time_limit_is_not_the_question_for_the_code(logins):
    login = logins.ready("gemini")
    wait.until(lambda: "Enter:" in tools_login._logins[login["id"]]._text, timeout=20)

    logins.limits(login=0)

    assert logins.reach(login, "failed")["detail"] is None


@pytest.mark.parametrize("child", ["child", "child with session", "child without parent"])
@pytest.mark.parametrize("end", ["cancel", "time limit", "finish", "wrong code"])
def test_login_ends_after_every_process_of_the_command(logins, child, end):
    logins.mode("gemini", child)
    login = logins.ready("gemini")
    wait.until(logins.child_started, timeout=20)
    assert logins.child_running()

    if end == "cancel":
        tools_login.cancel(login["id"])
    elif end == "time limit":
        logins.limits(login=0)
    else:
        tools_login.send_code(login["id"], GOOGLE_CODE if end == "finish" else "4/wrong")

    logins.reach(login, "done", "failed", "cancelled")
    assert not logins.child_running()


@pytest.mark.parametrize("mode", ["refused", "status refused"], ids=["login", "status"])
@pytest.mark.parametrize("words", [
    "token is abcdefghijklmnopqrst", "abcdefghijklmnopqrst", "token: short", "code 4/google-code",
    "code=4%2Fgoogle-code",
    "state google-state", f"at {CALLBACK}", f"at {LINK['gemini']}"])
def test_detail_shows_nothing_of_an_output_that_is_not_known(logins, mode, words):
    logins.refuse_with("gemini", f"Login failed\nstatus 400 {words}", mode)

    failed = logins.finish(logins.ready("gemini"))

    assert (failed["state"], failed["error"], failed["detail"]) == ("failed", "login_failed", None)
    assert [call["args"] for call in logins.calls()] == ([LOGIN] if mode == "refused" else [LOGIN, STATUS])


@pytest.mark.parametrize("mode", ["refused", "status refused"], ids=["login", "status"])
@pytest.mark.parametrize("words, shown", [
    (f"token is abcdefghijklmnopqrst {NOT_SIGNED_IN} abcdefghijklmnopqrst\ntoken is abcdefghijklmnopqrst",
     NOT_SIGNED_IN),
    ('Error: token exchange failed: oauth2: "invalid_grant" "abcdefghijklmnopqrst"',
     'Error: token exchange failed: oauth2: "invalid_grant"'),
    ('Error: token exchange failed: oauth2: "abcdefghijklmnopqrst" "Bad Request"', None)],
    ids=["around the message", "as the description", "as the error"])
def test_detail_shows_only_the_known_part_of_a_message(logins, mode, words, shown):
    logins.refuse_with("gemini", words, mode)

    assert logins.finish(logins.ready("gemini"))["detail"] == shown


@pytest.mark.parametrize("code", [GOOGLE_CODE, CALLBACK, "4/google-code-wrong"], ids=["code", "callback", "wrong"])
def test_secrets_are_not_logged_and_not_left_in_a_file(logins, caplog, code):
    caplog.set_level(logging.DEBUG)
    login = logins.ready("gemini")
    tools_login.send_code(login["id"], code)

    logins.reach(login, "done", "failed")

    # The state changes before the end is logged.
    wait.until(lambda: "login of gemini ended" in caplog.text, message="the end of the login was not logged")
    assert "login of gemini" in caplog.text and not any(secret in caplog.text for secret in SECRETS)
    written = [path for path in logins.folder.rglob("*") if path.is_file() and path.name != "login.json"
               and path != logins.login_file("gemini")]
    assert not any(secret.encode() in path.read_bytes() for path in written for secret in SECRETS)


def test_second_login_cancels_the_first(logins):
    first, second = logins.ready("gemini"), logins.ready("gemini")

    assert [tools_login.get(login["id"])["state"] for login in (first, second)] == ["cancelled", "waiting"]


def test_link_to_nowhere_in_place_of_the_gemini_folder_stays(logins):
    link, kept = logins.home / ".gemini", logins.folder / "kept"
    link.symlink_to(logins.folder / "gone")

    tools_login.keep_gemini_folder(logins.env, kept)

    assert link.readlink() == logins.folder / "gone" and not kept.exists()
