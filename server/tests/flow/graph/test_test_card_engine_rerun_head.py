"""Every attempt of a test card on line 1 tests the Flow branch HEAD (``workspace._after_join``), never its
predecessor's older result again."""
from __future__ import annotations

from flowgate.flow.graph.run.execution import workspace
from testkit.fakes.flow_graph_workspace import (  # noqa: F401  (git: fixture)
    HEAD, OLD, git, plan_on_line, use_definition)


def _record(target_type, target_doc, pred_type="document"):
    return {"nodes": [{"node_key": "P", "node_type": pred_type, "doc_type": "TR"},
                      {"node_key": "T", "node_type": target_type, "doc_type": target_doc}],
            "edges": [{"source": "P", "target": "T"}]}


ROW = {"group_id": "p.m.0001", "revision_no": 1, "node_key": "T", "run_id": "R", "attempt_id": "A"}
INPUTS = [("P", "AP", OLD)]


def test_a_test_card_starts_from_the_flow_branch_head(monkeypatch, git):
    use_definition(monkeypatch, _record("document", "TS"))
    assert workspace._after_join(ROW, INPUTS, "/repo") == HEAD
    assert workspace._after_join(ROW, INPUTS, "/repo", HEAD) == HEAD     # an explicit retry's basis


def test_a_work_card_keeps_its_predecessors_result(monkeypatch, git):
    use_definition(monkeypatch, _record("document", "TR"))
    assert workspace._after_join(ROW, INPUTS, "/repo") is None


def test_a_head_without_the_predecessors_result_is_not_taken(monkeypatch, git):
    use_definition(monkeypatch, _record("document", "TS"))
    git.clear()
    assert workspace._after_join(ROW, INPUTS, "/repo") is None


def test_a_test_card_on_another_line_keeps_its_predecessors_result(monkeypatch, git):
    use_definition(monkeypatch, _record("document", "TS"))
    plan_on_line(monkeypatch, workspace.lines.FIRST_LINE + 1, "P")
    assert workspace._after_join(ROW, INPUTS, "/repo") is None
