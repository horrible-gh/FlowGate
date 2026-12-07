"""TerminalManager: limits, one-time tickets and the pending -> attached -> running -> ended life of a session."""
import pytest

from flowgate.workspace.terminal import pty as terminal_pty
from flowgate.workspace.terminal.sessions import TerminalError

STARTED, ENDED = "terminal_session_started", "terminal_session_ended"


def refusal(excinfo):
    return excinfo.value.status, excinfo.value.code


# -- creating a session ------------------------------------------------------------------------


def test_create_makes_a_pending_session_with_a_ticket_and_no_shell(terminal, actor, flow, base_checkout):
    created = terminal.manager.create(actor, flow["group_id"], 120, 40)

    session = terminal.manager.get(created["session_id"])
    assert (session.state, session.pty, session.cwd) == ("pending", None, str(base_checkout))
    assert (session.cols, session.rows, session.flow_id) == (120, 40, flow["group_id"])
    assert created["ticket"] and created["ticket_expires_in"] == 30 and created["cwd"] == str(base_checkout)
    assert terminal.ptys == [] and terminal.records == []


@pytest.mark.parametrize("asked, kept", [
    ((5000, 0), (1000, 1)),
    ((-5, 2000), (1, 1000)),
    (("wide", None), (80, 24)),
])
def test_create_keeps_the_dimensions_inside_the_allowed_range(terminal, actor, flow, base_checkout, asked, kept):
    created = terminal.manager.create(actor, flow["group_id"], *asked)

    session = terminal.manager.get(created["session_id"])
    assert (session.cols, session.rows) == kept


@pytest.mark.parametrize("user", [{"user_id": "u1", "is_admin": False}, {"user_id": "", "is_admin": True}, {}])
def test_create_needs_an_administrator_with_an_identity(terminal, flow, base_checkout, user):
    with pytest.raises(TerminalError) as refused:
        terminal.manager.create(user, flow["group_id"], 80, 24)

    assert refusal(refused) == (403, "terminal_not_admin")
    assert terminal.manager.open_count() == 0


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
    assert terminal.manager.open_count() == 0


def test_create_refuses_a_second_session_for_the_flow_and_names_the_first(terminal, actor, flow, base_checkout):
    first = terminal.manager.create(actor, flow["group_id"], 80, 24)

    with pytest.raises(TerminalError) as refused:
        terminal.manager.create(actor, flow["group_id"], 80, 24)

    assert refusal(refused) == (409, "terminal_flow_session_exists")
    assert refused.value.body()["session_id"] == first["session_id"]


def test_create_refuses_a_fourth_session_of_one_person_but_not_of_another(terminal, actor, second_admin, flow,
                                                                          new_flow, base_checkout):
    for _ in range(3):
        terminal.manager.create(actor, new_flow()["group_id"], 80, 24)

    with pytest.raises(TerminalError) as refused:
        terminal.manager.create(actor, flow["group_id"], 80, 24)

    assert refusal(refused) == (409, "terminal_session_limit")
    assert refused.value.details == {"max_sessions": 3}
    assert terminal.manager.create(second_admin, flow["group_id"], 80, 24)["session_id"]


def test_an_ended_session_frees_its_slot(terminal, actor, flow, base_checkout):
    first = terminal.manager.create(actor, flow["group_id"], 80, 24)
    terminal.manager.end(terminal.manager.get(first["session_id"]), "closed")

    second = terminal.manager.create(actor, flow["group_id"], 80, 24)

    assert second["session_id"] != first["session_id"]


def test_error_body_repeats_the_details_at_the_top_level():
    error = TerminalError(409, "some_code", "Some message.", session_id="ts_1")

    assert error.body() == {"ok": False, "session_id": "ts_1",
                            "error": {"code": "some_code", "message": "Some message.",
                                      "details": {"session_id": "ts_1"}}}


# -- tickets -----------------------------------------------------------------------------------


def test_redeeming_a_ticket_attaches_the_session_once(terminal, actor, flow, base_checkout):
    created = terminal.manager.create(actor, flow["group_id"], 80, 24)

    session = terminal.manager.redeem(created["ticket"])

    assert session.state == "attached" and session.session_id == created["session_id"]
    assert terminal.manager.redeem(created["ticket"]) is None
    assert terminal.manager.get(created["session_id"]).state == "attached"


@pytest.mark.parametrize("ticket", ["", "made-up"])
def test_unknown_ticket_opens_nothing(terminal, ticket):
    assert terminal.manager.redeem(ticket) is None


@pytest.mark.parametrize("waited, opens", [(30, True), (31, False)])
def test_ticket_is_valid_for_thirty_seconds(terminal, actor, flow, base_checkout, waited, opens):
    created = terminal.manager.create(actor, flow["group_id"], 80, 24)
    terminal.clock.advance(waited)

    session = terminal.manager.redeem(created["ticket"])

    assert (session is not None) is opens
    assert (terminal.manager.get(created["session_id"]) is not None) is opens


def test_expired_ticket_frees_the_slot_of_its_flow(terminal, actor, flow, base_checkout):
    created = terminal.manager.create(actor, flow["group_id"], 80, 24)
    terminal.clock.advance(31)

    terminal.manager.reap_expired()

    assert terminal.manager.get(created["session_id"]) is None
    assert terminal.manager.create(actor, flow["group_id"], 80, 24)["session_id"]


def test_reaping_leaves_sessions_that_were_attached_in_time(terminal, actor, flow, new_flow, base_checkout):
    unused = terminal.manager.create(actor, flow["group_id"], 80, 24)
    _, attached = terminal.attach(actor, new_flow()["group_id"])
    terminal.clock.advance(31)

    terminal.manager.reap_expired()

    assert terminal.manager.get(unused["session_id"]) is None
    assert terminal.manager.get(attached.session_id) is attached and attached.state == "attached"


