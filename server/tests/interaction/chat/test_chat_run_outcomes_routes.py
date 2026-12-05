"""Run changes of runs that ended unhappily or overlapped: failed, cancelled and timed-out runs keep what they changed."""
from pathlib import Path

import pytest

from testkit import seed, wait


def run_script(worker, name):
    response = worker.post("/api/v1/chat-commands", json={"program": "python", "args": [name], "wait_seconds": 60})
    assert response.status_code == 200, response.text
    assert response.json()["request"]["status"] == "succeeded", response.text


def recorded(client, doc_id, run_id):
    def find():
        response = client.get(f"/api/v1/chat-activity/{doc_id}")
        assert response.status_code == 200, response.text
        return next((row for row in response.json()["changes"] if row["run_id"] == run_id), None)

    return wait.until(find, timeout=30, message=f"no change record of {run_id}")


# how the public run read (GET /api/v1/ai-invoke/{run_id}) tells each way a run can end
END_REASONS = {"failed": "all_providers_failed", "cancelled": "cancelled", "timed_out": "timeout"}


@pytest.mark.parametrize("outcome", ["failed", "cancelled", "timed_out"])
def test_a_run_that_did_not_finish_well_still_records_the_files_it_wrote(client, live_chat, worktree_flow, worktree_chat,
                                                                       api_client, script, outcome):
    run = live_chat(worktree_flow, worktree_chat, mode="edit", policy="always_approve")
    script("write.py")  # written after the start: the start prepares the worktree
    run_script(api_client(token=run.token), "write.py")

    if outcome == "cancelled":
        assert run.cancel().status_code == 200
        run.finish()  # the held provider execution returns; the run then ends cancelled and records its changes
    else:
        run.finish(outcome)

    ended = run.ended()
    assert ended["end_reason"] == END_REASONS[outcome] and ended["succeeded"] is False, ended
    change = recorded(client, worktree_chat["doc_id"], run.run_id)
    assert [(f["path"], f["status"]) for f in change["files"] if f["path"] == "written.txt"] == [("written.txt", "A")]



def test_a_second_chat_cannot_run_while_one_is_live_and_a_foreign_write_is_not_the_runs_change(
        client, live_chat, worktree_flow, worktree_chat, admin_user, api_client, script):
    other_chat = seed.conversations.create_conversation(worktree_flow, admin_user)
    first = live_chat(worktree_flow, worktree_chat, mode="edit", policy="always_approve")
    script("write.py")
    worker = api_client(token=first.token)
    run_script(worker, "write.py")
    (Path(worktree_flow["path"]) / "by_a_person.txt").write_text("written straight to the worktree\n", encoding="utf-8")
    turn = client.post(f"/api/v1/documents/{other_chat['doc_id']}/conversation/turn",
                       json={"body": "And me, too.", "idempotency_key": "second-chat-turn-0001"})
    assert turn.status_code == 201, turn.text
    _, module, number = worktree_flow["group_id"].split(".")

    refused = client.post("/api/v1/ai-invoke/start", json={
        "project": worktree_flow["project_id"], "module": module, "group": number, "doc_ref": other_chat["doc_id"],
        "action_scope": "chat", "mode": "single", "provider_id": seed.providers.register_provider()["id"]})

    assert refused.status_code >= 400, refused.text
    assert refused.json()["code"] == "run_in_progress" and refused.json()["run_id"] == first.run_id, refused.text
    first.finish()
    assert first.ended()["end_reason"] == "exited"
    change = recorded(client, worktree_chat["doc_id"], first.run_id)
    assert [f["path"] for f in change["files"] if f["path"] in ("written.txt", "by_a_person.txt")] == ["written.txt"]
    quiet = client.get(f"/api/v1/chat-activity/{other_chat['doc_id']}")
    assert quiet.status_code == 200 and quiet.json()["changes"] == [], quiet.text
