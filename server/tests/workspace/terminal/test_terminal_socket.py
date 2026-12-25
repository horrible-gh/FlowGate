"""Terminal WebSocket: shell start, frames both ways, the ways a session ends and refused tickets."""
import json

import pytest
from starlette.websockets import WebSocketDisconnect

from flowgate.workspace.terminal.holder_client import HolderError
from flowgate.workspace.terminal.pty import PtyError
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
        assert [shell["session_id"] for shell in terminal.holder.shells()] == [created["session_id"]]


def test_empty_replay_is_the_first_frame_of_a_new_shell(client, open_session, terminal):
    created = open_session()

    with terminal.connect(client, created["ticket"]) as ws:
        assert ws.receive_json() == {"type": "replay", "data": ""}


def test_output_from_before_the_connection_follows_the_empty_replay_once(client, open_session, terminal):
    terminal.holder.greeting = "prompt$ "

    with terminal.connect(client, open_session()["ticket"]) as ws:
        assert ws.receive_json() == {"type": "replay", "data": ""}
        assert terminal.until(ws, "output")[0]["data"] == "prompt$ "
        terminal.ptys[0].feed("next")
        frame, seen = terminal.until(ws, "output")
        assert frame["data"] == "next" and "replay" not in [other["type"] for other in seen]

    with terminal.connect(client, open_session(status=200)["ticket"]) as ws:
        assert ws.receive_json() == {"type": "replay", "data": "prompt$ next"}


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


def test_resize_frame_resizes_the_shell(client, open_session, terminal):
    created = open_session()

    with terminal.connect(client, created["ticket"]) as ws:
        terminal.until(ws, "card_running")
        ws.send_json({"type": "resize", "cols": 132, "rows": 50})

        wait.until(lambda: terminal.ptys[0].resizes == [(132, 50)])


def test_only_the_first_resize_to_the_size_the_shell_has_shows_it_another_size(client, open_session, terminal):
    created = open_session(cols=100, rows=30)

    with terminal.connect(client, created["ticket"]) as ws:
        terminal.until(ws, "card_running")
        for _ in range(2):
            ws.send_json({"type": "resize", "cols": 100, "rows": 30})
        ws.send_json({"type": "input", "data": "x"})

        wait.until(lambda: terminal.ptys[0].inputs)
        assert terminal.ptys[0].resizes == [(100, 29), (100, 30), (100, 30)]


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
        ws.send_json({"type": "resize", "cols": 110, "rows": 35})

        wait.until(lambda: terminal.ptys[0].resizes)
        assert terminal.ptys[0].resizes == [(110, 35)]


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


def test_closing_the_window_leaves_the_shell_running(client, open_session, terminal):
    created = open_session()

    with terminal.connect(client, created["ticket"]) as ws:
        terminal.until(ws, "card_running")

    wait.until(lambda: not terminal.holder.shells()[0]["attached"])
    assert not terminal.ptys[0].terminated.is_set()
    assert client.get("/api/v1/terminal/status").json()["active_sessions"] == 1
    assert terminal.records == [("terminal_session_started", created["session_id"], None)]


def test_deleting_the_session_while_connected_sends_closed(client, open_session, terminal):
    created = open_session()

    with terminal.connect(client, created["ticket"]) as ws:
        terminal.until(ws, "card_running")
        response = client.delete(f"/api/v1/terminal/sessions/{created['session_id']}")

        assert response.status_code == 204
        assert terminal.until(ws, "exit")[0] == {"type": "exit", "reason": "closed", "code": None}
    assert terminal.ptys[0].terminated.is_set()


def shut_down(terminal):
    terminal.manager.shutdown()


def lose_the_holder(terminal):
    terminal.holder.drop_connections()


def break_the_card_probe(terminal):
    terminal.probe_error = RuntimeError("lease store is down")


@pytest.mark.parametrize("trouble", [shut_down, lose_the_holder, break_the_card_probe])
def test_trouble_on_the_server_closes_the_socket_without_a_last_frame_and_keeps_the_shell(client, open_session,
                                                                                         terminal, trouble):
    created = open_session()

    with terminal.connect(client, created["ticket"]) as ws:
        terminal.until(ws, "card_running")
        trouble(terminal)

        with pytest.raises(WebSocketDisconnect) as closed:
            ws.receive_json()
        assert closed.value.code == 1011
    assert not terminal.ptys[0].terminated.is_set()
    assert terminal.records == [("terminal_session_started", created["session_id"], None)]


@pytest.mark.parametrize("server_ends_it", [False, True])
def test_shell_gets_its_size_back_when_the_connection_ends_while_it_sees_another(client, open_session, terminal,
                                                                               server_ends_it):
    terminal.manager.redraw_pause = 60
    created = open_session(cols=100, rows=30)

    with terminal.connect(client, created["ticket"]) as ws:
        terminal.until(ws, "card_running")
        ws.send_json({"type": "resize", "cols": 100, "rows": 30})
        wait.until(lambda: terminal.ptys[0].resizes == [(100, 29)])
        if server_ends_it:
            shut_down(terminal)

    wait.until(lambda: terminal.ptys[0].resizes == [(100, 29), (100, 30)])
    wait.until(lambda: not terminal.holder.shells()[0]["attached"])
    assert not terminal.ptys[0].terminated.is_set()


# -- shell start failures ----------------------------------------------------------------------


def test_shell_that_cannot_start_reports_why_and_frees_the_slot(client, open_session, terminal):
    terminal.start_error = PtyError("no shell")
    created = open_session()

    with terminal.connect(client, created["ticket"]) as ws:
        assert ws.receive_json() == {"type": "exit", "reason": "error", "code": None, "message": "no shell"}
    assert client.get("/api/v1/terminal/status").json()["active_sessions"] == 0
    assert terminal.records == []


def test_unexpected_start_failure_reports_an_error_without_details(client, open_session, terminal):
    terminal.start_error = HolderError("secret internal detail", "internal")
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
