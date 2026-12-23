"""TerminalManager: limits, one-time tickets, and starting and ending a shell in the holder."""
import pytest

from flowgate.workspace.terminal import pty as terminal_pty
from flowgate.workspace.terminal.holder_client import HolderError
from flowgate.workspace.terminal.sessions import ShellEnded, TerminalError
from testkit import wait

STARTED, ENDED = "terminal_session_started", "terminal_session_ended"


def refusal(excinfo):
    return excinfo.value.status, excinfo.value.code


# -- creating a session ------------------------------------------------------------------------


def test_create_gives_a_ticket_and_starts_no_shell(terminal, actor, flow, base_checkout):
    created = terminal.manager.create(actor, flow["group_id"], 120, 40)

    assert created["ticket"] and created["ticket_expires_in"] == 30 and created["cwd"] == str(base_checkout)
    assert created["resumed"] is False
    assert terminal.ptys == [] and terminal.records == [] and terminal.open_count(actor) == 1


@pytest.mark.parametrize("asked, kept", [
    ((5000, 0), (1000, 1)),
    ((-5, 2000), (1, 1000)),
    (("wide", None), (80, 24)),
])
def test_create_keeps_the_dimensions_inside_the_allowed_range(terminal, actor, flow, base_checkout, asked, kept):
    terminal.start(actor, flow["group_id"], *asked)

    assert terminal.ptys[0].size == kept


@pytest.mark.parametrize("user", [{"user_id": "u1", "is_admin": False}, {"user_id": "", "is_admin": True}, {}])
def test_create_needs_an_administrator_with_an_identity(terminal, actor, flow, base_checkout, user):
    with pytest.raises(TerminalError) as refused:
        terminal.manager.create(user, flow["group_id"], 80, 24)

    assert refusal(refused) == (403, "terminal_not_admin")


def test_create_without_a_flow_id_is_invalid(terminal, actor):
    with pytest.raises(TerminalError) as refused:
        terminal.manager.create(actor, "   ", 80, 24)

    assert refusal(refused) == (422, "terminal_invalid_request")


def test_create_for_an_unknown_flow_is_not_found(terminal, actor):
    with pytest.raises(TerminalError) as refused:
        terminal.manager.create(actor, "no-such-flow", 80, 24)

    assert refusal(refused) == (404, "terminal_flow_not_found")
    assert refused.value.details == {"flow_id": "no-such-flow"}


def test_create_for_a_flow_without_a_working_folder_is_a_conflict(terminal, actor, flow):
    with pytest.raises(TerminalError) as refused:
        terminal.manager.create(actor, flow["group_id"], 80, 24)

    assert refusal(refused) == (409, "terminal_cwd_unavailable")
    assert terminal.open_count(actor) == 0


def test_second_request_before_the_shell_starts_shares_its_place(terminal, actor, flow, base_checkout):
    first = terminal.manager.create(actor, flow["group_id"], 80, 24)

    second = terminal.manager.create(actor, flow["group_id"], 80, 24)

    assert second["session_id"] == first["session_id"] and second["ticket"] != first["ticket"]
    assert second["resumed"] is False and terminal.open_count(actor) == 1
    for created in (first, second):
        assert terminal.manager.connect(terminal.manager.redeem(created["ticket"]))
    assert len(terminal.ptys) == 1


def test_create_refuses_a_fourth_session_of_one_person_but_not_of_another(terminal, actor, second_admin, flow,
                                                                          new_flow, base_checkout):
    terminal.start(actor, new_flow()["group_id"])
    for _ in range(2):
        terminal.manager.create(actor, new_flow()["group_id"], 80, 24)

    with pytest.raises(TerminalError) as refused:
        terminal.manager.create(actor, flow["group_id"], 80, 24)

    assert refusal(refused) == (409, "terminal_session_limit")
    assert refused.value.details == {"max_sessions": 3}
    assert terminal.manager.create(second_admin, flow["group_id"], 80, 24)["session_id"]


def test_an_ended_session_frees_its_slot(terminal, actor, flow, base_checkout):
    first, _ = terminal.start(actor, flow["group_id"])
    terminal.manager.close(actor, first["session_id"])

    second = terminal.manager.create(actor, flow["group_id"], 80, 24)

    assert second["session_id"] != first["session_id"] and second["resumed"] is False


def test_error_body_repeats_the_details_at_the_top_level():
    error = TerminalError(409, "some_code", "Some message.", session_id="ts_1")

    assert error.body() == {"ok": False, "session_id": "ts_1",
                            "error": {"code": "some_code", "message": "Some message.",
                                      "details": {"session_id": "ts_1"}}}


# -- tickets -----------------------------------------------------------------------------------


def test_ticket_is_redeemed_once(terminal, actor, flow, base_checkout):
    created = terminal.manager.create(actor, flow["group_id"], 80, 24)

    conn = terminal.manager.redeem(created["ticket"])

    assert conn.session_id == created["session_id"]
    assert terminal.manager.redeem(created["ticket"]) is None


