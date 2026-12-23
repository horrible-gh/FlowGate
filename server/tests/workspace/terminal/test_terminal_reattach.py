"""Coming back to a shell: after a lost socket, a server restart, on another screen, and when it has ended."""
import asyncio
import re
import sys

import pytest
from starlette.websockets import WebSocketDisconnect

from flowgate.infra.storage import paths
from flowgate.workspace.terminal.holder_client import HolderClient
from flowgate.workspace.terminal.sessions import ShellEnded, TerminalManager, serve_websocket
from testkit import wait

STARTED, ENDED = "terminal_session_started", "terminal_session_ended"
SESSIONS = "/api/v1/terminal/sessions"


@pytest.fixture
def ask(client, flow, base_checkout):
    """``ask(client_id=...)``: the response to a request for the terminal of the Flow."""
    return lambda **fields: client.post(SESSIONS, json={"flow_id": flow["group_id"], **fields})


@pytest.fixture
def left_shell(client, open_session, terminal):
    """A shell with some output whose socket has closed; returns its session id."""
    created = open_session(client_id="tab-1")
    with terminal.connect(client, created["ticket"]) as ws:
        ws.send_json({"type": "input", "data": "echo before\r"})
        terminal.until(ws, "output")
    wait.until(lambda: not terminal.holder.shells()[0]["attached"])
    return created["session_id"]


def error_of(response) -> tuple:
    return response.status_code, response.json()["error"]["code"]


def stored(terminal, flow) -> list[tuple]:
    """``(event, reason)`` of every terminal row in the event log."""
    return [(row["event_type"], row["metadata"].get("reason")) for row in terminal.stored_events(flow["project_id"])]


def assert_closed(ws, code: int) -> None:
    with pytest.raises(WebSocketDisconnect) as closed:
        ws.receive_json()
    assert closed.value.code == code


# -- the same shell again ----------------------------------------------------------------------


def test_lost_socket_comes_back_to_the_same_shell_with_its_output_first(client, open_session, left_shell, terminal):
    terminal.ptys[0].feed("missed\r\n")
    wait.until(lambda: "missed" in terminal.holder.live[left_shell].recent)

    again = open_session(client_id="tab-1", session_id=left_shell, status=200)

    assert again["session_id"] == left_shell and again["resumed"] is True
    with terminal.connect(client, again["ticket"]) as ws:
        assert ws.receive_json() == {"type": "replay", "data": "before\r\nmissed\r\n"}
        terminal.ptys[0].feed("after\r\n")
        frame, seen = terminal.until(ws, "output")
        assert frame["data"] == "after\r\n" and "replay" not in [other["type"] for other in seen]
    assert len(terminal.ptys) == 1


def test_restarted_server_finds_the_shell(client, open_session, left_shell, flow, terminal):
    terminal.restart_server()

    status = client.get("/api/v1/terminal/status", params={"flow_id": flow["group_id"]}).json()
    again = open_session(client_id="tab-1", status=200)

    assert status["flow_session_id"] == left_shell and status["active_sessions"] == 1
    with terminal.connect(client, again["ticket"]) as ws:
        assert ws.receive_json() == {"type": "replay", "data": "before\r\n"}
        ws.send_json({"type": "input", "data": "echo same\r"})
        assert terminal.until(ws, "output")[0]["data"] == "same\r\n"
    assert len(terminal.ptys) == 1
    assert terminal.records == [(STARTED, left_shell, None)]


def test_shell_nobody_uses_for_hours_is_still_there(client, open_session, left_shell, terminal):
    terminal.clock.advance(5 * 60 * 60)

    assert client.get("/api/v1/terminal/status").json()["active_sessions"] == 1
    assert open_session(status=200)["session_id"] == left_shell
    assert not terminal.ptys[0].terminated.is_set()


def test_shells_of_a_restarted_server_count_towards_the_limit(actor, flow, new_flow, ask, terminal):
    for _ in range(3):
        terminal.start(actor, new_flow()["group_id"])
    terminal.restart_server()

    assert error_of(ask()) == (409, "terminal_session_limit")


def test_unused_ticket_for_a_live_shell_expires_alone(client, open_session, left_shell, terminal):
    unused = open_session(status=200)
    terminal.clock.advance(31)

    with pytest.raises(WebSocketDisconnect):
        with terminal.connect(client, unused["ticket"]) as ws:
            ws.receive_json()

    assert open_session(status=200)["session_id"] == left_shell
    assert not terminal.ptys[0].terminated.is_set()


# -- another screen ----------------------------------------------------------------------------


