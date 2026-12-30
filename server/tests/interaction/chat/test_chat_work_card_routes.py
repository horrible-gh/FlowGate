"""The cards an edit-mode chat leaves on the Flow when its AI run ends: one per stretch of its own work and one per pull.

Every test commits in a real worktree while the chat's AI run is live and ends the run as the server does.
"""
import re

from testkit import git
from testkit.seed import delivery_gate, flow_graph, flow_graph_release, flow_graph_work, source_cards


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


def test_work_of_a_chat_that_belongs_to_a_card_goes_to_that_card(talk, worktree_flow, repo, worktree_chat, admin_user,
                                                                client):
    work = flow_graph_work.begin(worktree_flow, admin_user, ["r a b"])
    source_cards.attach(worktree_flow, work.keys["a"], worktree_chat)
    made = []

    talk(lambda: made.append(source_cards.commit(repo, "a.txt", "one\n")))

    assert source_cards.cards(worktree_flow) == []
    assert source_cards.told(client, worktree_flow, {"key": work.keys["a"]}) == [("work", made[0])]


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


def test_a_start_card_comes_in_front_when_the_flow_gets_its_requirement_later(talk, worktree_flow, repo, admin_user):
    from flowgate.flow.graph.engine import root_start

    talk(lambda: source_cards.commit(repo, "a.txt", "one\n"))
    [card] = source_cards.cards(worktree_flow)

    delivery_gate.root_document(worktree_flow, admin_user)
    root_start.ensure_in_guard(worktree_flow["group_id"])       # what the registration of a root document does

    first, second = source_cards.line(worktree_flow)
    assert (second["key"], first["status"], second["status"]) == (card["key"], "done", "done")
