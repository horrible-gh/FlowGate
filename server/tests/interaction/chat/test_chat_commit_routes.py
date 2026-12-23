"""The commit a chat leaves when its run ends: an edit-mode chat commits the worktree, a reading chat commits nothing."""
import re

from testkit import git, wait
from testkit.seed import delivery_gate


def head(worktree_flow) -> str:
    return git.run(["rev-parse", "HEAD"], worktree_flow["path"])


def write_and_end(live_chat, worktree_flow, worktree_chat, run_command, script):
    """An edit-mode chat writes a file through a command and ends; returns the commit the worktree had before."""
    before = head(worktree_flow)
    run = live_chat(worktree_flow, worktree_chat, mode="edit", policy="always_approve")
    script("write.py")
    run_command(run, "write.py")
    run.finish()
    wait.until(lambda: head(worktree_flow) != before, timeout=30, message="the ended chat left no commit")
    return before


def test_an_edit_chat_that_changed_files_leaves_a_commit_of_the_worktree(live_chat, worktree_flow, worktree_chat,
                                                                        run_command, script):
    before = write_and_end(live_chat, worktree_flow, worktree_chat, run_command, script)

    subject = git.run(["log", "-1", "--format=%s"], worktree_flow["path"])
    files = git.run(["show", "--name-only", "--format=", "HEAD"], worktree_flow["path"]).split()
    assert re.fullmatch(r"\w+\(chat\): update \d+ files?", subject), subject
    assert "written.txt" in files and git.run(["rev-parse", "HEAD~1"], worktree_flow["path"]) == before
    assert git.run(["status", "--porcelain"], worktree_flow["path"]) == ""


def test_a_reading_chat_that_ends_commits_nothing(live_chat, worktree_flow, worktree_chat):
    before = head(worktree_flow)
    run = live_chat(worktree_flow, worktree_chat, mode="read_only")

    run.finish()

    wait.never(lambda: head(worktree_flow) != before, duration=1.0, message="a reading chat left a commit")


def test_an_edit_chat_that_resolved_a_card_merge_ends_its_conflict(live_chat, worktree_flow, worktree_chat):
    run = live_chat(worktree_flow, worktree_chat, mode="edit")      # a Flow's first run resets its new worktree
    conflicted = delivery_gate.card_merge_conflict(worktree_flow)
    (worktree_flow["path"] / conflicted["name"]).write_text("card and flow\n", encoding="utf-8")

    run.finish()

    wait.until(lambda: delivery_gate.merge_session_status(conflicted["merge_id"]) == "done", timeout=30,
               message="the chat's commit left the card merge in conflict")
    assert git.run(["rev-parse", "HEAD^2"], worktree_flow["path"]) == conflicted["result"]


def test_the_commit_of_a_chat_is_told_in_its_conversation(client, live_chat, worktree_flow, worktree_chat, run_command, script):
    write_and_end(live_chat, worktree_flow, worktree_chat, run_command, script)

    turns = client.get(f"/api/v1/documents/{worktree_chat['doc_id']}/conversation/turns")

    assert turns.status_code == 200, turns.text
    assert "(chat): update" in turns.text, turns.text
