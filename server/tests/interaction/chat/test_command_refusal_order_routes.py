"""Which refusal of a chat command is told first: the reading mode's (403) before the command's own (422), and that one
before the execute-mode rules. Edit mode keeps its fixed list whatever the System screen unblocks."""
import os

import pytest

from testkit.seed import interaction_chat

CAPABILITY = (403, "chat_command_capability_required")
SHELL_AND_CODE = (("bash", ["-c", "true"]), ("php", ["-r", "1;"]))
OWN_CODES = [(422, "chat_command_program_denied"), (422, "chat_command_inline_execution")]


@pytest.fixture
def ask_as(api_client):
    """``ask_as(run, program, args)`` -> ``(status, code)`` of a refused request of that run's AI worker."""
    def go(run, program: str, args: list[str]) -> tuple:
        response = api_client(token=run.token).post(
            "/api/v1/chat-commands", json={"program": program, "args": args, "wait_seconds": 0})
        return response.status_code, response.json()["error"]["code"]

    return go


def test_a_reading_mode_call_is_told_so_before_its_command_is_judged(ask_as, read_run, commands_of):
    assert [ask_as(read_run, *command) for command in SHELL_AND_CODE] == [CAPABILITY, CAPABILITY]
    assert commands_of(read_run.doc_id) == []


@pytest.mark.parametrize("mode", ["execute", "edit"])
def test_a_shell_and_inline_code_keep_their_codes_until_the_run_is_narrowed_to_reading(
        client, ask_as, live_chat, worktree_flow, worktree_chat, commands_of, mode):
    run = live_chat(worktree_flow, worktree_chat, mode=mode)

    before = [ask_as(run, *command) for command in SHELL_AND_CODE]
    scope = {"project_id": worktree_flow["project_id"], "group_id": worktree_flow["group_id"]}
    narrowed = client.patch("/api/v1/me/chat-settings", params=scope, json={"source_access_mode": "read_only"})
    after = [ask_as(run, *command) for command in SHELL_AND_CODE]

    assert narrowed.status_code == 200, narrowed.text
    assert before == OWN_CODES and after == [CAPABILITY, CAPABILITY]
    assert commands_of(run.doc_id) == []


@pytest.mark.skipif(os.name == "nt", reason="the fake programs are POSIX scripts")
def test_edit_mode_ignores_what_the_screen_unblocks_and_the_execute_mode_rules(
        api_client, ask_as, unblock, edit_run, worktree_flow):
    unblock("curl")
    for name in ("curl", "timeout", "sed"):
        interaction_chat.fake_program(worktree_flow["path"], name)
    worker_client = api_client(token=edit_run.token)

    assert ask_as(edit_run, "curl", ["x"]) == (422, "chat_command_program_denied")
    for program, args in (("timeout", ["5", "rm", "x"]), ("sed", ["-i", "s/a/b/", "x"])):
        response = worker_client.post("/api/v1/chat-commands", json={"program": program, "args": args, "wait_seconds": 0})
        assert response.status_code == 200, response.text
        assert response.json()["request"]["status"] == "pending_approval", program
