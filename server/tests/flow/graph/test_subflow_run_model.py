"""What a run reads from a drawing with subflows: line names, the cards before a card, the subflows it went into."""
from flowgate.flow.graph.model import subflow, subflow_lines

NODES = [{"node_key": key, "node_type": kind, "subflow_key": inside} for key, kind, inside in (
    ("r", "document", None), ("a", "custom", None), ("s", "subflow", None), ("b", "custom", None),
    ("start", "subflow_start", "s"), ("x", "custom", "s"), ("y", "custom", "s"), ("end", "subflow_end", "s"))]
EDGES = [{"edge_id": f"{source}>{target}", "source": source, "target": target, "condition": None}
         for source, target in (("r", "a"), ("a", "s"), ("s", "b"), ("start", "x"), ("start", "y"), ("x", "end"),
                                ("y", "end"))]


def test_a_run_reads_the_lines_with_the_start_and_end_cards():
    run = subflow_lines.expanded(NODES, EDGES)
    canvas = subflow_lines.compute(NODES, EDGES)

    assert "s" not in run.line_of and canvas.line_of["s"] == 1
    assert {key: run.line_of[key] for key in ("start", "x", "y", "end", "b")} == {
        "start": 1, "x": 1, "y": 2, "end": 1, "b": 1}
    assert {key: canvas.line_of[key] for key in run.line_of} == run.line_of


def test_a_drawing_without_a_subflow_has_the_same_lines_either_way():
    nodes = [node for node in NODES if node["node_key"] in ("r", "a", "b")]
    edges = [{"edge_id": "1", "source": "r", "target": "a"}, {"edge_id": "2", "source": "r", "target": "b"}]

    assert subflow_lines.expanded(nodes, edges) == subflow_lines.compute(nodes, edges)


def test_the_card_before_the_subflow_stands_before_its_first_cards():
    types = {node["node_key"]: node["node_type"] for node in NODES}
    preds = {"start": ["a"], "x": ["start"], "end": ["x", "y"], "b": ["end"]}

    assert subflow.before("x", types, preds) == ["a"]
    assert subflow.before("b", types, preds) == ["end"]


def test_a_run_went_into_a_subflow_once_its_start_card_started():
    assert subflow.entered(NODES, {"a", "x"}) == set()
    assert subflow.entered(NODES, {"start"}) == {"s"}
