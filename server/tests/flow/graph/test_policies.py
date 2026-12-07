"""The decided Graph execution policies (start, fork, join, completion, rejection path, report pair, gate)
and their registration as the system default a new run snapshots."""
import pytest

from flowgate.flow.graph.engine.run import policy_snapshot
from flowgate.flow.graph.model import policies as policy_registry
from flowgate.flow.graph.model.graph_model import Graph, GraphEdge, GraphNode
from flowgate.flow.graph.model.run_policies import PolicyUndecided
from flowgate.flow.graph.policies import completion, fork, gate, join, rejection_path, report_pair, start

EXPECTED_DEFAULTS = {
    "start_node": "root_start", "edge_condition": "fork_all", "parallelism": "unbounded", "join": "and_all",
    "report_pair": "instruction_result", "rejection_path": "stop_path", "completion": "all_targets_done",
    "gate_node": "human_confirm_v1",
}


def node(key, node_type="custom", doc_type=None):
    return GraphNode(key=key, node_type=node_type, doc_type=doc_type, label=key)


def requirement(key):
    return node(key, "document", "R")


def graph(nodes, edges=()):
    return Graph(nodes=tuple(nodes),
                 edges=tuple(GraphEdge(f"e{index}", source, target) for index, (source, target) in enumerate(edges)))


class State:
    def __init__(self, statuses=None, active=False, discarded=()):
        self._statuses = statuses or {}
        self.has_active_attempts = active
        self.discarded = frozenset(discarded)

    def node(self, key):
        status = self._statuses.get(key)
        return None if status is None else type("NodeRun", (), {"status": status})()


# ── start ────────────────────────────────────────────────────────────────────

def test_start_opens_the_requirement_card_with_an_outgoing_edge():
    line = graph([requirement("r"), node("a"), node("b")], [("r", "a"), ("a", "b")])

    assert start.ROOT_START_NODE.select(line, None) == ["r"]


@pytest.mark.parametrize("nodes, edges", [
    ([requirement("r"), node("a")], []),                                  # isolated root
    ([node("x"), requirement("r"), node("a")], [("x", "r"), ("r", "a")]),  # root with an incoming edge
    ([node("a"), node("b")], [("a", "b")]),                                # no root card
])
def test_start_without_a_run_start_node_opens_nothing(nodes, edges):
    assert start.ROOT_START_NODE.select(graph(nodes, edges), None) == []


def test_start_with_two_start_nodes_is_undecided():
    two = graph([requirement("r"), node("b", "document", "B"), node("a")], [("r", "a"), ("b", "a")])

    with pytest.raises(PolicyUndecided):
        start.ROOT_START_NODE.select(two, None)


def test_start_validation_reports_multiple_starts_as_undecided():
    issues = start.ROOT_START_NODE.validate(graph([]), {"structure": "multiple_start", "node_keys": ["r", "b"]})

    assert [issue["code"] for issue in issues] == ["rule_undecided"]
    assert start.ROOT_START_NODE.validate(graph([]), {"structure": "branch"}) == []


# ── fork / parallelism / join ────────────────────────────────────────────────

def test_fork_follows_every_outgoing_edge_in_stored_order():
    edges = [GraphEdge("e1", "a", "b", condition="x"), GraphEdge("e2", "a", "c")]

    assert fork.FORK_ALL_EDGES.select("a", {}, edges) == edges


def test_fork_validation_refuses_a_conditioned_edge_only():
    refused = fork.FORK_ALL_EDGES.validate(graph([]), {"structure": "edge_condition", "edge_ids": ["e1"]})

    assert refused[0]["code"] == "rule_undecided"
    assert fork.FORK_ALL_EDGES.validate(graph([]), {"structure": "branch"}) == []


def test_parallelism_admits_every_candidate_once():
    assert fork.UNBOUNDED_PARALLELISM.admit(["b", "c", "b"], ["a"]) == ["b", "c"]


@pytest.mark.parametrize("states, expected", [
    ([{"state": "completed"}, {"state": "completed"}], "open"),
    ([{"state": "completed"}, {"state": "open"}], "wait"),
    ([{"state": "rejected"}], "wait"),
])
def test_join_opens_only_when_every_incoming_edge_completed(states, expected):
    assert join.AND_JOIN.openable("j", states) == expected


# ── completion ───────────────────────────────────────────────────────────────

LINE = graph([requirement("r"), node("a"), node("x")], [("r", "a")])


@pytest.mark.parametrize("state, reason", [
    (State({"r": "done", "a": "done"}), "all_targets_done"),
    (State({"r": "done", "a": "open"}), "targets_not_done"),
    (State({"r": "done"}), "targets_not_done"),
    (State({"r": "done", "a": "done"}, active=True), "active_attempts"),
    (State({"r": "done"}, discarded=["a"]), "all_targets_done"),
])
def test_completion_needs_every_run_target_done_and_no_active_attempt(state, reason):
    result = completion.ALL_DONE.evaluate(LINE, state)

    assert result.reason == reason
    assert result.complete is (reason == "all_targets_done")


def test_completion_of_a_revision_without_targets_is_never_complete():
    result = completion.ALL_DONE.evaluate(graph([node("a")]), State({"a": "done"}))

    assert (result.complete, result.reason) == (False, "no_targets")


# ── rejection path / report pair / gate ──────────────────────────────────────

def test_rejected_path_opens_and_closes_nothing():
    assert rejection_path.STOP_REJECTED_PATH.route("a", LINE, State()) == ([], [])


def test_rejection_path_validation_keeps_refusing_a_cycle():
    issues = rejection_path.STOP_REJECTED_PATH.validate(graph([]), {"structure": "cycle", "node_keys": ["a", "b"]})

    assert [issue["code"] for issue in issues] == ["cycle"]


def test_report_pair_structure_stays_undecided():
    issues = report_pair.INSTRUCTION_RESULT_PAIR.validate(graph([]), {"structure": "report_pair"})

    assert issues[0]["code"] == "rule_undecided"
    assert report_pair.INSTRUCTION_RESULT_PAIR.validate(graph([]), {"structure": "join"}) == []


def test_gate_confirm_is_confirmed():
    assert gate.HUMAN_CONFIRM_V1.judge("g", "confirm", None) == "confirmed"


@pytest.mark.parametrize("decision, error", [("reject", gate.GateDecisionRemoved), ("approve", ValueError)])
def test_gate_refuses_a_removed_or_unknown_decision(decision, error):
    with pytest.raises(error):
        gate.HUMAN_CONFIRM_V1.judge("g", decision, None)


# ── registration ─────────────────────────────────────────────────────────────

def test_registered_policies_are_the_system_default_a_run_snapshots(store):
    snapshot = policy_snapshot.policy_set_for_run("any-flow")

    assert {key: snapshot["entries"][key]["value"] for key in EXPECTED_DEFAULTS} == EXPECTED_DEFAULTS
    assert snapshot["entries"]["custom_node"]["value"] == policy_registry.UNDECIDED
    assert snapshot["digest"] == policy_snapshot.snapshot_digest(snapshot["entries"])


def test_validator_sees_every_decided_slot(store):
    states = policy_registry.policy_states()

    assert states == {key: EXPECTED_DEFAULTS[key] for key in policy_registry.GRAPH_POLICY_KEYS}
