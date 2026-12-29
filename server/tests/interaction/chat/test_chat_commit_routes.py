"""The commit a chat leaves when its run ends: an edit-mode chat commits the worktree, a reading chat commits nothing."""
import re

import pytest

from testkit import git, wait
from testkit.seed import commit_styles, delivery_gate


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


@pytest.fixture
def answer_and_end(live_chat, api_client, client, worktree_flow, worktree_chat, while_a_turn_is_stored):
    """``answer_and_end(message, during=..., then=...)``: an edit-mode chat changes a file and answers with ``message``,
    ``during()`` happens after its check and before it is stored, ``then()`` after it, and the run ends; returns the
    whole message of its commit and the conversation as it is read."""
    def go(message, during=lambda: None, then=lambda: None):
        before = head(worktree_flow)
        run = live_chat(worktree_flow, worktree_chat, mode="edit")
        worker = api_client(token=run.token)
        written = worker.post("/api/v1/remote/write", json={"path": "by_chat.txt", "content": "by the AI\n"})
        while_a_turn_is_stored(during)
        answered = worker.post(f"/api/v1/conversation/{worktree_chat['doc_id']}/turn", json={
            "body": "Done.", "idempotency_key": run.record["token_id"], "commit_message": message})
        assert (written.status_code, answered.status_code) == (200, 201), (written.text, answered.text)
        then()
        run.finish()
        wait.until(lambda: head(worktree_flow) != before, timeout=30, message="the ended chat left no commit")
        turns = client.get(f"/api/v1/documents/{worktree_chat['doc_id']}/conversation/turns")
        return git.run(["log", "-1", "--format=%B"], worktree_flow["path"]).strip(), turns.text

    return go


WHEN = pytest.mark.parametrize("when", ["during", "then"], ids=["while-it-is-stored", "before-the-run-ends"])


@WHEN
@pytest.mark.parametrize("message", [commit_styles.SUBJECT, commit_styles.MESSAGE], ids=["one-line", "with-a-body"])
def test_the_message_of_a_person_with_a_style_is_committed_as_it_was_written(answer_and_end, admin_user, message, when):
    commit_styles.write(admin_user)

    committed, turns = answer_and_end(message, **{when: lambda: commit_styles.write(admin_user, mode="default")})

    assert committed == message
    assert commit_styles.SUBJECT in turns and "게이트를 먼저 등록한다" not in turns


def test_a_long_message_in_a_style_is_cut_not_refused(answer_and_end, admin_user):
    commit_styles.write(admin_user)

    committed, _turns = answer_and_end("가" * 201 + "\n\n" + "나" * 5001)

    assert committed == "가" * 200 + "\n\n" + "나" * 5000


@WHEN
def test_a_message_received_without_a_style_is_committed_the_default_way(answer_and_end, admin_user, when):
    committed, _turns = answer_and_end("keep\nthe login", **{when: lambda: commit_styles.write(admin_user)})

    assert re.fullmatch(r"\w+: keep the login", committed), committed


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