@pytest.mark.parametrize("ticket", ["", "made-up"])
def test_unknown_ticket_opens_nothing(terminal, ticket):
    assert terminal.manager.redeem(ticket) is None


@pytest.mark.parametrize("waited, opens", [(30, True), (31, False)])
def test_ticket_is_valid_for_thirty_seconds(terminal, actor, flow, base_checkout, waited, opens):
    created = terminal.manager.create(actor, flow["group_id"], 80, 24)
    terminal.clock.advance(waited)

    conn = terminal.manager.redeem(created["ticket"])

    assert (conn is not None) is opens
    assert terminal.open_count(actor) == (1 if opens else 0)


def test_expired_tickets_free_only_the_places_of_shells_that_did_not_start(terminal, actor, flow, new_flow,
                                                                           base_checkout):
    unused = terminal.manager.create(actor, flow["group_id"], 80, 24)
    started, _ = terminal.start(actor, new_flow()["group_id"])
    terminal.clock.advance(31)

    terminal.manager.reap_expired()

    assert [shell["session_id"] for shell in terminal.holder.shells()] == [started["session_id"]]
    assert terminal.open_count(actor) == 1
    assert terminal.manager.create(actor, flow["group_id"], 80, 24)["session_id"] != unused["session_id"]


def test_slow_start_outlives_the_thirty_seconds_of_its_ticket(terminal, actor, flow, base_checkout):
    created = terminal.manager.create(actor, flow["group_id"], 80, 24)
    conn = terminal.manager.redeem(created["ticket"])

    def another_request_a_minute_later():
        terminal.clock.advance(60)
        assert terminal.open_count(actor) == 1

    terminal.before_open = another_request_a_minute_later

    assert terminal.manager.connect(conn)
    assert not terminal.ptys[0].terminated.is_set() and terminal.open_count(actor) == 1


@pytest.mark.parametrize("waited, kept", [(30, 1), (31, 0)])
def test_place_of_a_start_that_failed_is_kept_for_thirty_seconds(terminal, actor, flow, base_checkout, waited, kept):
    conn = terminal.manager.redeem(terminal.manager.create(actor, flow["group_id"], 80, 24)["ticket"])
    terminal.clock.advance(60)
    terminal.holder.down = True
    with pytest.raises(HolderError):
        terminal.manager.connect(conn)
    terminal.manager.release(conn)

    terminal.clock.advance(waited)

    assert terminal.open_count(actor) == kept


# -- starting and ending the shell -------------------------------------------------------------


def test_connect_starts_the_shell_in_the_folder_and_records_the_start(terminal, actor, flow, base_checkout):
    created, conn = terminal.start(actor, flow["group_id"], 132, 43)

    pty = terminal.ptys[0]
    assert conn.attachment.read() == {"type": "replay", "data": ""}
    assert (pty.argv, pty.cwd, pty.size) == (["fake-shell"], str(base_checkout), (132, 43))
    assert "PATH" in pty.env and "SECRET_KEY" not in pty.env
    assert terminal.records == [(STARTED, created["session_id"], None)]


def test_a_session_closed_while_its_shell_starts_does_not_leak_the_shell(terminal, actor, flow, base_checkout):
    created = terminal.manager.create(actor, flow["group_id"], 80, 24)
    conn = terminal.manager.redeem(created["ticket"])
    terminal.before_open = lambda: terminal.manager.close(actor, created["session_id"])

    with pytest.raises(ShellEnded) as ended:
        terminal.manager.connect(conn)

    assert ended.value.reason == "closed"
    assert terminal.ptys[0].terminated.is_set() and terminal.holder.shells() == []
    assert terminal.records == [(STARTED, created["session_id"], None), (ENDED, created["session_id"], "closed")]


def test_place_is_kept_for_the_next_try_when_the_holder_does_not_answer(terminal, actor, flow, base_checkout):
    created = terminal.manager.create(actor, flow["group_id"], 80, 24)
    conn = terminal.manager.redeem(created["ticket"])
    terminal.holder.down = True
    with pytest.raises(HolderError):
        terminal.manager.connect(conn)
    terminal.manager.release(conn)
    terminal.holder.down = False

    again, _ = terminal.start(actor, flow["group_id"], session_id=created["session_id"])

    assert again["session_id"] == created["session_id"] and len(terminal.ptys) == 1


@pytest.fixture
def unanswered(terminal, actor, flow, base_checkout):
    """The session id of a shell that started although the server never got the answer."""
    created = terminal.manager.create(actor, flow["group_id"], 80, 24)
    conn = terminal.manager.redeem(created["ticket"])
    terminal.holder.lose_open_answer = True
    with pytest.raises(HolderError):
        terminal.manager.connect(conn)
    terminal.manager.release(conn)
    return created["session_id"]


def test_shell_that_started_although_the_answer_was_lost_is_used_and_recorded_once(terminal, actor, flow, unanswered):
    assert terminal.stored_events(flow["project_id"]) == []

    again, _ = terminal.start(actor, flow["group_id"], session_id=unanswered)
    terminal.restart_server()

    assert again["resumed"] is True and len(terminal.ptys) == 1 and terminal.open_count(actor) == 1
    stored = terminal.stored_events(flow["project_id"])
    assert [(row["event_type"], row["metadata"]["session_id"]) for row in stored] == [(STARTED, unanswered)]


