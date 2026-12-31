"""Source changes go before an already started card without changing its attempt."""
import pytest

from flowgate.flow.graph.run.execution import fencing
from testkit.seed import flow_graph_release as states
from testkit.seed.source_card_order import A, TWO, kept, order, pull


@pytest.mark.parametrize("card, status", [
    ("b", "open"), ("b", "review"), ("b", "rejected"), ("g", "open"), ("g", "rejected")])
def test_a_pull_comes_in_front_of_a_stopped_card_and_leaves_it_as_it_is(begin, ai_starts, card, status):
    line = begin(f"r a {card} c", a=A)
    states.set_status(line.work.run_id, line.work.keys[card], status)
    before = kept(line, card)
    del ai_starts.jobs[:]

    pull(line)

    assert order(line) == f"r a pull {card} c"
    assert line.work.states() == {"r": "done", "a": "done", "pull": "done", card: status, "c": "pending"}
    assert kept(line, card) == before and ai_starts.jobs == []


def test_a_card_put_in_while_the_stop_gate_is_held_puts_no_started_card_back(begin, flow):
    line = begin("r a b c", a=A)
    before = kept(line, "b")

    with fencing.exclusive(flow["group_id"]):
        line.chat(TWO)

    assert order(line) == "r a chat b c" and kept(line, "b") == before
