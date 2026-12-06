"""Chat command time limits and recovery: approval wait expiry, run budget exhaustion, abort and restart recovery.

Both limits end a command as ``cancelled`` with their own reason: ``chat_command_approval_wait_expired`` (nobody decided in
time) and ``chat_command_run_budget_exhausted`` (the run has no time left to wait or to run).
"""
from pathlib import Path

from flowgate.interaction.chat.session import commands
from testkit.seed import interaction_chat


def ask(*args, program="python", **fields):
    return {"program": program, "args": list(args), **fields}

def test_a_command_nobody_decides_in_time_is_withdrawn_as_expired(short_approval_wait, edit_run, script, commands_of):
    script("ok.py")

    status, result = commands.run_tool(edit_run.record, ask("ok.py"))

    assert status == 200, result
    assert result["status"] == "cancelled" and result["error_code"] == "chat_command_approval_wait_expired", result
    stored = commands_of(edit_run.doc_id)
    assert [(row["status"], row["error_code"]) for row in stored] == [("cancelled", "chat_command_approval_wait_expired")]


def test_a_command_still_waiting_when_the_run_has_no_time_left_is_withdrawn_as_budget_exhausted(edit_run, script, commands_of):
    script("ok.py")

    status, result = commands.run_tool(edit_run.with_budget(8), ask("ok.py"))

    assert status == 200, result
    assert result["status"] == "cancelled" and result["error_code"] == "chat_command_run_budget_exhausted", result
    stored = commands_of(edit_run.doc_id)
    assert [(row["status"], row["error_code"]) for row in stored] == [("cancelled", "chat_command_run_budget_exhausted")]
    assert stored[0]["started_at"] is None, "a command that waited for approval never ran"


def test_a_command_asked_of_a_run_without_budget_is_closed_at_once_and_never_pending(edit_run, script, commands_of):
    script("ok.py")

    status, result = commands.run_tool(edit_run.with_budget(5), ask("ok.py"))

    assert status == 200, result
    assert result["status"] == "cancelled" and result["error_code"] == "chat_command_run_budget_exhausted", result
    row = commands_of(edit_run.doc_id)[0]
    assert row["status"] == "cancelled" and row["decision_source"] is None and row["started_at"] is None


def test_a_running_command_is_cancelled_when_the_run_runs_out_of_budget(client, worktree_flow, edit_run, script,
                                                                      commands_of, release):
    script("hold.py")
    scope = {"project_id": worktree_flow["project_id"], "group_id": worktree_flow["group_id"]}
    saved = client.patch("/api/v1/me/chat-settings", params=scope, json={"command_policy": "always_approve"})
    assert saved.status_code == 200, saved.text

    status, result = commands.run_tool(edit_run.with_budget(9), ask("hold.py", timeout_seconds=60))

    assert status == 200, result
    assert result["status"] == "cancelled" and result["error_code"] == "chat_command_run_budget_exhausted", result
    row = commands_of(edit_run.doc_id)[0]
    assert row["status"] == "cancelled" and row["error_code"] == "chat_command_run_budget_exhausted"
    # it did run before the budget ran out: the script wrote its marker and the row has a start and an end
    assert (Path(worktree_flow["path"]) / interaction_chat.STARTED_FLAG).exists(), "the command never started"
    assert row["started_at"] and row["finished_at"], row
    release()


def test_open_requests_a_dead_server_left_behind_are_closed_at_start_up(chat, admin_user, commands_of):
    left = [interaction_chat.command_request(chat, admin_user, status=status)
            for status in ("pending_approval", "approved", "running")]
    done = interaction_chat.command_request(chat, admin_user, status="succeeded")

    closed = commands.recover()

    assert closed == 3
    rows = {row["request_id"]: row for row in commands_of(chat["doc_id"])}
    assert [(rows[r["request_id"]]["status"], rows[r["request_id"]]["error_code"]) for r in left] == \
        [("cancelled", "chat_command_server_restarted")] * 3
    assert rows[done["request_id"]]["status"] == "succeeded"
    assert commands.recover() == 0
