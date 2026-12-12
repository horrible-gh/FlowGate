"""Scenario: a chat AI asks to run a command, the person approves it and the AI gets the result back."""
import json

from testkit import wait

QUESTION = "Which git version is installed?"
ANSWER = "I ran git version."


def test_approved_chat_command_runs_and_its_result_reaches_the_cli(git_chat_session, fake_cli, e2e_server):
    client, world = git_chat_session
    flow, chat, doc_id = world["flow"], world["chat"], world["chat"]["doc_id"]
    fake_cli.steps([{"kind": "chat_reply", "text": ANSWER, "command": {"program": "git", "args": ["version"]}}])
    saved = client.patch("/api/v1/me/chat-settings", params={"project_id": flow["project_id"], "group_id": flow["group_id"]},
                         json_body={"source_access_mode": "execute", "command_policy": "user_approval"})
    assert saved.status_code == 200, saved.text
    turn = client.post(f"/api/v1/documents/{doc_id}/conversation/turn",
                       json_body={"body": QUESTION, "idempotency_key": "e2e-user-turn-000001"})
    assert turn.status_code == 201, turn.text
    _, module, number = flow["group_id"].split(".")
    started = client.post("/api/v1/ai-invoke/start", json_body={
        "project": flow["project_id"], "module": module, "group": number, "doc_ref": doc_id,
        "action_scope": "chat", "mode": "single", "provider_id": world["provider"]["id"]})
    assert started.status_code == 200, started.text
    run_id = (started.json().get("run") or started.json())["run_id"]

    def pending_command():
        activity = client.get(f"/api/v1/chat-activity/{doc_id}")
        assert activity.status_code == 200, activity.text
        return next((c for c in activity.json()["commands"] if c["status"] == "pending_approval"), None)

    def finished():
        detail = client.get(f"/api/v1/ai-invoke/{run_id}")
        assert detail.status_code == 200, detail.text
        body = detail.json()
        return body if body.get("status") == "finished" else None

    try:
        asked = wait.until(pending_command, timeout=40, message="the command did not wait for approval")
        assert (asked["program"], asked["args"]) == ("git", ["version"]), asked
        decided = client.post(f"/api/v1/chat-commands/{asked['request_id']}/decision", json_body={"decision": "approve"})
        assert decided.status_code == 200, decided.text
        ended = wait.until(finished, timeout=60, message=f"run {run_id} did not finish")
    except AssertionError as error:
        raise AssertionError(f"{error}\ninvocations={fake_cli.invocations()}\n{e2e_server.log_tail()[-2500:]}") from None

    calls = fake_cli.invocations()
    assert len(calls) == 1 and calls[0]["status"] == 201, (calls, ended, e2e_server.log_tail())
    command_status, command_reply = calls[0]["command"]
    assert command_status == 200, command_reply
    result = json.loads(command_reply)["result"]
    assert (result["status"], result["exit_code"]) == ("succeeded", 0), result
    assert result["stdout"].startswith("git version"), result
    assert ANSWER in client.get(f"/api/v1/documents/{doc_id}/conversation/turns", params={"include_head": 1}).text
