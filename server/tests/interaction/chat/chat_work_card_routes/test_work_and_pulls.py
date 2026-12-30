"""The cards an edit-mode chat leaves on the Flow when its AI run ends: one per stretch of its own work and one per pull.

Every test commits in a real worktree while the chat's AI run is live and ends the run as the server does.
"""
import re

from testkit import git
from testkit.seed import flow_graph_release, source_cards


def shown(flow) -> list[tuple]:
    return [(card["kind"], card["status"]) for card in source_cards.cards(flow)]


def test_a_chat_that_changed_nothing_leaves_no_card(talk, worktree_flow, client):
    talk()

    assert source_cards.revision(worktree_flow)["nodes"] == []
    assert client.get(f"/api/v1/flows/{worktree_flow['group_id']}/runs/current").json().get("run") is None


def test_commits_the_ai_made_itself_get_a_done_card_in_a_flow_with_only_a_chat(talk, worktree_flow, repo, client,
                                                                              ai_executor):
    made = []

    start, _run = talk(lambda: made.extend([source_cards.commit(repo, "a.txt", "one\n"),
                                            source_cards.commit(repo, "b.txt", "two\n")]))

    [card] = source_cards.line(worktree_flow)
    assert (card["kind"], card["status"]) == ("chat_work", "done")
    assert re.fullmatch(r"\S+ \S+ \d\d/\d\d \d\d:\d\d", card["label"]), card["label"]
    assert source_cards.told(client, worktree_flow, card) == [("work", made[0]), ("work", made[1])]
    assert source_cards.files(client, worktree_flow, card) == {"a.txt", "b.txt"}
    assert source_cards.attempt(worktree_flow, card) == {
        "from": start, "to": made[1], "result": made[1], "ledger": ("live", made[1])}
    assert ((repo / "a.txt").read_text(encoding="utf-8"), (repo / "b.txt").read_text(encoding="utf-8")) == ("one\n", "two\n")
    assert source_cards.head(repo) == made[1] and len(ai_executor.calls) == 1


def test_what_the_chat_left_uncommitted_joins_the_card_of_its_own_commits(talk, worktree_flow, repo, client):
    made = []

    def work():
        made.append(source_cards.commit(repo, "a.txt", "one\n"))
        (repo / "late.txt").write_text("late\n", encoding="utf-8")

    talk(work)

    [card] = source_cards.cards(worktree_flow)
    assert source_cards.told(client, worktree_flow, card) == [("work", made[0]), ("work", source_cards.head(repo))]
    assert git.run(["show", "HEAD:late.txt"], repo).strip() == "late" and source_cards.head(repo) != made[0]


def test_work_a_pull_and_work_are_three_cards_in_that_order(talk, worktree_flow, repo, client, pull):
    made = []

    talk(lambda: made.extend([source_cards.commit(repo, "a.txt", "one\n", "Merge branch 'main'"), pull("up.txt"),
                              source_cards.commit(repo, "b.txt", "two\n")]))

    first, pulled, last = source_cards.line(worktree_flow)
    assert shown(worktree_flow) == [("chat_work", "done"), ("base_pull", "done"), ("chat_work", "done")]
    assert pulled["label"].startswith("main ")
    assert [source_cards.told(client, worktree_flow, card) for card in (first, pulled, last)] == [
        [("work", made[0])], [("merge", made[1])], [("work", made[2])]]
    assert source_cards.files(client, worktree_flow, pulled) == {"up.txt"}
    assert (repo / "up.txt").read_text(encoding="utf-8") == "up.txt upstream\n"


def test_a_pull_that_only_moved_the_branch_forward_is_a_pull_card(talk, worktree_flow, repo, client, pull):
    start, _run = talk(lambda: pull("up.txt", "--ff-only"))

    [card] = source_cards.line(worktree_flow)
    assert (card["kind"], card["status"]) == ("base_pull", "done")
    assert source_cards.told(client, worktree_flow, card) == [("merge", source_cards.head(repo))]
    assert source_cards.attempt(worktree_flow, card)["from"] == start
    assert source_cards.files(client, worktree_flow, card) == {"up.txt"}


def test_later_chats_gather_into_one_card_until_a_pull_or_a_rewind_comes_between(talk, worktree_flow, repo, client, pull):
    made = []

    start, _run = talk(lambda: made.append(source_cards.commit(repo, "a.txt", "one\n")))
    [first] = source_cards.cards(worktree_flow)
    talk(lambda: made.append(source_cards.commit(repo, "b.txt", "two\n")))

    assert source_cards.cards(worktree_flow) == [first]
    assert source_cards.told(client, worktree_flow, first) == [("work", made[0]), ("work", made[1])]
    assert source_cards.attempt(worktree_flow, first) == {
        "from": start, "to": made[1], "result": made[1], "ledger": ("live", made[1])}

    talk(lambda: pull("up.txt"))
    talk(lambda: made.append(source_cards.commit(repo, "c.txt", "three\n")))

    assert shown(worktree_flow) == [("chat_work", "done"), ("base_pull", "done"), ("chat_work", "done")]
    last = source_cards.cards(worktree_flow)[-1]
    assert source_cards.told(client, worktree_flow, last) == [("work", made[2])]

    run_id = client.get(f"/api/v1/flows/{worktree_flow['group_id']}/runs/current").json()["run"]["run_id"]
    flow_graph_release.set_status(run_id, last["key"], "pending")       # the card as a rewind leaves it
    talk(lambda: made.append(source_cards.commit(repo, "d.txt", "four\n")))

    newest = [c for c in source_cards.cards(worktree_flow) if c["key"] not in (first["key"], last["key"])]
    assert [source_cards.told(client, worktree_flow, c) for c in newest if c["kind"] == "chat_work"] == [[("work", made[3])]]
    assert source_cards.told(client, worktree_flow, last) == [("work", made[2])]
