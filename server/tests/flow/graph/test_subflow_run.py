"""A run through a subflow: with the whole Flow, for the subflow alone, one step at a time, after a Stop. No Git here."""
import pytest

from flowgate.flow.graph.engine.errors import GraphApiError
from flowgate.flow.graph.run.result import join
from testkit.seed import flow_graph, flow_graph_work


@pytest.fixture
def begin(flow, admin_user):
    """``begin(main, inside, mode=, subflow=)``: the drawing confirmed and its run started."""
    def go(main, inside=(), **command):
        return flow_graph_work.begin(flow, admin_user, main, inside, **command)

    return go


def test_a_run_of_the_whole_flow_goes_through_the_subflow_to_the_end(begin):
    work = begin(["r a s b"], ["start x y end"])
    assert work.told("open") == {"a"}

    for alias, following in (("a", "x"), ("x", "y"), ("y", "b")):
        work.finish(alias)
        assert work.told("open") == {following}
    work.finish("b")

    assert set(work.states().values()) == {"done"} and work.idle_reason() == "completed"
    assert work.opened() == ["a", "start", "x", "y", "end", "b"]
    assert "s" not in work.states()


def test_the_end_card_waits_for_every_last_card_inside(begin):
    work = begin(["r s b"], ["start x end", "start y end"])
    assert work.told("open") == {"x", "y"}

    work.finish("y")
    assert work.told("open") == {"x"} and work.states()["end"] == "pending"
    work.finish("x")

    assert work.states()["end"] == "done" and work.told("open") == {"b"}


@pytest.mark.parametrize("inside, left_out", [((), set()), (("start", "end"), set()), (("start x", "end"), {"x"})])
def test_a_subflow_with_no_way_through_is_passed(begin, inside, left_out):
    work = begin(["r a s b"], inside)
    work.finish("a")

    states = work.states()
    assert (states["start"], states["end"], states["b"]) == ("done", "done", "open")
    assert not left_out & set(states)


# The arrow start -> end as a new subflow has it, no arrow at all, and a card that does not lead to the end.
@pytest.mark.parametrize("inside", [(), ("start", "end"), ("start x", "end")])
@pytest.mark.parametrize("subflow, following", [(None, {"b"}), ("s", set())])
def test_a_step_passes_a_subflow_with_nothing_to_run_however_it_is_drawn(begin, inside, subflow, following):
    work = begin(["r a s b c"], inside, mode="step")
    work.finish("a")

    work.start("step", subflow)

    states = work.states()
    assert (states["start"], states["end"], work.told("open")) == ("done", "done", following)
    assert states["c"] == "pending"


def test_a_card_no_arrow_connects_is_never_run(begin):
    work = begin(["r s b"], ["start x end", "start w", "z"])
    work.finish("x")
    work.finish("b")

    assert work.idle_reason() == "completed" and not {"w", "z"} & set(work.states())


def test_a_run_of_the_subflow_alone_stops_at_its_end_and_the_whole_run_goes_on(begin):
    work = begin(["r a s b"], ["start x y end"], mode="step")
    work.finish("a")
    first = work.run_id
    assert work.idle_reason() == "step_done" and not work.told("open")

    run = work.start("full", "s")
    assert (run["run_id"], run["subflow"], work.told("open")) == (first, work.keys["s"], {"x"})
    work.finish("x")
    work.finish("y")
    assert work.states()["end"] == "done" and work.states()["b"] == "pending"
    assert work.idle_reason() == "step_done"

    run = work.start("full")
    assert run["run_id"] == first and not run.get("subflow") and work.told("open") == {"b"}


def test_only_the_requirement_before_it_lets_the_subflow_start_the_run(begin):
    work = begin(["r s b", "r c"], ["start x end"], mode="full", subflow="s")

    assert work.told("open") == {"x"} and work.states()["c"] == "pending"
    work.finish("x")
    assert work.told("open") == set() and work.states()["b"] == "pending"


def test_each_step_of_the_subflow_opens_its_next_cards_only(begin):
    work = begin(["r s b"], ["start x y end"], mode="step", subflow="s")
    assert work.told("open") == {"x"}

    for alias, following in (("x", {"y"}), ("y", set())):
        work.finish(alias)
        assert work.told("open") == set() and work.idle_reason() == "step_done"
        work.start("step", "s")
        assert work.told("open") == following
    assert work.states()["end"] == "done" and work.states()["b"] == "pending"


def test_a_step_of_the_whole_flow_does_not_spend_itself_on_the_start_card(begin):
    work = begin(["r a s b"], ["start x end"], mode="step")
    work.finish("a")

    work.start("step")

    assert work.told("open") == {"x"}


@pytest.mark.parametrize("again", ["start", "resume"])
def test_a_stopped_run_of_the_subflow_goes_on_inside_it(begin, again):
    work = begin(["r s b"], ["start x end"], mode="full", subflow="s")
    stopped = work.attempt("x")["attempt_id"]
    work.stop()
    assert work.idle_reason() == "stopped"

    run = getattr(work, again)()

    assert run["subflow"] == work.keys["s"] and work.told("open") == {"x"}
    assert work.attempt("x")["attempt_id"] != stopped
    work.finish("x")
    assert work.states()["end"] == "done" and work.states()["b"] == "pending"


def test_a_whole_run_after_a_stopped_run_of_the_subflow_leaves_it(begin):
    work = begin(["r s b"], ["start x end"], mode="full", subflow="s")
    work.stop()

    work.resume("full")
    work.finish("x")

    assert work.told("open") == {"b"}


def test_the_card_after_the_subflow_gets_the_documents_of_its_last_cards(begin):
    work = begin(["r s b"], ["start w x end", "start y end"])
    work.finish("w")
    last = {work.finish("x"), work.finish("y")}

    assert last <= set(join.handed_documents(work.run_id, work.keys["b"]))


def test_a_card_of_the_run_before_an_entered_subflow_keeps_its_arrow(begin, flow, admin_user):
    from flowgate.flow.graph.engine import graph_service
    from flowgate.flow.graph.model import draft_request

    work = begin(["r s b"], ["start x end"])
    work.finish("x")
    body = flow_graph.canvas_request(flow, "main")
    body["edges"] = [edge for edge in body["edges"] if edge["target"] != work.keys["s"]]

    with pytest.raises(GraphApiError) as refused:
        graph_service.save_draft(flow, admin_user["user_id"], draft_request.parse_draft(body), None)

    assert refused.value.status == 409
