"""Every attempt of a card on line 1 starts from the Flow branch HEAD once that holds its predecessors' results
(``workspace._after_join``), never from its predecessor's older result again; a join card and a subflow's end card keep
their own rule."""
from __future__ import annotations

import pytest

from flowgate.flow.graph.run.execution import workspace
from testkit.fakes.flow_graph_workspace import (  # noqa: F401  (git: fixture)
    HEAD, OLD, git, plan_on_line, use_definition)


def _record(target_type, target_doc, pred_type="document"):
    return {"nodes": [{"node_key": "P", "node_type": pred_type, "doc_type": "TR"},
                      {"node_key": "T", "node_type": target_type, "doc_type": target_doc}],
            "edges": [{"source": "P", "target": "T"}]}


ROW = {"group_id": "p.m.0001", "revision_no": 1, "node_key": "T", "run_id": "R", "attempt_id": "A"}
INPUTS = [("P", "AP", OLD)]
CARDS = [("document", "TS"), ("document", "T"), ("document", "N"), ("custom", None)]


@pytest.mark.parametrize("node_type, doc_type", CARDS)
def test_a_card_starts_from_the_flow_branch_head(monkeypatch, git, node_type, doc_type):
    use_definition(monkeypatch, _record(node_type, doc_type))
    assert workspace._after_join(ROW, INPUTS, "/repo") == HEAD
    assert workspace._after_join(ROW, INPUTS, "/repo", HEAD) == HEAD     # an explicit retry's basis


@pytest.mark.parametrize("doc_type", ["T", "N"])
def test_the_first_card_in_a_subflow_starts_from_the_flow_branch_head(monkeypatch, git, doc_type):
    record = _record("document", doc_type)
    record["nodes"].append({"node_key": "S", "node_type": "subflow_start", "doc_type": None})
    record["edges"] = [{"source": "P", "target": "S"}, {"source": "S", "target": "T"}]
    use_definition(monkeypatch, record)
    assert workspace._after_join(ROW, INPUTS, "/repo") == HEAD


@pytest.mark.parametrize("node_type, doc_type", CARDS)
def test_a_head_without_the_predecessors_result_is_not_taken(monkeypatch, git, node_type, doc_type):
    use_definition(monkeypatch, _record(node_type, doc_type))
    git.clear()
    assert workspace._after_join(ROW, INPUTS, "/repo") is None


@pytest.mark.parametrize("node_type, doc_type", CARDS)
def test_a_card_on_another_line_keeps_its_predecessors_result(monkeypatch, git, node_type, doc_type):
    use_definition(monkeypatch, _record(node_type, doc_type))
    plan_on_line(monkeypatch, workspace.lines.FIRST_LINE + 1, "P")
    assert workspace._after_join(ROW, INPUTS, "/repo") is None


@pytest.mark.parametrize("node_type", ["join", "subflow_end"])
@pytest.mark.parametrize("pred_type, expected", [("document", None), ("join", HEAD), ("subflow_end", HEAD)])
def test_a_merging_card_takes_the_head_only_after_merging_cards(monkeypatch, git, node_type, pred_type, expected):
    use_definition(monkeypatch, _record(node_type, None, pred_type))
    assert workspace._after_join(ROW, INPUTS, "/repo") == expected