def test_another_screen_takes_the_shell_over_and_the_first_is_told(client, open_session, terminal):
    first = open_session(client_id="tab-1")
    with terminal.connect(client, first["ticket"]) as old:
        terminal.until(old, "card_running")
        second = open_session(client_id="tab-2", status=200)

        with terminal.connect(client, second["ticket"]) as new:
            assert new.receive_json()["type"] == "replay"
            assert terminal.until(old, "detached")[0] == {"type": "detached"}
            assert_closed(old, 1000)
            new.send_json({"type": "input", "data": "echo mine\r"})
            assert terminal.until(new, "output")[0]["data"] == "mine\r\n"

    assert second["session_id"] == first["session_id"] and len(terminal.ptys) == 1


@pytest.mark.parametrize("client_id, status", [("tab-1", 200), ("tab-2", 409), (None, 409)])
def test_without_take_over_only_the_connected_screen_itself_gets_a_ticket(client, open_session, ask, terminal,
                                                                          client_id, status):
    created = open_session(client_id="tab-1")
    with terminal.connect(client, created["ticket"]) as ws:
        terminal.until(ws, "card_running")

        response = ask(client_id=client_id, take_over=False)

        assert response.status_code == status
        if status == 409:
            assert error_of(response) == (409, "terminal_session_in_use")


def test_without_take_over_a_shell_nobody_watches_is_given(ask, left_shell):
    response = ask(client_id="tab-2", take_over=False)

    assert response.status_code == 200 and response.json()["session_id"] == left_shell


def test_ticket_without_take_over_leaves_the_shell_to_a_screen_that_came_meanwhile(client, open_session, left_shell,
                                                                                  terminal):
    waiting = open_session(client_id="tab-1", take_over=False, status=200)
    newer = open_session(client_id="tab-2", status=200)
    with terminal.connect(client, newer["ticket"]) as ws:
        terminal.until(ws, "card_running")

        with terminal.connect(client, waiting["ticket"]) as late:
            assert late.receive_json() == {"type": "detached"}

        ws.send_json({"type": "input", "data": "echo still\r"})
        assert terminal.until(ws, "output")[0]["data"] == "still\r\n"


class GoneSocket:
    """A socket whose screen is gone before it is accepted."""

    async def accept(self):
        raise RuntimeError("the screen is gone")


def fail_to_accept(client, terminal, ticket):
    with pytest.raises(RuntimeError):
        asyncio.run(serve_websocket(GoneSocket(), ticket, terminal.manager))


def fail_to_attach(client, terminal, ticket):
    terminal.holder.lose_attach = True
    with terminal.connect(client, ticket) as ws:
        assert_closed(ws, 1011)


@pytest.mark.parametrize("fail", [fail_to_accept, fail_to_attach])
def test_switch_that_fails_leaves_the_shell_in_use_by_the_screen_that_has_it(client, open_session, ask, terminal, fail):
    first = open_session(client_id="tab-1")
    with terminal.connect(client, first["ticket"]) as ws:
        terminal.until(ws, "card_running")

        fail(client, terminal, open_session(client_id="tab-2", status=200)["ticket"])

        assert error_of(ask(client_id="tab-3", take_over=False)) == (409, "terminal_session_in_use")
        assert ask(client_id="tab-1", take_over=False).status_code == 200
        ws.send_json({"type": "input", "data": "echo still\r"})
        assert terminal.until(ws, "output")[0]["data"] == "still\r\n"


# -- the shell has ended -----------------------------------------------------------------------


def exit_by_itself(terminal, session_id):
    terminal.ptys[0].exit(7)
    wait.until(lambda: session_id in terminal.holder.records)


def reboot(terminal, _session_id):
    terminal.restart_server(meanwhile=terminal.holder.reboot)


def close_it(terminal, session_id):
    terminal.holder.close(session_id)


@pytest.mark.parametrize("end, reason, code", [(exit_by_itself, "shell_exit", 7), (reboot, "reboot", None),
                                               (close_it, "closed", None)])
def test_asking_for_an_ended_shell_says_why_it_ended_and_opens_no_other(ask, left_shell, terminal, end, reason, code):
    end(terminal, left_shell)

    response = ask(client_id="tab-1", session_id=left_shell)

    assert error_of(response) == (409, "terminal_session_ended")
    assert response.json()["error"]["details"] == {"reason": reason, "exit_code": code}
    assert len(terminal.ptys) == 1
    fresh = ask(client_id="tab-1")
    assert fresh.status_code == 201 and fresh.json()["session_id"] != left_shell


def test_end_of_another_persons_shell_is_not_told(ask, second_admin, flow, base_checkout, terminal):
    created, _ = terminal.start(second_admin, flow["group_id"])
    terminal.manager.close(second_admin, created["session_id"])

    response = ask(session_id=created["session_id"])

    assert error_of(response) == (409, "terminal_session_ended")
    assert response.json()["error"]["details"] == {"reason": "error", "exit_code": None}


def test_shell_that_ends_before_the_ticket_is_used_sends_its_exit(client, open_session, left_shell, terminal):
    again = open_session(status=200)
    exit_by_itself(terminal, left_shell)

    with terminal.connect(client, again["ticket"]) as ws:
        assert ws.receive_json() == {"type": "exit", "reason": "shell_exit", "code": 7}


