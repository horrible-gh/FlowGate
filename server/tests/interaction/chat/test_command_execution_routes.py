"""Chat command state transitions of a live run: approved -> running -> succeeded | failed | timed_out | cancelled."""
from testkit import wait


def ask(*args, program="python", **fields):
    return {"program": program, "args": list(args), "wait_seconds": 0, **fields}


def settle(commands_of, doc_id, request_id, status):
    """The command row once it has the status (the activity route is the user's view of it)."""
    def row():
        return next((r for r in commands_of(doc_id) if r["request_id"] == request_id and r["status"] == status), None)

    return wait.until(row, timeout=30, message=f"request never became {status}")


def test_approved_commands_succeed_or_fail_with_their_exit_status(client, worker_client, edit_run, script, commands_of):
    script("ok.py")
    script("fail.py")
    good = worker_client.post("/api/v1/chat-commands", json=ask("ok.py")).json()["request"]
    bad = worker_client.post("/api/v1/chat-commands", json=ask("fail.py")).json()["request"]
    assert good["status"] == bad["status"] == "pending_approval"

    approved = client.post(f"/api/v1/chat-commands/{good['request_id']}/decision", json={"decision": "approve"})
    client.post(f"/api/v1/chat-commands/{bad['request_id']}/decision", json={"decision": "approve"})

    assert approved.status_code == 200, approved.text
    assert approved.json()["request"]["status"] == "approved"
    done = settle(commands_of, edit_run.doc_id, good["request_id"], "succeeded")
    assert done["exit_code"] == 0 and "ok" in done["stdout_tail"] and done["error_code"] is None
    assert done["started_at"] and done["finished_at"] and done["timed_out"] is False
    failed = settle(commands_of, edit_run.doc_id, bad["request_id"], "failed")
    assert failed["exit_code"] == 3 and "bad" in failed["stdout_tail"] and failed["timed_out"] is False


def test_a_command_that_outlives_its_time_limit_is_killed_and_times_out(client, worker_client, worktree_flow, edit_run, script,
                                                                      release):
    script("hold.py")
    scope = {"project_id": worktree_flow["project_id"], "group_id": worktree_flow["group_id"]}
    saved = client.patch("/api/v1/me/chat-settings", params=scope, json={"command_policy": "always_approve"})
    assert saved.status_code == 200, saved.text

    slow = worker_client.post("/api/v1/chat-commands", json=ask("hold.py", timeout_seconds=1, wait_seconds=60))

    assert slow.status_code == 200, slow.text
    assert slow.json()["terminal"] is True and slow.json()["request"]["status"] == "timed_out"
    assert slow.json()["request"]["timed_out"] is True and slow.json()["result"] is not None
    release()


def test_user_cancel_stops_a_running_command_and_a_running_command_cannot_be_decided_again(client, worker_client, edit_run,
                                                                                         script, commands_of):
    script("hold.py")
    created = worker_client.post("/api/v1/chat-commands", json=ask("hold.py")).json()["request"]
    client.post(f"/api/v1/chat-commands/{created['request_id']}/decision", json={"decision": "approve"})
    settle(commands_of, edit_run.doc_id, created["request_id"], "running")

    approve = client.post(f"/api/v1/chat-commands/{created['request_id']}/decision", json={"decision": "approve"})
    reject = client.post(f"/api/v1/chat-commands/{created['request_id']}/decision", json={"decision": "reject"})
    cancelled = client.post(f"/api/v1/chat-commands/{created['request_id']}/decision", json={"decision": "cancel"})

    for refused in (approve, reject):
        assert refused.status_code == 409, refused.text
        assert refused.json()["error"]["code"] == "chat_command_already_decided"
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["request"]["status"] == "cancelled"
    assert cancelled.json()["request"]["error_code"] == "chat_command_cancelled_by_user"
    assert settle(commands_of, edit_run.doc_id, created["request_id"], "cancelled")["error_code"] == "chat_command_cancelled_by_user"


def test_cancelling_the_run_closes_its_pending_and_running_commands(client, worker_client, edit_run, script, commands_of):
    script("ok.py")
    script("hold.py")
    running = worker_client.post("/api/v1/chat-commands", json=ask("hold.py")).json()["request"]
    client.post(f"/api/v1/chat-commands/{running['request_id']}/decision", json={"decision": "approve"})
    settle(commands_of, edit_run.doc_id, running["request_id"], "running")
    pending = worker_client.post("/api/v1/chat-commands", json=ask("ok.py")).json()["request"]

    cancelled = edit_run.cancel()

    assert cancelled.status_code == 200, cancelled.text
    for request in (running, pending):
        closed = settle(commands_of, edit_run.doc_id, request["request_id"], "cancelled")
        assert closed["error_code"] == "chat_command_run_cancelled", request
    again = worker_client.post("/api/v1/chat-commands", json=ask("ok.py"))
    assert again.status_code != 200, again.text


def test_finishing_the_run_closes_its_pending_command(worker_client, edit_run, script, commands_of):
    script("ok.py")
    created = worker_client.post("/api/v1/chat-commands", json=ask("ok.py")).json()["request"]

    edit_run.finish()

    closed = settle(commands_of, edit_run.doc_id, created["request_id"], "cancelled")
    assert closed["error_code"] == "chat_command_run_finished"
