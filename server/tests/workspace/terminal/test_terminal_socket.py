"""Terminal WebSocket: shell start, frames both ways, the ways a session ends and refused tickets."""
import json

import pytest
from starlette.websockets import WebSocketDisconnect

from testkit import wait

HANGUL = "한글"          # two Hangul syllables, kept as escapes in the source
ENDED = "terminal_session_ended"


def refused(terminal, client, ticket):
    """Assert that the socket does not open for ``ticket`` and no shell was started for it."""
    with pytest.raises(WebSocketDisconnect):
        with terminal.connect(client, ticket) as ws:
            ws.receive_json()
    assert terminal.ptys == []


# -- starting the shell ------------------------------------------------------------------------


def test_ticket_starts_the_shell_in_the_folder_without_a_login_token(anonymous_client, open_session, terminal,
                                                                      base_checkout):
    created = open_session(cols=120, rows=40)

    with terminal.connect(anonymous_client, created["ticket"]) as ws:
        frame, _ = terminal.until(ws, "card_running")

        assert frame == {"type": "card_running", "value": False}
        pty = terminal.ptys[0]
        assert (pty.cwd, pty.size, pty.argv) == (str(base_checkout), (120, 40), ["fake-shell"])
        assert terminal.manager.get(created["session_id"]).state == "running"


def test_card_running_is_reported_first_and_again_when_it_changes(client, open_session, terminal):
    terminal.card = True
    created = open_session()

    with terminal.connect(client, created["ticket"]) as ws:
        assert terminal.until(ws, "card_running")[0] == {"type": "card_running", "value": True}
        terminal.card = False
        assert terminal.until(ws, "card_running")[0] == {"type": "card_running", "value": False}
        terminal.card = True
        assert terminal.until(ws, "card_running")[0] == {"type": "card_running", "value": True}


# -- frames ------------------------------------------------------------------------------------


def test_input_frame_reaches_the_shell_and_its_output_comes_back(client, open_session, terminal):
    created = open_session()

    with terminal.connect(client, created["ticket"]) as ws:
        terminal.until(ws, "card_running")
        ws.send_json({"type": "input", "data": f"echo {HANGUL}\r"})
        frame, _ = terminal.until(ws, "output")

        assert frame == {"type": "output", "data": f"{HANGUL}\r\n"}
        assert terminal.ptys[0].inputs == [f"echo {HANGUL}\r"]


def test_shell_output_is_passed_on_as_output_frames(client, open_session, terminal):
    created = open_session()

    with terminal.connect(client, created["ticket"]) as ws:
        terminal.until(ws, "card_running")
        terminal.ptys[0].feed("total 0\r\n")
        terminal.ptys[0].feed("prompt$ ")

        assert terminal.until(ws, "output")[0]["data"] == "total 0\r\n"
        assert terminal.until(ws, "output")[0]["data"] == "prompt$ "


def test_binary_frame_is_read_as_utf8_text(client, open_session, terminal):
    created = open_session()

    with terminal.connect(client, created["ticket"]) as ws:
        terminal.until(ws, "card_running")
        ws.send_bytes(json.dumps({"type": "input", "data": f"ls {HANGUL}\r"}).encode("utf-8"))

        wait.until(lambda: terminal.ptys[0].inputs == [f"ls {HANGUL}\r"])


def test_input_longer_than_a_million_characters_is_cut(client, open_session, terminal):
    created = open_session()

    with terminal.connect(client, created["ticket"]) as ws:
        terminal.until(ws, "card_running")
        ws.send_json({"type": "input", "data": "a" * 1_000_001})

        wait.until(lambda: terminal.ptys[0].inputs)
        assert len(terminal.ptys[0].inputs[0]) == 1_000_000


def test_resize_frame_resizes_the_shell_and_the_session(client, open_session, terminal):
    created = open_session()

    with terminal.connect(client, created["ticket"]) as ws:
        terminal.until(ws, "card_running")
        ws.send_json({"type": "resize", "cols": 132, "rows": 50})

        wait.until(lambda: terminal.ptys[0].resizes == [(132, 50)])
        session = terminal.manager.get(created["session_id"])
        assert (session.cols, session.rows) == (132, 50)


@pytest.mark.parametrize("bad", [
    {"type": "resize", "cols": 0, "rows": 50},
    {"type": "resize", "cols": 50, "rows": 1001},
    {"type": "resize", "cols": "80", "rows": 24},
    {"type": "resize", "cols": True, "rows": 24},
    {"type": "resize", "cols": 80},
])
def test_invalid_resize_frame_is_ignored(client, open_session, terminal, bad):
    created = open_session()

    with terminal.connect(client, created["ticket"]) as ws:
        terminal.until(ws, "card_running")
        ws.send_json(bad)
        ws.send_json({"type": "resize", "cols": 100, "rows": 30})

        wait.until(lambda: terminal.ptys[0].resizes)
        assert terminal.ptys[0].resizes == [(100, 30)]


def test_unreadable_frames_are_ignored_and_the_session_goes_on(client, open_session, terminal):
    created = open_session()

    with terminal.connect(client, created["ticket"]) as ws:
        terminal.until(ws, "card_running")
        for junk in ("", "not json", "[1, 2]", '{"type": "unknown"}', '{"type": "input"}',
                     '{"type": "input", "data": ""}', '{"type": "input", "data": 5}'):
            ws.send_text(junk)
        ws.send_json({"type": "input", "data": "x"})

        wait.until(lambda: terminal.ptys[0].inputs)
        assert terminal.ptys[0].inputs == ["x"]


