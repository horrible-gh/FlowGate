"""A run through the subflow waits for its last cards and hands their documents on."""
import pytest

from flowgate.flow.graph.engine.errors import GraphApiError
from flowgate.flow.graph.run.result import join
from testkit.seed import flow_graph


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


def test_a_card_no_arrow_connects_is_never_run(begin):
    work = begin(["r s b"], ["start x end", "start w", "z"])
    work.finish("x")
    work.finish("b")

    assert work.idle_reason() == "completed" and not {"w", "z"} & set(work.states())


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
