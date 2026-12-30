"""The cards an edit-mode chat leaves on the Flow when its AI run ends: where they stand among the other cards.

Every test commits in a real worktree while the chat's AI run is live and ends the run as the server does.
"""
from testkit.seed import delivery_gate, flow_graph, flow_graph_release, flow_graph_work, source_cards


def test_the_card_stands_in_front_of_the_card_a_person_works_on(talk, worktree_flow, repo, admin_user, ai_executor):
    work = flow_graph_work.begin(worktree_flow, admin_user, ["r a b"])

    talk(lambda: source_cards.commit(repo, "a.txt", "one\n"))

    line = source_cards.line(worktree_flow)
    assert [card["key"] for card in line if card["kind"] != "chat_work"] == [work.keys[name] for name in "rab"]
    assert [(card["kind"] == "chat_work", card["status"]) for card in line] == [
        (False, "done"), (True, "done"), (False, "open"), (False, "pending")]
    assert [e["source"] for e in source_cards.revision(worktree_flow)["edges"] if e["target"] == work.keys["a"]] == [
        line[1]["key"]]
    assert len(ai_executor.calls) == 1

    work.finish("a", {"person.txt": "person\n"})

    assert [card["status"] for card in source_cards.line(worktree_flow)] == ["done", "done", "done", "open"]
    assert ((repo / "a.txt").read_text(encoding="utf-8"), (repo / "person.txt").read_text(encoding="utf-8")) == (
        "one\n", "person\n")


def test_the_card_comes_in_front_of_a_line_that_begins_with_chat_work_that_was_taken_back(talk, worktree_flow, repo,
                                                                                         client):
    talk(lambda: source_cards.commit(repo, "a.txt", "one\n"))
    [first] = source_cards.cards(worktree_flow)
    run_id = client.get(f"/api/v1/flows/{worktree_flow['group_id']}/runs/current").json()["run"]["run_id"]
    flow_graph_release.set_status(run_id, first["key"], "pending")      # the card as a rewind leaves it

    talk(lambda: source_cards.commit(repo, "b.txt", "two\n"))

    assert [(card["key"] == first["key"], card["status"]) for card in source_cards.line(worktree_flow)] == [
        (False, "done"), (True, "pending")]


def test_the_draft_a_person_is_editing_stays_unconfirmed_and_gets_the_same_card(talk, worktree_flow, repo, admin_user,
                                                                              client):
    keys = flow_graph_work.confirmed(worktree_flow, admin_user, ["r a b"])
    body = flow_graph.canvas_request(worktree_flow)
    next(n for n in body["nodes"] if n["node_key"] == keys["b"])["label"] = "Renamed"
    body["nodes"].append({"client_key": "tmp_new", "node_type": "custom", "label": "Not confirmed"})
    body["edges"].append({"client_key": "tmp_arrow", "source": keys["b"], "target": "tmp_new"})
    saved = client.put(f"/api/v1/flows/{worktree_flow['group_id']}/graph/draft", json=body)
    assert saved.status_code == 200, saved.text

    talk(lambda: source_cards.commit(repo, "a.txt", "one\n"))

    [card] = source_cards.cards(worktree_flow)
    assert [c["label"] for c in source_cards.line(worktree_flow)] == ["Root r", card["label"], "Card a", "Card b"]
    draft = flow_graph.canvas_request(worktree_flow)
    assert {n["label"] for n in draft["nodes"]} == {"Root r", card["label"], "Card a", "Renamed", "Not confirmed"}
    new = next(n["node_key"] for n in draft["nodes"] if n["label"] == "Not confirmed")
    assert {(e["source"], e["target"]) for e in draft["edges"]} == {
        (keys["r"], card["key"]), (card["key"], keys["a"]), (keys["a"], keys["b"]), (keys["b"], new)}


def test_the_card_waits_for_the_end_of_the_card_an_ai_works_on_and_comes_before_the_next_one(talk, worktree_flow, repo,
                                                                                            admin_user, client):
    work = flow_graph_work.begin(worktree_flow, admin_user, ["r a b"])
    ai, made = [], []

    def chat_work():
        flow_graph_release.held(work.run_id, "running")
        ai.append(flow_graph.running_execution(work.run_id, work.keys["a"]))
        made.append(source_cards.commit(repo, "a.txt", "one\n"))

    talk(chat_work)

    assert source_cards.cards(worktree_flow) == [] and source_cards.unfinished(worktree_flow) == 1

    flow_graph.end_execution(ai[0])
    work.finish("a", {"card.txt": "card\n"})

    assert work.states() == {"r": "done", "a": "done", "b": "pending"}

    source_cards.make_waiting(worktree_flow)

    line = source_cards.line(worktree_flow)
    assert [card["key"] for card in line if card["kind"] != "chat_work"] == [work.keys[name] for name in "rab"]
    assert [(card["kind"] == "chat_work", card["status"]) for card in line] == [
        (False, "done"), (False, "done"), (True, "done"), (False, "open")]
    assert source_cards.told(client, worktree_flow, line[2]) == [("work", made[0])]


def test_work_of_a_chat_that_belongs_to_a_card_goes_to_that_card(talk, worktree_flow, repo, worktree_chat, admin_user,
                                                                client):
    work = flow_graph_work.begin(worktree_flow, admin_user, ["r a b"])
    source_cards.attach(worktree_flow, work.keys["a"], worktree_chat)
    made = []

    talk(lambda: made.append(source_cards.commit(repo, "a.txt", "one\n")))

    assert source_cards.cards(worktree_flow) == []
    assert source_cards.told(client, worktree_flow, {"key": work.keys["a"]}) == [("work", made[0])]


def test_a_start_card_comes_in_front_when_the_flow_gets_its_requirement_later(talk, worktree_flow, repo, admin_user):
    from flowgate.flow.graph.engine import root_start

    talk(lambda: source_cards.commit(repo, "a.txt", "one\n"))
    [card] = source_cards.cards(worktree_flow)

    delivery_gate.root_document(worktree_flow, admin_user)
    root_start.ensure_in_guard(worktree_flow["group_id"])       # what the registration of a root document does

    first, second = source_cards.line(worktree_flow)
    assert (second["key"], first["status"], second["status"]) == (card["key"], "done", "done")
