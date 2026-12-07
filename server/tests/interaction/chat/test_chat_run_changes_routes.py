"""What a chat run changed (GET /api/v1/chat-activity/{doc_id}, .../runs/{run_id}/diff): own writes and the stored diff.

A run's change lists only what the run wrote itself, through the commands it executed, never what other runs or people
changed in the shared worktree meanwhile. It is read back from the trees stored at the run's start and end.
"""
from pathlib import Path

import pytest

from testkit import seed, wait
from testkit.seed import interaction_chat


def run_script(worker, name):
    """The worker asks for ``python <name>`` (an always-approve run) and gets the finished result."""
    response = worker.post("/api/v1/chat-commands", json={"program": "python", "args": [name], "wait_seconds": 60})
    assert response.status_code == 200, response.text
    assert response.json()["request"]["status"] == "succeeded", response.text


def recorded(client, doc_id, run_id):
    def find():
        response = client.get(f"/api/v1/chat-activity/{doc_id}")
        assert response.status_code == 200, response.text
        return next((row for row in response.json()["changes"] if row["run_id"] == run_id), None)

    return wait.until(find, timeout=30, message=f"no change record of {run_id}")


def test_finished_run_records_each_file_it_changed_and_the_diff_reads_the_stored_trees(client, live_chat, worktree_flow,
                                                                                    worktree_chat, api_client, script):
    run = live_chat(worktree_flow, worktree_chat, mode="edit", policy="always_approve")
    worker = api_client(token=run.token)
    for name in ("write.py", "edit.py", "remove.py"):
        script(name)  # written after the start: the start prepares the worktree
        run_script(worker, name)

    run.finish()

    change = recorded(client, worktree_chat["doc_id"], run.run_id)
    statuses = {f["path"]: f["status"] for f in change["files"] if f["path"] in ("written.txt", "README.md", "shared.txt")}
    assert statuses == {"written.txt": "A", "README.md": "M", "shared.txt": "D"}, change["files"]
    assert change["files_changed"] == 3 and all(f["path"] not in ("write.py", "edit.py", "remove.py") for f in change["files"])
    added = client.get(f"/api/v1/chat-activity/{worktree_chat['doc_id']}/runs/{run.run_id}/diff", params={"path": "written.txt"})
    edited = client.get(f"/api/v1/chat-activity/{worktree_chat['doc_id']}/runs/{run.run_id}/diff", params={"path": "README.md"})
    removed = client.get(f"/api/v1/chat-activity/{worktree_chat['doc_id']}/runs/{run.run_id}/diff", params={"path": "shared.txt"})
    assert added.status_code == edited.status_code == removed.status_code == 200, (added.text, edited.text, removed.text)
    assert added.json()["data"]["path"] == "written.txt" and added.json()["data"]["run_id"] == run.run_id
    assert "hello" in str(added.json()["data"]["new"])
    assert "one more line" in str(edited.json()["data"]["new"]) and "one more line" not in str(edited.json()["data"]["old"])
    assert removed.json()["data"]["old"]["content"] == "base\n" and removed.json()["data"]["new"]["exists"] is False
    # the diff reads the stored trees: a later edit of the worktree changes nothing of it
    (Path(worktree_flow["path"]) / "written.txt").write_text("changed later\n", encoding="utf-8")
    later = client.get(f"/api/v1/chat-activity/{worktree_chat['doc_id']}/runs/{run.run_id}/diff", params={"path": "written.txt"})
    assert "hello" in str(later.json()["data"]["new"]) and "changed later" not in str(later.json()["data"]["new"])


def test_changes_of_one_run_are_not_reported_as_another_runs(client, live_chat, worktree_flow, worktree_chat, api_client, script):
    first = live_chat(worktree_flow, worktree_chat, mode="edit", policy="always_approve")
    script("write.py")
    run_script(api_client(token=first.token), "write.py")
    first.finish()
    recorded(client, worktree_chat["doc_id"], first.run_id)

    second = live_chat(worktree_flow, worktree_chat, mode="edit", policy="always_approve")
    script("write_b.py")
    run_script(api_client(token=second.token), "write_b.py")
    second.finish()

    paths = [f["path"] for f in recorded(client, worktree_chat["doc_id"], second.run_id)["files"]]
    assert "other.txt" in paths and "written.txt" not in paths


def test_a_run_that_changed_nothing_or_put_everything_back_stores_no_change(client, live_chat, worktree_flow, worktree_chat,
                                                                          api_client, script):
    run = live_chat(worktree_flow, worktree_chat, mode="edit", policy="always_approve")
    worker = api_client(token=run.token)
    for name in ("ok.py", "revert.py"):
        script(name)
        run_script(worker, name)

    run.finish()

    response = client.get(f"/api/v1/chat-activity/{worktree_chat['doc_id']}")
    assert response.status_code == 200 and response.json()["changes"] == [], response.text


@pytest.mark.parametrize("what, status, code", [
    ("unknown_run", 404, "chat_run_change_not_found"),
    ("other_chat", 404, "chat_run_change_not_found"),
    ("unlisted_path", 404, "chat_run_change_path_not_found"),
    ("no_worktree", 409, "chat_command_worktree_unavailable"),
])
def test_diff_that_cannot_be_served_is_refused_with_its_own_code(client, flow, chat, admin_user, what, status, code):
    change = interaction_chat.run_change(chat)
    foreign = interaction_chat.run_change(seed.conversations.create_conversation(flow, admin_user))
    run_id = {"unknown_run": "aiv2_unknown_000001", "other_chat": foreign["run_id"]}.get(what, change["run_id"])
    path = "other.txt" if what == "unlisted_path" else "a.txt"

    response = client.get(f"/api/v1/chat-activity/{chat['doc_id']}/runs/{run_id}/diff", params={"path": path})

    assert (response.status_code, response.json()["error"]["code"]) == (status, code), response.text


def test_diff_of_a_path_outside_the_worktree_or_without_a_path_is_refused(client, chat):
    change = interaction_chat.run_change(chat)

    outside = client.get(f"/api/v1/chat-activity/{chat['doc_id']}/runs/{change['run_id']}/diff", params={"path": "../secret.txt"})
    missing = client.get(f"/api/v1/chat-activity/{chat['doc_id']}/runs/{change['run_id']}/diff")

    assert 400 <= outside.status_code < 500 and outside.json()["ok"] is False, outside.text
    assert missing.status_code == 422, missing.text


@pytest.mark.parametrize("who, status", [("anonymous_client", 401), ("outsider_client", 403)])
def test_diff_for_a_caller_without_the_right_is_refused(request, chat, who, status):
    change = interaction_chat.run_change(chat)
    caller = request.getfixturevalue(who)

    response = caller.get(f"/api/v1/chat-activity/{chat['doc_id']}/runs/{change['run_id']}/diff", params={"path": "a.txt"})

    assert response.status_code == status, response.text