def test_shell_that_ended_before_its_start_was_known_gets_both_records(terminal, actor, flow, unanswered):
    terminal.holder.end(unanswered, "shell_exit")

    fresh = terminal.manager.create(actor, flow["group_id"], 80, 24)

    assert fresh["session_id"] != unanswered and terminal.open_count(actor) == 1
    assert terminal.records == [(STARTED, unanswered, None), (ENDED, unanswered, "shell_exit")]


def test_owner_closes_a_running_session(terminal, actor, flow, base_checkout):
    created, _ = terminal.start(actor, flow["group_id"])

    terminal.manager.close(actor, created["session_id"])

    assert terminal.ptys[0].terminated.is_set() and terminal.open_count(actor) == 0
    assert terminal.records[-1] == (ENDED, created["session_id"], "closed")


def test_closing_a_session_that_never_started_records_nothing(terminal, actor, flow, base_checkout):
    created = terminal.manager.create(actor, flow["group_id"], 80, 24)

    terminal.manager.close(actor, created["session_id"])

    assert terminal.manager.redeem(created["ticket"]) is None
    assert terminal.records == [] and terminal.open_count(actor) == 0


@pytest.mark.parametrize("who, status, code", [
    ({"user_id": "plain-member", "is_admin": False}, 403, "terminal_not_admin"),
    ({"user_id": "second-admin", "is_admin": True}, 404, "terminal_session_not_found"),
])
def test_only_the_owner_administrator_can_close_a_session(terminal, actor, flow, base_checkout, who, status, code):
    created, _ = terminal.start(actor, flow["group_id"])

    with pytest.raises(TerminalError) as refused:
        terminal.manager.close(who, created["session_id"])

    assert refusal(refused) == (status, code)
    assert not terminal.ptys[0].terminated.is_set()


def test_closing_an_ended_or_unknown_session_is_not_found(terminal, actor, flow, base_checkout):
    created, _ = terminal.start(actor, flow["group_id"])
    terminal.manager.close(actor, created["session_id"])

    for session_id in (created["session_id"], "ts_unknown"):
        with pytest.raises(TerminalError) as refused:
            terminal.manager.close(actor, session_id)
        assert refusal(refused) == (404, "terminal_session_not_found")
    assert [record[0] for record in terminal.records] == [STARTED, ENDED]


def test_shutdown_lets_go_of_every_shell_and_ends_none(terminal, actor, second_admin, flow, new_flow, base_checkout):
    terminal.start(actor, flow["group_id"])
    terminal.start(actor, new_flow()["group_id"])
    terminal.start(second_admin, flow["group_id"])

    terminal.manager.shutdown()

    assert [shell["attached"] for shell in terminal.holder.shells()] == [False] * 3
    assert not any(pty.terminated.is_set() for pty in terminal.ptys)
    assert [record[0] for record in terminal.records] == [STARTED] * 3


# -- the start/end record and the shell environment --------------------------------------------


def test_start_and_end_records_reach_the_event_log_without_keystrokes(terminal, actor, flow, base_checkout):
    terminal.start(actor, flow["group_id"])
    terminal.ptys[0].exit(0)
    wait.until(lambda: not terminal.holder.live)
    terminal.manager.record_ends()

    started, ended = terminal.stored_events(flow["project_id"])

    assert (started["event_type"], ended["event_type"]) == (STARTED, ENDED)
    assert started["actor_user_id"] == actor["user_id"] and started["group_id"] == flow["group_id"]
    assert set(started["metadata"]) == {"session_id", "flow_id", "cwd", "started_at"}
    assert ended["metadata"] == {**started["metadata"], "reason": "shell_exit", "exit_code": 0}


def test_shell_environment_drops_server_secrets():
    base = {"PATH": "/usr/bin", "SECRET_KEY": "s", "DB_PASSWORD": "p", "FLOWGATE_GIT_ENCRYPT_KEY": "k",
            "FLOWGATE_AGENT_PEPPER": "x", "MY_API_KEY": "y", "FLOWGATE_PORT": "8089", "LANG": "C"}

    env = terminal_pty.shell_env(base)

    assert env["PATH"] == "/usr/bin" and env["FLOWGATE_PORT"] == "8089"
    for secret in ("SECRET_KEY", "DB_PASSWORD", "FLOWGATE_GIT_ENCRYPT_KEY", "FLOWGATE_AGENT_PEPPER", "MY_API_KEY"):
        assert secret not in env
    if not terminal_pty.IS_WINDOWS:
        assert env["TERM"] == "xterm-256color" and "UTF-8" in env["LC_CTYPE"]


def test_default_shell_is_the_login_shell_of_the_os():
    argv = terminal_pty.default_shell_argv()

    if terminal_pty.IS_WINDOWS:
        assert "powershell" in argv[0].lower() or "pwsh" in argv[0].lower()
    else:
        assert argv[-1] == "-l" and argv[0].startswith("/")
