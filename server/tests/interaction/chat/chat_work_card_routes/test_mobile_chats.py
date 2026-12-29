"""The cards an edit-mode chat leaves on the Flow when its AI run ends: none for a chat called from the mobile screen.

Every test commits in a real worktree while the chat's AI run is live and ends the run as the server does.
"""
from testkit import git
from testkit.seed import source_cards


def test_a_chat_called_from_the_mobile_screen_gets_no_card_for_its_work_or_its_pull(talk, worktree_flow, repo, pull):
    from flowgate.ai.invoke.repository import chat_ai_leases

    made, found_after_a_stop = [], []

    def work():
        made.extend([source_cards.commit(repo, "a.txt", "one\n"), pull("up.txt")])
        (repo / "late.txt").write_text("late\n", encoding="utf-8")
        found_after_a_stop.extend(chat_ai_leases.started_runs(worktree_flow["group_id"]))

    talk(work, device="mobile")

    assert source_cards.cards(worktree_flow) == [] and source_cards.unfinished(worktree_flow) == 0
    assert found_after_a_stop == []
    assert git.run(["rev-parse", "HEAD^"], repo).strip() == made[1]
    assert git.run(["rev-parse", "HEAD~2"], repo).strip() == made[0]
    assert [git.run(["show", f"HEAD:{name}"], repo).strip() for name in ("a.txt", "up.txt", "late.txt")] == [
        "one", "up.txt upstream", "late"]


def test_the_card_of_later_chats_holds_nothing_of_the_mobile_chats_before_and_between(talk, worktree_flow, repo, client):
    made = []

    for name, device in (("phone.txt", "mobile"), ("a.txt", "desktop"), ("phone-again.txt", "mobile"), ("b.txt", None)):
        talk(lambda: made.append(source_cards.commit(repo, name, f"{name}\n")), device=device)

    [card] = source_cards.cards(worktree_flow)
    assert (card["kind"], card["status"]) == ("chat_work", "done")
    assert source_cards.told(client, worktree_flow, card) == [("work", made[1]), ("work", made[3])]
    assert source_cards.files(client, worktree_flow, card) == {"a.txt", "b.txt"}
    assert source_cards.head(repo) == made[3]


def test_a_chat_whose_end_was_never_told_ends_where_the_mobile_chat_after_it_started(talk, worktree_flow, worktree_chat,
                                                                                    repo, client):
    talk()
    start = source_cards.head(repo)
    lost = source_cards.commit(repo, "lost.txt", "lost\n")
    source_cards.chat_that_never_told(worktree_flow, worktree_chat, start)

    talk(lambda: source_cards.commit(repo, "phone.txt", "phone\n"), device="mobile")
    talk()

    [card] = source_cards.cards(worktree_flow)
    assert (card["kind"], card["status"]) == ("chat_work", "done")
    assert source_cards.told(client, worktree_flow, card) == [("work", lost)]
    assert source_cards.attempt(worktree_flow, card)["to"] == lost
    assert source_cards.unfinished(worktree_flow) == 0
    assert (repo / "phone.txt").read_text(encoding="utf-8") == "phone\n"
