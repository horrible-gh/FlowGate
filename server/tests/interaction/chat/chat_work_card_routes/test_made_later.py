"""The cards an edit-mode chat leaves on the Flow when its AI run ends: a card that could not be made then is made once, later.

Every test commits in a real worktree while the chat's AI run is live and ends the run as the server does.
"""
from testkit.seed import flow_graph_work, source_cards


def test_a_card_that_could_not_be_made_leaves_the_chat_as_it_is_and_is_made_at_the_next_chance(
        talk, live_chat, worktree_flow, worktree_chat, repo, client, monkeypatch):
    monkeypatch.setenv("FLOWGATE_INTERACTIVE_WAIT_SEC", "0")
    run = live_chat(worktree_flow, worktree_chat, mode="edit")
    made = [source_cards.commit(repo, "a.txt", "one\n")]

    with source_cards.git_in_use(worktree_flow):
        run.finish()
        assert run.ended()["end_reason"] == "exited"

    assert source_cards.cards(worktree_flow) == [] and source_cards.unfinished(worktree_flow) == 1
    assert source_cards.head(repo) == made[0] and (repo / "a.txt").read_text(encoding="utf-8") == "one\n"

    talk()

    [card] = source_cards.cards(worktree_flow)
    assert source_cards.told(client, worktree_flow, card) == [("work", made[0])]
    assert source_cards.unfinished(worktree_flow) == 0


def test_no_next_card_opens_until_the_card_of_the_chat_is_in(live_chat, worktree_flow, worktree_chat, repo, admin_user,
                                                             monkeypatch):
    monkeypatch.setenv("FLOWGATE_INTERACTIVE_WAIT_SEC", "0")
    work = flow_graph_work.begin(worktree_flow, admin_user, ["r a b"])
    run = live_chat(worktree_flow, worktree_chat, mode="edit")
    source_cards.commit(repo, "a.txt", "one\n")

    with source_cards.git_in_use(worktree_flow):
        run.finish()
        run.ended()
    work.finish("a", {"person.txt": "person\n"})

    assert work.states() == {"r": "done", "a": "done", "b": "pending"} and work.idle_reason() == "running"

    source_cards.make_waiting(worktree_flow)

    assert [(card["kind"] == "chat_work", card["status"]) for card in source_cards.line(worktree_flow)] == [
        (False, "done"), (False, "done"), (True, "done"), (False, "open")]


def test_a_card_that_failed_too_often_stops_the_run_with_an_error_and_the_next_command_goes_on(
        live_chat, worktree_flow, worktree_chat, repo, admin_user, client, monkeypatch):
    monkeypatch.setenv("FLOWGATE_INTERACTIVE_WAIT_SEC", "0")
    work = flow_graph_work.begin(worktree_flow, admin_user, ["r a b"])
    run = live_chat(worktree_flow, worktree_chat, mode="edit")
    source_cards.commit(repo, "a.txt", "one\n")
    with source_cards.git_in_use(worktree_flow):
        run.finish()
        run.ended()
    work.finish("a", {"person.txt": "person\n"})
    source_cards.give_up(worktree_flow)

    client.get(f"/api/v1/flows/{worktree_flow['group_id']}/runs/current")

    assert work.idle_reason() == "error" and work.states()["b"] == "pending"

    work.resume()
    assert work.idle_reason() == "running" and work.states()["b"] == "pending"
    source_cards.make_waiting(worktree_flow)

    assert [card["status"] for card in source_cards.line(worktree_flow)] == ["done", "done", "done", "open"]


def test_a_chat_run_whose_end_was_never_told_gets_its_card_at_the_next_chance(talk, worktree_flow, worktree_chat, repo,
                                                                             client):
    talk()
    start = source_cards.head(repo)
    lost = source_cards.commit(repo, "lost.txt", "lost\n")
    source_cards.chat_that_never_told(worktree_flow, worktree_chat, start)

    talk()

    [card] = source_cards.cards(worktree_flow)
    assert (card["kind"], card["status"]) == ("chat_work", "done")
    assert source_cards.told(client, worktree_flow, card) == [("work", lost)]
    assert source_cards.unfinished(worktree_flow) == 0


def test_commits_that_have_their_card_never_get_a_second_one(talk, worktree_flow, repo, worktree_chat, admin_user, client,
                                                            pull):
    from flowgate.flow.graph.run.source_card import entry

    made = []
    start, run = talk(lambda: made.extend([source_cards.commit(repo, "a.txt", "one\n"), pull("up.txt")]))
    before = source_cards.line(worktree_flow)

    for run_id in (run.run_id, "aiv2_recovered_later_01"):          # the same end told again, and by another run
        entry.chat_ended(worktree_flow["group_id"], run_id, doc_id=worktree_chat["doc_id"], start_head=start,
                         user_id=admin_user["user_id"])

    assert source_cards.line(worktree_flow) == before and len(before) == 2
    assert source_cards.told(client, worktree_flow, before[0]) == [("work", made[0])]
    assert source_cards.unfinished(worktree_flow) == 0
