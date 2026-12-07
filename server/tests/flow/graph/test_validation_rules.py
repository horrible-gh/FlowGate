"""Pre-run validation of a Graph definition (``validation.validator.validate_graph``, rules 1-5) with the decided
policy set, and the run scope it judges by (``validation.run_scope``). Pure functions: no database."""
from flowgate.flow.graph.model import policies
from flowgate.flow.graph.model.graph_model import Graph, GraphEdge, GraphNode
from flowgate.flow.graph.policies import integration
from flowgate.flow.graph.validation.run_scope import run_scope
from flowgate.flow.graph.validation.validator import validate_graph


def node(key, node_type="custom", doc_type=None):
    return GraphNode(key, node_type, doc_type, f"Card {key}")


ROOT = GraphNode("r", "document", "R", "Requirement")


def graph(nodes, pairs):
    return Graph(nodes=tuple(nodes), edges=tuple(GraphEdge(f"e{index}", s, t, None)
                                                 for index, (s, t) in enumerate(pairs, start=1)))


def decided():
    """The decided policy set as the startup registers it (registering again is a no-op), so the rules do not
    depend on which test file started the app first."""
    integration.register()
    return policies.current()


def codes(g):
    return [item["code"] for item in validate_graph(g, decided())]


def test_an_empty_graph_is_the_only_issue():
    assert codes(Graph()) == ["empty_graph"]


def test_a_line_from_the_root_has_no_issue():
    assert codes(graph([ROOT, node("a"), node("b")], [("r", "a"), ("a", "b")])) == []


def test_an_isolated_card_is_left_out_of_the_run_without_an_issue():
    g = graph([ROOT, node("a"), node("c")], [("r", "a")])

    scope = run_scope(g)

    assert codes(g) == []
    assert set(scope.targets) == {"r", "a"} and "c" not in scope.targets


def test_a_branch_and_a_join_card_are_allowed():
    g = graph([ROOT, node("a"), node("b"), node("j", "join")], [("r", "a"), ("r", "b"), ("a", "j"), ("b", "j")])

    assert codes(g) == []


def test_a_cycle_is_refused_with_its_cards():
    g = graph([ROOT, node("a"), node("b")], [("r", "a"), ("a", "b"), ("b", "a")])

    issues = validate_graph(g, decided())

    cycles = [item for item in issues if item["code"] == "cycle"]
    assert len(cycles) == 1 and cycles[0]["node_keys"] == ["a", "b"]


def test_a_left_out_path_joining_the_run_path_is_refused():
    g = graph([ROOT, node("a"), node("x")], [("r", "a"), ("x", "a")])

    issues = validate_graph(g, decided())

    joined = [item for item in issues if item["code"] == "excluded_path_join"]
    assert [(item["node_keys"], item["edge_ids"]) for item in joined] == [(["x", "a"], ["e2"])]


def test_two_arrows_between_the_same_cards_and_an_arrow_to_nowhere_are_ill_formed():
    g = graph([ROOT, node("a")], [("r", "a"), ("r", "a"), ("a", "missing")])

    found = codes(g)

    assert "duplicate_edge" in found and "dangling_edge" in found


def test_every_issue_has_the_error_shape():
    g = graph([ROOT, node("a"), node("b")], [("r", "a"), ("a", "b"), ("b", "a")])

    for item in validate_graph(g, decided()):
        assert item["severity"] == "error"
        assert set(item) >= {"code", "rule_ref", "structure", "node_keys", "edge_ids"}
