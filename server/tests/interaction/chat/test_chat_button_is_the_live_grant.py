"""The mode the chat buttons show is what the answering AI can do: an edit-once shows as edit-once until its answer is
in, and whenever the button shows read -- pressed, cancelled or ended -- the server refuses every source change of the
chat's AI, the one still running included."""
from pathlib import Path

import pytest

from testkit import wait
from testkit.seed.interaction_chat import STARTED_FLAG

EVENT = "chat_source_mode_changed"


@pytest.fixture
def answer(client, worktree_flow, worktree_chat):
    """The settings answer the mode buttons of the open chat are drawn from; ``answer(mode)`` presses one of them."""
    scope = {"project_id": worktree_flow["project_id"], "group_id": worktree_flow["group_id"],
             "chat_doc_id": worktree_chat["doc_id"]}

    def use(press=None):
        path = "/api/v1/me/chat-settings"
        answer = (client.get(path, params=scope) if press is None
                  else client.patch(path, params=scope, json={"source_access_mode": press}))
        assert answer.status_code == 200, answer.text
        return answer.json()

    return use


@pytest.fixture
def screen(answer):
    """``screen()`` reads the mode shown, ``screen(mode)`` presses one of the buttons."""
    return lambda press=None: answer(press)["settings"]["source_access_mode"]


@pytest.fixture
def write(api_client):
    """``write(run, name)``: the run's AI writes a source file; the status the server answers."""
    def go(run, name):
        return api_client(token=run.token).post("/api/v1/remote/write",
                                                json={"path": name, "content": "by the AI\n"}).status_code

    return go


@pytest.fixture
def next_run_only_reads(live_chat, worktree_flow, worktree_chat, screen, write):
    """The user's next message, sent without touching the buttons: read is shown and the source stays as it is."""
    def check():
        assert screen() == "read_only"
        following = live_chat(worktree_flow, worktree_chat, keep_settings=True)
        assert write(following, "next.txt") == 403
        assert not (Path(worktree_flow["path"]) / "next.txt").exists()

    return check


def test_an_edit_once_is_shown_until_its_answer_is_in(
        live_chat, api_client, worktree_flow, worktree_chat, screen, write, next_run_only_reads):
    run = live_chat(worktree_flow, worktree_chat, mode="edit_once")
    assert screen() == "edit_once" and run.detail()["source_access"] == "read_write"
    assert write(run, "once.txt") == 200

    answered = api_client(token=run.token).post(
        f"/api/v1/conversation/{worktree_chat['doc_id']}/turn",
        json={"body": "Done.", "idempotency_key": run.record["token_id"], "commit_message": "feat(chat): add once.txt"})

    assert answered.status_code == 201, answered.text
    assert screen() == "read_only"
    run.finish()
    next_run_only_reads()


def test_an_edit_once_that_ends_without_an_answer_ends_too(
        live_chat, worktree_flow, worktree_chat, screen, write, next_run_only_reads):
    run = live_chat(worktree_flow, worktree_chat, mode="edit_once")
    assert screen() == "edit_once"

    run.finish("failed")

    assert screen() == "read_only" and write(run, "late.txt") in (401, 403)
    next_run_only_reads()


def test_a_cancelled_edit_once_is_over(live_chat, worktree_flow, worktree_chat, screen, write, next_run_only_reads):
    run = live_chat(worktree_flow, worktree_chat, mode="edit_once")

    assert run.cancel().status_code == 200

    assert screen() == "read_only" and write(run, "late.txt") in (401, 403)
    run.finish()
    next_run_only_reads()


def test_an_edit_once_stopped_before_its_ai_started_is_over_too(client, worktree_flow, worktree_chat, screen):
    screen("edit_once")
    _, module, number = worktree_flow["group_id"].split(".")
    press = {"doc_ref": worktree_chat["doc_id"], "client_request_id": "press-stopped-early"}
    assert client.post("/api/v1/ai-invoke/start/cancel", json=press).status_code == 200

    start = client.post("/api/v1/ai-invoke/start", json={
        **press, "project": worktree_flow["project_id"], "module": module, "group": number, "action_scope": "chat",
        "mode": "single", "client_source_access_mode": "edit_once"})

    assert start.status_code == 409 and start.json()["code"] == "start_cancelled"
    assert screen() == "read_only"


@pytest.mark.parametrize("mode", ["edit", "edit_once"])
def test_read_pressed_while_the_ai_edits_stops_its_edits_and_keeps_what_it_changed(
        live_chat, api_client, worktree_flow, worktree_chat, screen, write, change_of, next_run_only_reads, mode):
    run = live_chat(worktree_flow, worktree_chat, mode=mode, policy="always_approve")
    assert write(run, "before.txt") == 200

    assert screen("read_only") == "read_only"

    assert write(run, "after.txt") == 403 and run.detail()["source_access"] == "read"
    command = api_client(token=run.token).post("/api/v1/chat-commands", json={"program": "python", "args": ["ok.py"]})
    assert command.status_code in (403, 409), command.text
    run.finish()
    assert [file["path"] for file in change_of(worktree_chat, run)["files"]] == ["before.txt"]
    next_run_only_reads()


def test_execute_pressed_while_the_ai_edits_leaves_it_its_commands_only(
        live_chat, worktree_flow, worktree_chat, screen, write):
    run = live_chat(worktree_flow, worktree_chat, mode="edit")

    assert screen("execute") == "execute"

    detail = run.detail()
    assert write(run, "after.txt") == 403
    assert (detail["source_access"], detail["command_access"]) == ("read", "execute")


def test_a_wider_mode_pressed_during_an_answer_is_for_the_next_message(
        live_chat, worktree_flow, worktree_chat, answer, screen, write):
    run = live_chat(worktree_flow, worktree_chat, mode="edit_once")
    assert screen("read_only") == "read_only" and answer()["source_access_next_mode"] is None

    pressed = answer("edit_once")

    # The answering AI still only reads: read stays shown, and the button pressed waits for the answer to end.
    assert (pressed["settings"]["source_access_mode"], pressed["source_access_next_mode"]) == ("read_only", "edit_once")
    assert write(run, "after.txt") == 403
    run.finish()
    assert screen() == "edit_once" and answer()["source_access_next_mode"] is None


def test_read_pressed_stops_the_command_the_ai_is_running(
        live_chat, api_client, worktree_flow, worktree_chat, screen, script, commands_of):
    run = live_chat(worktree_flow, worktree_chat, mode="edit", policy="always_approve")
    script("hold.py")
    asked = api_client(token=run.token).post("/api/v1/chat-commands",
                                             json={"program": "python", "args": ["hold.py"], "wait_seconds": 0})
    assert asked.status_code == 200, asked.text
    wait.until(lambda: (Path(worktree_flow["path"]) / STARTED_FLAG).exists(), timeout=30, message="hold.py never started")

    screen("read_only")

    wait.until(lambda: [row["status"] for row in commands_of(run.doc_id)] == ["cancelled"], timeout=30,
               message="the command went on after read was pressed")


def test_the_screens_hear_when_an_edit_once_ends(
        live_chat, worktree_flow, worktree_chat, admin_user, event_sink, screen):
    run = live_chat(worktree_flow, worktree_chat, mode="edit_once")
    event_sink.subscribe(admin_user["user_id"])

    run.cancel()

    wait.until(lambda: any(event.event_type == EVENT for event in event_sink.drain()), timeout=30,
               message="no screen was told that the edit-once is over")
    assert screen() == "read_only"
