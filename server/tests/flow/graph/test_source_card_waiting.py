"""Chat work while a card of the first line is worked on, with a done card behind it: the card of the chat work waits
for that card, and only the card it will stand in front of stays shut meanwhile."""
import pytest

from flowgate.flow.card.settings import repository
from flowgate.flow.card.settings.runtime import run_reads
from flowgate.flow.graph.canvas.flow_guard import with_flow_guard
from flowgate.flow.graph.run import discard
from flowgate.flow.graph.run.source_card import entry, job
from testkit.seed import (
    flow_graph, flow_graph_release as states, flow_graph_rewind as rewinds, flow_graph_work, source_cards)


def chat(work, folder) -> None:
    """An edit-mode chat run that made one commit ended; its card cannot be made yet."""
    start = rewinds.head(folder)
    rewinds.chat_commit(folder, {"chat.txt": "chat\n"})
    entry.chat_ended(work.flow_id, "run-chat-waiting", doc_id=None, start_head=start, user_id=work.user["user_id"])
    assert source_cards.cards(work.flow) == [] and source_cards.unfinished(work.flow) == 1


@pytest.fixture
def waiting(project, flow, admin_user, git_remote):
    """``waiting(main, inside, working)``: the run where ``working`` is worked on by an AI, the card ``t`` behind it is
    done, nothing else has started, and a chat did its work. Returns the run and the AI's execution."""
    def go(main, inside=(), working="x", discarded=()):
        folder = rewinds.connected(project, flow, git_remote("main"))
        work = flow_graph_work.begin(flow, admin_user, main, inside)
        for alias in discarded:
            with_flow_guard(flow["group_id"], lambda: repository.put(
                flow["group_id"], work.keys[alias], discard.FIELD, True, admin_user["user_id"]))
        states.set_status(work.run_id, work.keys["t"], "done")
        states.held(work.run_id, "running")              # an AI takes work of a running run only
        execution = flow_graph.running_execution(work.run_id, work.keys[working])
        chat(work, folder)
        return work, execution

    return go


def make_card(work) -> None:
    """The waiting card is put in; it is called ``chat`` from now on."""
    source_cards.make_waiting(work.flow)
    [card] = source_cards.cards(work.flow)
    work.keys["chat"] = card["key"]


def order(work) -> str:
    names = {key: alias for alias, key in work.keys.items()}
    return " ".join(names[card["key"]] for card in source_cards.line(work.flow))


def started(work) -> set[str]:
    return {alias for alias, status in work.states().items() if status != "pending"}


@pytest.mark.parametrize("main, inside, discarded, shut", [
    (["r x t b", "t c"], (), (), "b"), (["r x t b d", "t c"], (), ("b",), "d"),
    (["r x t s", "t c"], ["start y end"], (), "y")], ids=["card", "behind-a-discarded-card", "subflow"])
def test_only_the_card_behind_the_new_one_stays_shut_until_that_is_in(waiting, main, inside, discarded, shut):
    work, execution = waiting(main, inside, discarded=discarded)

    run_reads.settle_graph_run(work.flow_id)

    assert started(work) - set(discarded) == {"r", "x", "t", "c"}

    flow_graph.end_execution(execution)
    work.finish("x", {"x.txt": "x\n"})
    assert shut not in started(work)

    make_card(work)

    assert order(work).startswith("r x t chat ") and work.states()[shut] == "open"


def test_a_subflow_goes_on_inside_while_the_card_behind_the_new_one_stays_shut(waiting):
    work, execution = waiting(["r s t b"], ["start y z end"], working="y")

    flow_graph.end_execution(execution)
    work.finish("y", {"y.txt": "y\n"})
    assert work.states()["z"] == "open" and "b" not in started(work)
    work.finish("z", {"z.txt": "z\n"})
    assert work.states()["end"] == "done" and "b" not in started(work)

    make_card(work)

    assert order(work) == "r s t chat b" and work.states()["b"] == "open"


def test_a_card_confirmed_in_between_meanwhile_stays_shut_instead(waiting, client):
    work, execution = waiting(["r x t b"])
    body = flow_graph.canvas_request(work.flow)
    body["nodes"].append({"client_key": "tmp_new", "node_type": "custom", "label": "Between"})
    body["edges"] = [e for e in body["edges"] if e["target"] != work.keys["b"]] + [
        {"client_key": "tmp_in", "source": work.keys["t"], "target": "tmp_new"},
        {"client_key": "tmp_out", "source": "tmp_new", "target": work.keys["b"]}]
    states.held(work.run_id, "idle")                    # only then a definition is saved, and the run takes it at once
    saved = client.put(f"/api/v1/flows/{work.flow_id}/graph/draft", json=body)
    assert saved.status_code == 200, saved.text
    states.held(work.run_id, "running")
    work.keys["new"] = next(n["node_key"] for n in source_cards.revision(work.flow)["nodes"] if n["label"] == "Between")

    run_reads.settle_graph_run(work.flow_id)
    assert started(work) == {"r", "x", "t"}

    flow_graph.end_execution(execution)
    work.finish("x", {"x.txt": "x\n"})
    make_card(work)

    assert order(work) == "r x t chat new b" and work.states()["new"] == "open"


def test_the_new_card_comes_in_front_of_the_card_when_its_work_only_stopped(clock, project, flow, admin_user, git_remote):
    folder = rewinds.connected(project, flow, git_remote("main"))
    work = flow_graph_work.begin(flow, admin_user, ["r a x b"])
    work.finish("a", {"a.txt": "a\n"})
    states.held(work.run_id, "running")
    execution = flow_graph.running_execution(work.run_id, work.keys["x"])
    chat(work, folder)

    flow_graph.end_execution(execution)
    clock.advance(job.LINE_CARD_RECHECK_SEC)            # no next card could open, so nothing wakes the waiting card
    make_card(work)

    assert order(work) == "r a chat x b" and work.states()["x"] == "open"