def test_busy_frame_follows_the_processes_started_by_the_shell(client, open_session, terminal):
    created = open_session()

    with terminal.connect(client, created["ticket"]) as ws:
        terminal.until(ws, "card_running")
        terminal.ptys[0].children = True
        assert terminal.until(ws, "busy")[0] == {"type": "busy", "value": True}
        terminal.ptys[0].children = False
        assert terminal.until(ws, "busy")[0] == {"type": "busy", "value": False}


# -- the ways a session ends -------------------------------------------------------------------


def test_shell_exit_sends_the_exit_code_and_closes_the_socket(client, open_session, terminal):
    created = open_session()

    with terminal.connect(client, created["ticket"]) as ws:
        terminal.until(ws, "card_running")
        terminal.ptys[0].exit(3)

        assert terminal.until(ws, "exit")[0] == {"type": "exit", "reason": "shell_exit", "code": 3}
        with pytest.raises(WebSocketDisconnect) as closed:
            ws.receive_json()
        assert closed.value.code == 1000
    wait.until(lambda: (ENDED, created["session_id"], "shell_exit") in terminal.records)
    wait.until(lambda: client.get("/api/v1/terminal/status").json()["active_sessions"] == 0)


def test_closing_the_window_ends_the_shell_and_frees_the_slot(client, open_session, terminal):
    created = open_session()

    with terminal.connect(client, created["ticket"]) as ws:
        terminal.until(ws, "card_running")

    wait.until(terminal.ptys[0].terminated.is_set)
    wait.until(lambda: client.get("/api/v1/terminal/status").json()["active_sessions"] == 0)
    assert ("terminal_session_started", created["session_id"], None) in terminal.records
    assert (ENDED, created["session_id"], "closed") in terminal.records


def test_deleting_the_session_while_connected_sends_closed(client, open_session, terminal):
    created = open_session()

    with terminal.connect(client, created["ticket"]) as ws:
        terminal.until(ws, "card_running")
        response = client.delete(f"/api/v1/terminal/sessions/{created['session_id']}")

        assert response.status_code == 204
        assert terminal.until(ws, "exit")[0] == {"type": "exit", "reason": "closed", "code": None}
    assert terminal.ptys[0].terminated.is_set()


def test_thirty_minutes_without_input_or_output_end_the_session(client, open_session, terminal):
    created = open_session()

    with terminal.connect(client, created["ticket"]) as ws:
        terminal.until(ws, "card_running")
        terminal.clock.advance(29 * 60)
        ws.send_json({"type": "input", "data": "x"})                  # activity restarts the count
        wait.until(lambda: terminal.ptys[0].inputs == ["x"])
        terminal.clock.advance(29 * 60)
        wait.never(terminal.ptys[0].terminated.is_set, duration=0.2)
        terminal.clock.advance(61)

        assert terminal.until(ws, "exit")[0] == {"type": "exit", "reason": "idle_timeout", "code": None}
    assert terminal.ptys[0].terminated.is_set()
    assert (ENDED, created["session_id"], "idle_timeout") in terminal.records


def test_server_shutdown_ends_the_connected_session(client, open_session, terminal):
    created = open_session()

    with terminal.connect(client, created["ticket"]) as ws:
        terminal.until(ws, "card_running")
        terminal.manager.shutdown()

        assert terminal.ptys[0].terminated.is_set()
        assert terminal.until(ws, "exit")[0]["reason"] == "closed"


def test_failing_card_probe_ends_the_session_with_an_error(client, open_session, terminal):
    terminal.probe_error = RuntimeError("lease store is down")
    created = open_session()

    with terminal.connect(client, created["ticket"]) as ws:
        assert terminal.until(ws, "exit")[0] == {"type": "exit", "reason": "error", "code": None}
    wait.until(lambda: (ENDED, created["session_id"], "error") in terminal.records)
    assert terminal.ptys[0].terminated.is_set()


# -- shell start failures ----------------------------------------------------------------------


def test_shell_that_cannot_start_reports_why_and_frees_the_slot(client, open_session, terminal):
    from flowgate.workspace.terminal.pty import PtyError

    terminal.start_error = PtyError("no shell")
    created = open_session()

    with terminal.connect(client, created["ticket"]) as ws:
        assert ws.receive_json() == {"type": "exit", "reason": "error", "code": None, "message": "no shell"}
    assert client.get("/api/v1/terminal/status").json()["active_sessions"] == 0
    assert terminal.records == []


def test_unexpected_start_failure_reports_an_error_without_details(client, open_session, terminal):
    terminal.start_error = RuntimeError("secret internal detail")
    created = open_session()

    with terminal.connect(client, created["ticket"]) as ws:
        assert ws.receive_json() == {"type": "exit", "reason": "error", "code": None}
    assert client.get("/api/v1/terminal/status").json()["active_sessions"] == 0


# -- tickets -----------------------------------------------------------------------------------


@pytest.mark.parametrize("ticket", ["made-up", "", "t" * 129])
def test_unknown_or_malformed_ticket_does_not_open_the_socket(anonymous_client, terminal, ticket):
    refused(terminal, anonymous_client, ticket)


def test_ticket_works_only_once(client, open_session, terminal):
    created = open_session()

    with terminal.connect(client, created["ticket"]) as ws:
        terminal.until(ws, "card_running")
        with pytest.raises(WebSocketDisconnect):
            with terminal.connect(client, created["ticket"]) as again:
                again.receive_json()

    assert len(terminal.ptys) == 1


def test_expired_ticket_does_not_open_the_socket_and_frees_the_slot(client, open_session, terminal):
    created = open_session()
    terminal.clock.advance(31)

    refused(terminal, client, created["ticket"])

    assert open_session()["session_id"] != created["session_id"]


def test_ticket_of_a_deleted_session_does_not_open_the_socket(client, open_session, terminal):
    created = open_session()
    client.delete(f"/api/v1/terminal/sessions/{created['session_id']}")

    refused(terminal, client, created["ticket"])
