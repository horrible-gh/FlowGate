"""A test card's engine as a work card's: a rejected report reruns once per review of the card's count, and every
attempt of a test card on line 1 tests the Flow branch HEAD (``workspace._after_join``), never its predecessor's older
result again."""
from __future__ import annotations

import pytest

from flowgate.flow.card.settings.review import report_rerun
from flowgate.flow.graph.run.execution import workspace

OLD, FIX, HEAD = "a" * 40, "b" * 40, "c" * 40


@pytest.mark.parametrize("budget, reruns, left", [
    (1, 0, True),      # review 1 rejected: its rerun, as a work card's review 1 earns its rework
    (1, 1, False),     # the rerun's review rejected: a person decides
    (2, 1, True),
    (2, 2, False),
    (-1, 9, True),
    (None, 0, False),
])
def test_each_rejected_review_of_the_count_earns_one_rerun(budget, reruns, left):
    assert report_rerun.reviews_left(budget, reruns) is left


def _record(target_type, target_doc, pred_type="document"):
    return {"nodes": [{"node_key": "P", "node_type": pred_type, "doc_type": "TR"},
                      {"node_key": "T", "node_type": target_type, "doc_type": target_doc}],
            "edges": [{"source": "P", "target": "T"}]}


@pytest.fixture
def git(monkeypatch):
    ancestors = {(OLD, HEAD)}
    monkeypatch.setattr(workspace.git, "_rev_parse", lambda _root, _ref: HEAD)
    monkeypatch.setattr(workspace.git, "_is_ancestor", lambda _root, sha, head: (sha, head) in ancestors)
    monkeypatch.setattr(workspace.lines, "planned", lambda _row: (workspace.lines.FIRST_LINE, None))
    return ancestors


def _use(monkeypatch, record):
    monkeypatch.setattr(workspace.definition_store, "revision", lambda _flow, _rev: record)


ROW = {"group_id": "p.m.0001", "revision_no": 1, "node_key": "T", "run_id": "R", "attempt_id": "A"}
INPUTS = [("P", "AP", OLD)]


def test_a_test_card_starts_from_the_flow_branch_head(monkeypatch, git):
    _use(monkeypatch, _record("document", "TS"))
    assert workspace._after_join(ROW, INPUTS, "/repo") == HEAD
    assert workspace._after_join(ROW, INPUTS, "/repo", HEAD) == HEAD     # an explicit retry's basis


def test_a_work_card_keeps_its_predecessors_result(monkeypatch, git):
    _use(monkeypatch, _record("document", "TR"))
    assert workspace._after_join(ROW, INPUTS, "/repo") is None


def test_a_head_without_the_predecessors_result_is_not_taken(monkeypatch, git):
    _use(monkeypatch, _record("document", "TS"))
    git.clear()
    assert workspace._after_join(ROW, INPUTS, "/repo") is None


def test_a_test_card_on_another_line_keeps_its_predecessors_result(monkeypatch, git):
    _use(monkeypatch, _record("document", "TS"))
    monkeypatch.setattr(workspace.lines, "planned", lambda _row: (workspace.lines.FIRST_LINE + 1, "P"))
    assert workspace._after_join(ROW, INPUTS, "/repo") is None