# -- starting and ending the shell -------------------------------------------------------------


def test_spawn_starts_the_shell_in_the_folder_and_records_the_start(terminal, actor, flow, base_checkout):
    _, session = terminal.start(actor, flow["group_id"], 132, 43)

    pty = terminal.ptys[0]
    assert session.state == "running" and session.pty is pty and session.started_at
    assert (pty.argv, pty.cwd, pty.size) == (["fake-shell"], str(base_checkout), (132, 43))
    assert "PATH" in pty.env and "SECRET_KEY" not in pty.env
    assert terminal.records == [(STARTED, session.session_id, None)]


def test_a_session_closed_while_its_shell_starts_does_not_leak_the_shell(terminal, actor, flow, base_checkout):
    _, session = terminal.attach(actor, flow["group_id"])
    terminal.before_open = lambda: terminal.manager.end(session, "closed")

    terminal.manager.spawn(session)

    assert session.state == "ended" and session.pty is None
    assert terminal.ptys[0].terminated.is_set()
    assert terminal.records == []


def test_end_kills_the_shell_records_it_and_frees_the_slot(terminal, actor, flow, base_checkout):
    _, session = terminal.start(actor, flow["group_id"])
    terminal.ptys[0].code = 3

    assert terminal.manager.end(session, "closed") is True

    assert terminal.ptys[0].terminated.is_set()
    assert (session.state, session.end_reason, session.exit_code) == ("ended", "closed", 3)
    assert terminal.records[-1] == (ENDED, session.session_id, "closed")
    assert terminal.manager.get(session.session_id) is None and terminal.manager.open_count() == 0


def test_end_prefers_the_exit_code_it_is_given(terminal, actor, flow, base_checkout):
    _, session = terminal.start(actor, flow["group_id"])
    terminal.ptys[0].code = 3

    terminal.manager.end(session, "shell_exit", 7)

    assert session.exit_code == 7


def test_ending_twice_records_once(terminal, actor, flow, base_checkout):
    _, session = terminal.start(actor, flow["group_id"])
    terminal.manager.end(session, "closed")

    assert terminal.manager.end(session, "idle_timeout") is False

    assert session.end_reason == "closed"
    assert [record[0] for record in terminal.records] == [STARTED, ENDED]


def test_ending_a_session_that_never_started_records_nothing(terminal, actor, flow, base_checkout):
    _, session = terminal.attach(actor, flow["group_id"])

    assert terminal.manager.end(session, "closed") is True

    assert session.state == "ended" and session.pty is None
    assert terminal.records == [] and terminal.manager.open_count() == 0


def test_end_completes_when_the_shell_cannot_be_terminated(terminal, actor, flow, base_checkout):
    terminal.terminate_error = RuntimeError("stuck process")
    _, session = terminal.start(actor, flow["group_id"])

    assert terminal.manager.end(session, "error") is True

    assert session.state == "ended" and terminal.records[-1] == (ENDED, session.session_id, "error")


def test_owner_closes_a_running_session(terminal, actor, flow, base_checkout):
    _, session = terminal.start(actor, flow["group_id"])

    terminal.manager.close(actor, session.session_id)

    assert (session.state, session.end_reason) == ("ended", "closed")


@pytest.mark.parametrize("who, status, code", [
    ({"user_id": "plain-member", "is_admin": False}, 403, "terminal_not_admin"),
    ({"user_id": "second-admin", "is_admin": True}, 404, "terminal_session_not_found"),
])
def test_only_the_owner_administrator_can_close_a_session(terminal, actor, flow, base_checkout, who, status, code):
    _, session = terminal.start(actor, flow["group_id"])

    with pytest.raises(TerminalError) as refused:
        terminal.manager.close(who, session.session_id)

    assert refusal(refused) == (status, code)
    assert session.state == "running"


def test_closing_an_ended_or_unknown_session_is_not_found(terminal, actor, flow, base_checkout):
    _, session = terminal.start(actor, flow["group_id"])
    terminal.manager.end(session, "closed")

    for session_id in (session.session_id, "ts_unknown"):
        with pytest.raises(TerminalError) as refused:
            terminal.manager.close(actor, session_id)
        assert refusal(refused) == (404, "terminal_session_not_found")


def test_idle_time_counts_from_the_last_touch(terminal, actor, flow, base_checkout):
    _, session = terminal.start(actor, flow["group_id"])

    terminal.clock.advance(100)
    waited = terminal.manager.idle_for(session)
    terminal.manager.touch(session)

    assert waited == 100 and terminal.manager.idle_for(session) == 0


def test_shutdown_ends_every_session(terminal, actor, flow, new_flow, base_checkout):
    _, first = terminal.start(actor, flow["group_id"])
    _, second = terminal.start(actor, new_flow()["group_id"])
    terminal.attach({"user_id": "second-admin", "is_admin": True}, flow["group_id"])
    assert terminal.manager.open_count() == 3

    terminal.manager.shutdown()

    assert terminal.manager.open_count() == 0
    assert all(pty.terminated.is_set() for pty in terminal.ptys)
    assert [record[2] for record in terminal.records if record[0] == ENDED] == ["closed", "closed"]


# -- the start/end record and the shell environment --------------------------------------------


def test_start_and_end_records_reach_the_event_log_without_keystrokes(terminal, actor, flow, base_checkout):
    _, session = terminal.start(actor, flow["group_id"])
    terminal.manager.end(session, "shell_exit", 0)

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
