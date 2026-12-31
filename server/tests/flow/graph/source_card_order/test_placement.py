"""Source changes follow the last done card, including subflows and discarded cards."""
from flowgate.flow.card.settings import repository
from flowgate.flow.graph.canvas.flow_guard import with_flow_guard
from flowgate.flow.graph.run import discard
from testkit.seed import flow_graph_release as states
from testkit.seed.source_card_order import A, ONE, kept, order, pull


def test_a_pull_comes_in_front_of_a_subflow_the_run_went_into(begin):
    line = begin("r a s b", ["start x end"], a=A)
    before = kept(line, "x")

    pull(line)

    assert order(line) == "r a pull s b" and kept(line, "x") == before
    line.work.finish("x", {"x.txt": "x\n"})
    assert line.work.states()["b"] == "open" and line.texts() == {**A, **ONE, "x.txt": "x\n"}


def test_a_pull_does_not_wait_for_a_subflow_the_run_did_not_go_into(begin):
    line = begin("r a s b", ["start x end"], mode="step", a=A)
    states.held(line.work.run_id, "running")

    pull(line)

    assert order(line) == "r a pull s b"


def test_a_pull_comes_after_the_last_done_card_when_a_card_before_it_is_not_done(begin):
    line = begin("r a t b", a=A, t={})
    states.set_status(line.work.run_id, line.work.keys["a"], "open")

    pull(line)

    assert order(line) == "r a t pull b" and line.work.states()["a"] == "open"


def test_a_pull_comes_in_front_of_a_discarded_card(begin, flow, admin_user):
    line = begin("r a x b")
    with_flow_guard(flow["group_id"], lambda: repository.put(
        flow["group_id"], line.work.keys["x"], discard.FIELD, True, admin_user["user_id"]))
    line.work.finish("a", A)
    before = kept(line, "b")

    pull(line)

    assert order(line) == "r a pull x b" and kept(line, "b") == before
