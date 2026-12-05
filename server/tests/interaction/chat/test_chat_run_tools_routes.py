"""What a chat run is credited with when its file tools, its commands and other writers share one worktree.

A file tool call made with the run's token (write, move, remove) and the commands the run executed are its changes;
what a person writes straight to the worktree meanwhile is not, even in a file the run changed too.
"""
from pathlib import Path


def test_file_tool_calls_with_the_runs_token_are_recorded_as_its_changes(live_chat, worktree_flow, worktree_chat,
                                                                          api_client, change_of):
    run = live_chat(worktree_flow, worktree_chat, mode="edit", policy="always_approve")
    worker = api_client(token=run.token)

    written = worker.post("/api/v1/remote/write", json={"path": "tool_written.txt", "content": "by the tool\n"})
    moved = worker.post("/api/v1/remote/move", json={"source_path": "shared.txt", "target_path": "moved.txt"})
    removed = worker.post("/api/v1/remote/remove", json={"path": "README.md"})

    assert [call.status_code for call in (written, moved, removed)] == [200, 200, 200], (written.text, moved.text, removed.text)
    run.finish()
    statuses = {f["path"]: f["status"] for f in change_of(worktree_chat, run)["files"]}
    assert statuses == {"tool_written.txt": "A", "shared.txt": "D", "moved.txt": "A", "README.md": "D"}, statuses


def test_a_file_a_person_and_the_chat_both_edit_counts_only_the_chats_lines(live_chat, worktree_flow, worktree_chat, api_client,
                                                                           change_of):
    run = live_chat(worktree_flow, worktree_chat, mode="edit", policy="always_approve")
    worker = api_client(token=run.token)
    readme = Path(worktree_flow["path"]) / "README.md"  # "hello" in the repository

    with readme.open("a", encoding="utf-8") as stream:
        stream.write("a person's line before\n")
    first = worker.post("/api/v1/remote/patch", json={"path": "README.md", "old_string": "hello\n",
                                                       "new_string": "hello\nthe chat's first line\n"})
    with readme.open("a", encoding="utf-8") as stream:
        stream.write("a person's line between\n")
    second = worker.post("/api/v1/remote/patch", json={"path": "README.md", "old_string": "the chat's first line\n",
                                                        "new_string": "the chat's first line\nthe chat's second line\n"})
    run.finish()

    assert first.status_code == 200 and second.status_code == 200, (first.text, second.text)
    files = {f["path"]: f for f in change_of(worktree_chat, run)["files"]}
    assert (files["README.md"]["status"], files["README.md"]["insertions"], files["README.md"]["deletions"]) == ("M", 2, 0), files
