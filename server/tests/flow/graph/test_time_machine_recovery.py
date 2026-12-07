"""Graph Time Machine operations left unfinished: the journal (``time_machine.journal``) holds the Flow refused until the
server start (``operation.recover``) or the close of a parked conflict session (``operation.continue_after_conflict``)
finishes the operation from its ``started`` plan.

The unfinished operations are written as the operation itself writes them: a ``started`` entry with the plan of the
assessment (``service.inspect``), then ``partial_failed`` for a DB step that failed after Git, or nothing more for a Git
step parked in the conflict window. The confirm card has no Git work, so the plan has no commit to revert."""
import pytest

from flowgate.flow.graph.canvas.flow_guard import with_flow_guard
from flowgate.flow.graph.engine.run import apply as run_apply
from flowgate.flow.graph.store import run_store
from flowgate.flow.graph.time_machine import journal, operation, service
from flowgate.flow.graph.time_machine.repository import incomplete_operations
from testkit.seed import flow_graph


@pytest.fixture
def decided(client, flow, admin_user):
    """``root -> confirm g -> card a`` started; a person confirmed ``g`` (no Git work), so ``g`` is done and ``a`` waits
    open. Returns ``(run_id, key of g, key of a)``."""
    graph = flow_graph.confirm(flow, admin_user, [flow_graph.root("r"), flow_graph.gate("g"), flow_graph.card("a")],
                               [("r", "g"), ("g", "a")])
    gate, card = graph["keys"]["g"], graph["keys"]["a"]
    for field, value in (("auto_approve", False), ("merge_mode", "hold")):
        response = client.patch(f"/api/v1/flows/{flow['group_id']}/nodes/{gate}/settings",
                                json={"field": field, "value": value})
        assert response.status_code == 200, response.json()
    run_id = flow_graph.start(flow, admin_user)["run_id"]
    response = client.post(f"/api/v1/runs/{run_id}/nodes/{gate}/gate-decision",
                           json={"decision": "confirm", "request_id": "req-1"})
    assert response.status_code == 200, response.json()
    return run_id, gate, card


def unfinished(flow, user, run_id, node_key, *after_start):
    """Journal an operation on ``node_key`` as far as ``started`` plus ``after_start`` statuses; returns its id."""
    assessment = service.inspect(flow["group_id"], node_key)
    assert assessment["allowed"], assessment["reasons"]
    impact = assessment["impact"]
    operation_id = journal.new_operation_id()
    plan = {"node_key": node_key, "node_keys": impact["node_keys"],
            "attempt_ids": sorted(a["attempt_id"] for a in impact["attempts"]), "documents": impact["documents"],
            "commits": [], "gate_decisions": impact["gate_decisions"], "integration_head_inputs": [],
            "operation_id": operation_id}

    def write():
        ctx = run_apply.load_context(run_store.run_by_id(run_id), flow["project_id"], user["user_id"])
        journal.emit(ctx, operation_id, journal.STARTED, node_key=node_key, plan=plan)
        for status in after_start:
            journal.emit(ctx, operation_id, status, phase="db", error={"code": "db_error"}, reverts=[])

    with_flow_guard(flow["group_id"], write)
    return operation_id


def statuses(run_id, operation_id):
    return [entry["operation_status"] for entry in journal.entries(run_id, operation_id)]


def test_a_db_step_that_failed_after_git_keeps_the_flow_refused(client, flow, admin_user, decided):
    run_id, gate, card = decided
    unfinished(flow, admin_user, run_id, gate, journal.PARTIAL_FAILED)

    rewind = client.post(f"/api/v1/runs/{run_id}/nodes/{gate}/time-machine")
    command = client.post(f"/api/v1/flows/{flow['group_id']}/runs", json={"mode": "full"})

    assert rewind.status_code == 409
    assert "previous_operation_incomplete" in [r["code"] for r in rewind.json()["error"]["params"]["reasons"]]
    assert command.status_code == 409, command.json()
    assert command.json()["error"]["code"] == "graph_time_machine_in_progress"
    states = flow_graph.node_states(run_id)
    assert (states[gate], states[card]) == ("done", "open")


def test_the_server_start_finishes_an_operation_whose_db_step_failed(flow, admin_user, decided):
    run_id, gate, card = decided
    operation_id = unfinished(flow, admin_user, run_id, gate, journal.PARTIAL_FAILED)

    operation.recover()

    assert statuses(run_id, operation_id) == ["started", "partial_failed", "completed"]
    assert incomplete_operations(flow["group_id"]) == []
    states = flow_graph.node_states(run_id)
    assert (states[gate], states[card]) == ("pending", "pending")
    assert flow_graph.start(flow, admin_user)["open_node_keys"] == [gate]


def test_a_parked_conflict_goes_on_when_its_session_closes(flow, admin_user, decided):
    run_id, gate, card = decided
    operation_id = unfinished(flow, admin_user, run_id, gate)
    context = {"flow_id": flow["group_id"], "run_id": run_id, "operation_id": operation_id}

    outcome = operation.continue_after_conflict(context)
    again = operation.continue_after_conflict(context)

    assert outcome["operation_status"] == "completed" and outcome["reverts"] == []
    assert again == {"operation_id": operation_id, "operation_status": "finished"}
    assert statuses(run_id, operation_id) == ["started", "completed"]
    states = flow_graph.node_states(run_id)
    assert (states[gate], states[card]) == ("pending", "pending")


def test_a_closed_session_without_its_operation_changes_nothing(decided):
    run_id, gate, _card = decided

    outcome = operation.continue_after_conflict({"run_id": run_id})

    assert outcome == {"operation_status": None, "reason": "context_incomplete"}
    assert flow_graph.node_states(run_id)[gate] == "done"
