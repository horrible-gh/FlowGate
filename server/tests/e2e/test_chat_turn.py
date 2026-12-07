"""Scenario: a user's chat turn is answered by a provider CLI that the real server process spawned."""
from testkit import wait

QUESTION = "Please look at the repository."
ANSWER = "The repository has one README."


def _start_chat_run(client, world) -> dict:
    flow, chat, provider = world["flow"], world["chat"], world["provider"]
    scope = {"project_id": flow["project_id"], "group_id": flow["group_id"]}
    saved = client.patch("/api/v1/me/chat-settings", params=scope,
                         json_body={"source_access_mode": "read_only", "command_policy": "user_approval"})
    assert saved.status_code == 200, saved.text
    turn = client.post(f"/api/v1/documents/{chat['doc_id']}/conversation/turn",
                       json_body={"body": QUESTION, "idempotency_key": "e2e-user-turn-000001"})
    assert turn.status_code == 201, turn.text
    _, module, number = flow["group_id"].split(".")
    started = client.post("/api/v1/ai-invoke/start", json_body={
        "project": flow["project_id"], "module": module, "group": number, "doc_ref": chat["doc_id"],
        "action_scope": "chat", "mode": "single", "provider_id": provider["id"]})
    assert started.status_code == 200, started.text
    body = started.json()
    return (body.get("run") or body)


def test_chat_turn_cli_reply_is_stored_and_run_finishes(chat_session, fake_cli, e2e_server):
    client, world = chat_session
    fake_cli.steps([{"kind": "chat_reply", "text": ANSWER}])

    run = _start_chat_run(client, world)
    run_id = run["run_id"]

    def finished():
        detail = client.get(f"/api/v1/ai-invoke/{run_id}")
        assert detail.status_code == 200, detail.text
        return detail.json() if detail.json().get("status") == "finished" else None

    try:
        ended = wait.until(finished, timeout=60, message=f"run {run_id} did not finish")
    except AssertionError as error:
        raise AssertionError(f"{error}\ninvocations={fake_cli.invocations()}\n{e2e_server.log_tail()}") from None

    calls = fake_cli.invocations()
    assert len(calls) == 1, calls
    assert calls[0]["status"] == 201, calls[0].get("response")
    assert calls[0]["exit_code"] == 0
    assert ended["end_reason"] == "exited", ended
    turns = client.get(f"/api/v1/documents/{world['chat']['doc_id']}/conversation/turns", params={"include_head": 1})
    assert turns.status_code == 200, turns.text
    assert ANSWER in turns.text
    assert QUESTION in turns.text
