"""What a chat called from the mobile screen leaves to the cards around it: nothing for the card of an earlier PC chat,
also when nobody could tell where that chat left the branch, and its own commits for the card its document belongs to.
"""
import time

import pytest

from testkit import git
from testkit.seed import flow_graph_work, source_cards


@pytest.fixture
def phone_commit(repo, monkeypatch):
    """``phone_commit()``: the AI of a mobile chat commits ``phone.txt``, a minute after everything before it."""
    def go() -> str:
        with monkeypatch.context() as later:
            later.setenv("GIT_COMMITTER_DATE", f"@{int(time.time()) + 60} +0000")
            return source_cards.commit(repo, "phone.txt", "phone\n")

    return go


def only_card_holds(client, flow, sha: str) -> None:
    [card] = source_cards.cards(flow)
    assert (card["kind"], card["status"]) == ("chat_work", "done")
    assert source_cards.told(client, flow, card) == [("work", sha)]
    assert source_cards.attempt(flow, card)["to"] == sha
    assert source_cards.unfinished(flow) == 0


def test_a_lost_chat_keeps_its_end_when_the_branch_is_unreadable_as_the_mobile_chat_starts(
        talk, live_chat, worktree_flow, worktree_chat, repo, client, phone_commit):
    talk()
    start = source_cards.head(repo)
    lost = source_cards.commit(repo, "lost.txt", "lost\n")
    source_cards.chat_that_never_told(worktree_flow, worktree_chat, start)

    with source_cards.branch_unreadable():
        mobile = live_chat(worktree_flow, worktree_chat, mode="edit", device="mobile")
    phone = phone_commit()
    mobile.finish()
    mobile.ended()

    only_card_holds(client, worktree_flow, lost)
    assert source_cards.head(repo) == phone


@pytest.mark.parametrize("branch_log", ["kept", "gone"])
def test_a_chat_that_ended_on_an_unreadable_branch_gets_nothing_of_the_mobile_chat_after_it(
        talk, live_chat, worktree_flow, worktree_chat, repo, client, phone_commit, branch_log):
    run = live_chat(worktree_flow, worktree_chat, mode="edit")
    own = source_cards.commit(repo, "a.txt", "one\n")
    with source_cards.branch_unreadable():
        run.finish()
        run.ended()
    assert source_cards.cards(worktree_flow) == [] and source_cards.unfinished(worktree_flow) == 1

    def work():
        phone_commit()
        if branch_log == "gone":
            log = repo / git.run(["rev-parse", "--git-path", f"logs/refs/heads/{worktree_flow['branch']}"], repo)
            log.unlink()

    talk(work, device="mobile")

    only_card_holds(client, worktree_flow, own)
    assert (repo / "phone.txt").read_text(encoding="utf-8") == "phone\n"


def test_work_of_a_mobile_chat_that_belongs_to_a_card_goes_to_that_card_and_its_pull_gets_none(
        talk, worktree_flow, worktree_chat, repo, admin_user, client, pull):
    work = flow_graph_work.begin(worktree_flow, admin_user, ["r a b"])
    source_cards.attach(worktree_flow, work.keys["a"], worktree_chat)
    made = []

    def chat_work():
        made.extend([source_cards.commit(repo, "a.txt", "one\n"), pull("up.txt"),
                     source_cards.commit(repo, "b.txt", "two\n")])
        (repo / "late.txt").write_text("late\n", encoding="utf-8")

    talk(chat_work, device="mobile")

    assert source_cards.cards(worktree_flow) == [] and source_cards.unfinished(worktree_flow) == 0
    card = {"key": work.keys["a"]}
    assert set(source_cards.told(client, worktree_flow, card)) == {
        ("work", made[0]), ("work", made[2]), ("work", source_cards.head(repo))}
    assert source_cards.files(client, worktree_flow, card) == {"a.txt", "b.txt", "late.txt"}
