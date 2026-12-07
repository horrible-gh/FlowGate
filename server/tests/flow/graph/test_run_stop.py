"""Stop of a run whose AI work is still running (``run.stop``): running -> stopping, kept stopping
(``stop_pending``) while a process end is not confirmed, and stopping -> idle(stopped) once a repeated Stop or the
server start finds that end. A stopping run refuses Pause and Resume and keeps its graph locked.

Each test that leaves a run stopping waits for the Stop's own kill wait (``stop.KILL_WAIT_SEC``) once.
"""
import pytest

from flowgate.flow.graph.engine.errors import GraphApiError
from flowgate.flow.graph.engine.run import service as run_service
from flowgate.flow.graph.run import stop as run_stop
from flowgate.flow.graph.store import run_store
from testkit.seed import flow_graph


@pytest.fixture
def line(flow, admin_user, held_ai):
    return flow_graph.working_line(flow, admin_user, 2)


@pytest.fixture
def run(flow, admin_user, line):
    return flow_graph.start(flow, admin_user)


@pytest.fixture
def working(run, line):
    """Card ``a``'s AI execution, running, whose process end nothing confirms yet."""
    return flow_graph.running_execution(run["run_id"], line["keys"]["a"])


def stop(flow, run, user):
    return run_service.stop_run(flow, run["run_id"], None, user["user_id"])


def status(run):
    row = flow_graph.run_row(run["run_id"])
    return row["status"], row.get("idle_reason")


def test_stop_with_an_unconfirmed_process_end_stays_stopping(flow, run, admin_user, line, working):
    answer = stop(flow, run, admin_user)

    assert answer["run"]["status"] == "stopping" and status(run)[0] == "stopping"
    assert answer["unconfirmed_exec_ids"] == [working["exec_id"]]
    assert flow_graph.run_status_changes(run["run_id"])[-2:] == [
        ("running", "stopping", "user_stop"), ("stopping", "stopping", "stop_pending")]
    assert flow_graph.node_states(run["run_id"])[line["keys"]["a"]] == "open"
    for act, code in ((run_service.pause_run, "run_not_running"), (run_service.resume_run, "run_not_stopped")):
        with pytest.raises(GraphApiError) as refused:
            act(flow, run["run_id"], None, admin_user["user_id"])
        assert (refused.value.status, refused.value.code) == (409, code)
    with pytest.raises(GraphApiError) as locked:
        flow_graph.save_draft(flow, admin_user, [flow_graph.root("r"), flow_graph.card("z")], [("r", "z")])
    assert locked.value.code == "graph_run_locked"


@pytest.mark.parametrize("finish", ["repeated_stop", "server_start"])
def test_stopping_run_goes_idle_stopped_once_the_process_end_is_confirmed(flow, run, admin_user, line, working,
                                                                         finish):
    stop(flow, run, admin_user)
    flow_graph.end_execution(working)

    if finish == "repeated_stop":
        assert stop(flow, run, admin_user)["unconfirmed_exec_ids"] == []
    else:
        run_stop.recover()

    assert status(run) == ("idle", "stopped")
    assert flow_graph.run_status_changes(run["run_id"])[-1] == ("stopping", "idle", "user_stop")
    assert flow_graph.node_states(run["run_id"])[line["keys"]["a"]] == "pending"
    assert run_store.active_attempt_id(run["run_id"], line["keys"]["a"]) is None
