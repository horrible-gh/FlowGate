"""The Graph run's ports: the run state port registry, the execution hooks without a handler (before the start
sequence), the explicit request span, and the run-stop port told when a running run goes idle."""
import threading

import pytest

from flowgate.flow.graph.ports import graph_execution_hooks, run_state_ports
from testkit import seed
from testkit.seed import flow_graph


# ── run state port registry ──────────────────────────────────────────────────

def test_start_sequence_registers_every_run_state_port(store):
    assert [name for name in run_state_ports.PORT_NAMES if not run_state_ports.registered(name)] == []


@pytest.mark.parametrize("name, handler, error", [
    ("no_such_port", lambda *args: None, ValueError),
    (run_state_ports.SETTLE, "not callable", TypeError),
])
def test_run_state_port_refuses_an_unknown_name_or_a_non_callable(store, name, handler, error):
    with pytest.raises(error):
        run_state_ports.register(name, handler)


# ── execution hooks with no handler ──────────────────────────────────────────

@pytest.mark.parametrize("action", ["request_write", "working", "admit", "execution_wire"])
def test_unwired_execution_port_fails_closed_for_graph_work(unwired_execution_hooks, action):
    with pytest.raises(RuntimeError):
        graph_execution_hooks.call(action, {})


def test_unwired_execution_port_keeps_ordinary_callers_working(unwired_execution_hooks):
    assert graph_execution_hooks.call("legacy_acquire", lambda **options: options["value"], value=7) == 7
    assert graph_execution_hooks.call("guarded_lease", lambda **options: options["value"], value=7) == 7
    assert graph_execution_hooks.call("launch", {"graph_exec_id": None}) is None
    assert graph_execution_hooks.call("held_nodes", "flow") is None
    with pytest.raises(RuntimeError):
        graph_execution_hooks.call("launch", {"graph_exec_id": "gx_1"})


def test_admission_wrapper_passes_a_plain_call_through(unwired_execution_hooks):
    wrapped = graph_execution_hooks.admission(lambda value, graph_exec_id=None: value * 2)

    assert wrapped(21) == 42
    with pytest.raises(RuntimeError):
        wrapped(21, graph_exec_id="gx_1")


# ── explicit request span ────────────────────────────────────────────────────

def test_explicit_request_is_seen_only_inside_its_span_and_thread():
    seen_elsewhere = []

    with graph_execution_hooks.explicit_request():
        inside = graph_execution_hooks.explicit()
        worker = threading.Thread(target=lambda: seen_elsewhere.append(graph_execution_hooks.explicit()))
        worker.start()
        worker.join()

    assert inside is True and seen_elsewhere == [False]
    assert graph_execution_hooks.explicit() is False


# ── run-stop port ────────────────────────────────────────────────────────────

@pytest.fixture
def waiting_flow(flow, admin_user):
    """A Flow whose run goes idle at once: its first card has no AI, so a person must act."""
    seed.documents.create_document(flow, admin_user, type_code="R", title="Requirement")
    flow_graph.linear(flow, admin_user, 1)
    return flow


def test_run_that_goes_idle_is_told_to_the_stop_port(waiting_flow, admin_user, run_stop_handler):
    run = flow_graph.start(waiting_flow, admin_user)

    assert (waiting_flow["group_id"], run["run_id"], "needs_intervention") in run_stop_handler.calls


def test_failing_stop_handler_never_fails_the_run(waiting_flow, admin_user, run_stop_handler):
    run_stop_handler.error = RuntimeError("chat is gone")

    run = flow_graph.start(waiting_flow, admin_user)

    assert run_stop_handler.calls
    assert flow_graph.run_row(run["run_id"])["status"] == "idle"
