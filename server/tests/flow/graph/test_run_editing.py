"""The run's editing lock (``run.editing``): a running or paused run locks its Flow's graph; a stopped run frees it."""
import pytest

from flowgate.flow.graph.engine.errors import GraphApiError
from flowgate.flow.graph.engine.run import service as run_service
from testkit.seed import flow_graph


@pytest.fixture
def line(flow, admin_user, held_ai):
    return flow_graph.working_line(flow, admin_user, 2)


def extended(line):
    keys = line["keys"]
    nodes = [flow_graph.kept(flow_graph.root("r"), keys["r"]), flow_graph.kept(flow_graph.card("a"), keys["a"]),
             flow_graph.kept(flow_graph.card("b"), keys["b"]), flow_graph.card("c")]
    return nodes, [(keys["r"], keys["a"]), (keys["a"], keys["b"]), (keys["b"], "c")]


@pytest.mark.parametrize("paused", [False, True])
def test_draft_save_is_refused_while_the_run_holds_the_flow(flow, admin_user, line, paused):
    run = flow_graph.start(flow, admin_user)
    if paused:
        run_service.pause_run(flow, run["run_id"], None, admin_user["user_id"])

    with pytest.raises(GraphApiError) as refused:
        flow_graph.save_draft(flow, admin_user, *extended(line))

    assert (refused.value.status, refused.value.code) == (409, "graph_run_locked")
    assert refused.value.params["run_id"] == run["run_id"]


def test_draft_save_is_taken_once_the_run_is_stopped(flow, admin_user, line):
    run = flow_graph.start(flow, admin_user)
    run_service.stop_run(flow, run["run_id"], None, admin_user["user_id"])

    saved = flow_graph.save_draft(flow, admin_user, *extended(line))

    assert saved["keys"]["c"].startswith("gn_")
