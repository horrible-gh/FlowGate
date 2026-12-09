"""POST /api/v1/chat-commands and GET /api/v1/chat-commands/{request_id}: the AI worker's side of a chat command.

A live run costs seconds to prepare, so the cases of one run share one test and name the failing case in the message.
"""
import pytest

from testkit.seed import interaction_chat

REFUSED_BODIES = [
    pytest.param({"program": "bash", "args": ["-c", "true"]}, "chat_command_program_denied", id="program-denied"),
    pytest.param({"program": "python", "args": ["ok.py"], "timeout_seconds": 100000}, "chat_command_invalid_timeout",
                 id="timeout-huge"),
]


def ask(program="python", args=("ok.py",), **fields):
    return {"program": program, "args": list(args), "wait_seconds": 0, **fields}


def test_request_waits_for_approval_and_the_worker_reads_its_result(client, worker_client, edit_run, script, worktree_chat):
    script("ok.py")

    created = worker_client.post("/api/v1/chat-commands", json=ask())
    request = created.json()["request"]
    waiting = worker_client.get(f"/api/v1/chat-commands/{request['request_id']}", params={"wait": 0})
    approved = client.post(f"/api/v1/chat-commands/{request['request_id']}/decision", json={"decision": "approve"})
    done = worker_client.get(f"/api/v1/chat-commands/{request['request_id']}", params={"wait": 30})

    assert created.status_code == 200, created.text
    assert created.json()["ok"] is True and created.json()["terminal"] is False and created.json()["result"] is None
    assert request["status"] == "pending_approval" and request["policy"] == "user_approval"
    assert request["ai_run_id"] == edit_run.run_id and request["doc_id"] == worktree_chat["doc_id"]
    assert request["command"] == "python ok.py" and request["cwd"] == "." and request["category"] == "test_build"
    assert waiting.status_code == 200 and waiting.json()["terminal"] is False
    assert approved.status_code == 200, approved.text
    assert done.status_code == 200 and done.json()["terminal"] is True, done.text
    assert done.json()["request"]["status"] == "succeeded" and done.json()["result"] is not None


@pytest.mark.parametrize("cache_enabled", ["0", "1"])
def test_policy_of_the_user_decides_at_once(client, worker_client, worktree_flow, edit_run, script, monkeypatch, cache_enabled):
    monkeypatch.setenv("FLOWGATE_REQUEST_CACHE", cache_enabled)
    script("ok.py")
    scope = {"project_id": worktree_flow["project_id"], "group_id": worktree_flow["group_id"]}
    always = client.patch("/api/v1/me/chat-settings", params=scope, json={"command_policy": "always_approve"})
    ran = worker_client.post("/api/v1/chat-commands", json=ask(wait_seconds=30))
    never = client.patch("/api/v1/me/chat-settings", params=scope, json={"command_policy": "reject"})
    rejected = worker_client.post("/api/v1/chat-commands", json=ask())

    assert always.status_code == never.status_code == 200
    assert ran.status_code == 200, ran.text
    assert ran.json()["terminal"] is True and ran.json()["request"]["status"] == "succeeded"
    assert ran.json()["request"]["exit_code"] == 0 and "ok" in ran.json()["request"]["stdout_tail"]
    assert ran.json()["request"]["decision_source"] == "policy" and ran.json()["result"] is not None
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["terminal"] is True and rejected.json()["request"]["status"] == "rejected"
    assert rejected.json()["request"]["decision_source"] == "policy"


@pytest.mark.parametrize("payload, code", REFUSED_BODIES)
def test_request_the_policy_of_the_server_refuses_is_a_422_with_its_own_code(worker_client, edit_run, script, commands_of,
                                                                           payload, code):
    script("ok.py")

    response = worker_client.post("/api/v1/chat-commands", json={**payload, "wait_seconds": 0})

    assert response.status_code == 422, response.text
    assert response.json()["error"]["code"] == code
    assert commands_of(edit_run.doc_id) == []


def test_request_without_a_program_is_a_422(worker_client, edit_run):
    response = worker_client.post("/api/v1/chat-commands", json={"args": ["ok.py"], "wait_seconds": 0})

    assert response.status_code == 422, response.text


def test_request_of_a_reading_mode_run_is_forbidden(api_client, read_run):
    reader_client = api_client(token=read_run.token)

    response = reader_client.post("/api/v1/chat-commands", json=ask())

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "chat_command_capability_required"


def test_request_of_an_execute_mode_run_that_would_change_files_is_forbidden(api_client, live_chat, worktree_flow, worktree_chat):
    run = live_chat(worktree_flow, worktree_chat, mode="execute")
    executor_client = api_client(token=run.token)

    refused = executor_client.post("/api/v1/chat-commands", json=ask("mkdir", ("newdir",)))

    assert refused.status_code == 403, refused.text
    assert refused.json()["error"]["code"] == "chat_command_execute_mode_denied"


def test_callers_without_the_run_token_and_requests_of_other_runs_are_refused(api_client, client, worker_client, edit_run, script,
                                                                           worktree_chat, admin_user):
    script("ok.py")
    created = worker_client.post("/api/v1/chat-commands", json=ask()).json()["request"]
    other = interaction_chat.command_request(worktree_chat, admin_user, ai_run_id="aiv2_other_run_000009")

    anonymous_post = api_client().post("/api/v1/chat-commands", json=ask())
    anonymous_get = api_client().get(f"/api/v1/chat-commands/{created['request_id']}", params={"wait": 0})
    user_post = client.post("/api/v1/chat-commands", json=ask())
    foreign = worker_client.get(f"/api/v1/chat-commands/{other['request_id']}", params={"wait": 0})
    unknown = worker_client.get("/api/v1/chat-commands/ccr_nosuchrequest", params={"wait": 0})

    assert anonymous_post.status_code == 401 and anonymous_get.status_code == 401
    assert user_post.status_code == 403, user_post.text
    assert foreign.status_code == 404 and unknown.status_code == 404, (foreign.text, unknown.text)


def test_a_worker_whose_run_finished_may_not_ask(worker_client, edit_run, script):
    script("ok.py")
    edit_run.finish()

    response = worker_client.post("/api/v1/chat-commands", json=ask())

    assert response.status_code in (401, 403, 409), response.text