def test_end_while_the_server_was_off_is_recorded_once(client, left_shell, flow, terminal):
    terminal.restart_server(meanwhile=lambda: exit_by_itself(terminal, left_shell))
    assert terminal.records == [(STARTED, left_shell, None)]

    for _ in range(2):
        assert client.get(SESSIONS).json()["sessions"] == []
    terminal.restart_server()
    assert client.get(SESSIONS).json()["sessions"] == []

    assert terminal.records == [(STARTED, left_shell, None), (ENDED, left_shell, "shell_exit")]
    ended = terminal.stored_events(flow["project_id"])[-1]
    assert (ended["metadata"]["reason"], ended["metadata"]["exit_code"]) == ("shell_exit", 7)


def test_end_that_could_not_be_stored_is_stored_at_a_later_contact(client, left_shell, flow, terminal):
    terminal.record_error = RuntimeError("the database is down")
    exit_by_itself(terminal, left_shell)
    assert client.get(SESSIONS).json()["sessions"] == []
    assert not terminal.holder.records[left_shell]["acknowledged"]

    terminal.record_error = None
    for _ in range(2):
        assert client.get(SESSIONS).json()["sessions"] == []

    assert terminal.holder.records[left_shell]["acknowledged"]
    assert stored(terminal, flow) == [(STARTED, None), (ENDED, "shell_exit")]


def test_end_stored_right_before_the_server_stopped_is_not_stored_again(client, left_shell, flow, terminal):
    exit_by_itself(terminal, left_shell)
    terminal.holder.lose_acknowledge = True
    assert client.get(SESSIONS).status_code == 503
    assert not terminal.holder.records[left_shell]["acknowledged"]

    terminal.restart_server()
    assert client.get(SESSIONS).json()["sessions"] == []

    assert terminal.holder.records[left_shell]["acknowledged"]
    assert stored(terminal, flow) == [(STARTED, None), (ENDED, "shell_exit")]


# -- the real holder ---------------------------------------------------------------------------

# Two programs that keep a number and answer with their process id and that number. The echo of a typed line never
# looks like an answer.
ADDER = ("import os, sys\ntotal = 0\nfor line in sys.stdin:\n"
         "    total += int(line)\n    print('sum', os.getpid(), total)\n")
PROGRAMS = [
    pytest.param([sys.executable, "-u", "-c", ADDER], "3\n", "4\n", id="program"),
    pytest.param(["/bin/sh"], "kept=3; echo sum $$ $kept\n", "kept=$((kept + 4)); echo sum $$ $kept\n", id="shell",
                 marks=pytest.mark.skipif(sys.platform == "win32", reason="/bin/sh")),
]


@pytest.fixture
def new_server(terminal):
    """``new_server(argv)``: the manager of a server that has just started, on a real holder process."""
    yield lambda argv: TerminalManager(shell_argv=lambda: argv)
    HolderClient(paths.get_storage_root()).stop_holder()


def process_that_answers(conn, total: int) -> str:
    """Reads on until the answer ``total`` arrives and returns the process id in it."""
    seen = []

    def found():
        frame = conn.attachment.read(timeout=0.1)
        seen.append(frame["data"] if frame else "")
        return re.search(rf"sum (\d+) {total}\r?\n", "".join(seen))

    return wait.until(found, timeout=20, message=f"the answer {total} did not arrive").group(1)


@pytest.mark.parametrize("argv, first_line, next_line", PROGRAMS)
def test_process_on_a_real_holder_answers_new_input_after_a_server_restart(new_server, actor, flow, base_checkout,
                                                                          terminal, argv, first_line, next_line):
    before, after = new_server(argv), new_server(argv)
    created = before.create(actor, flow["group_id"], 80, 24)
    first = before.redeem(created["ticket"])
    assert before.connect(first)
    first.attachment.write(first_line)
    process = process_that_answers(first, 3)
    before.shutdown()

    again = after.create(actor, flow["group_id"], 80, 24, session_id=created["session_id"])
    second = after.redeem(again["ticket"])
    assert again["resumed"] and after.connect(second)

    kept = second.attachment.read(timeout=20)               # the output from before, not an answer
    assert kept["type"] == "replay" and f"sum {process} 3" in kept["data"]
    second.attachment.write(next_line)
    assert process_that_answers(second, 7) == process
    assert after.status(actor, flow["group_id"])["flow_session_id"] == created["session_id"]
    late = after.redeem(after.create(actor, flow["group_id"], 80, 24)["ticket"])
    after.close(actor, created["session_id"])
    with pytest.raises(ShellEnded) as ended:
        after.connect(late)
    assert ended.value.reason == "closed" and after.sessions(actor)["sessions"] == []
    assert stored(terminal, flow) == [(STARTED, None), (ENDED, "closed")]
