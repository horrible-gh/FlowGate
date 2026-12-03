"""F116-5 Canvas line bands: the branch names the Canvas read adds to the F116-2 ``lines`` block.

The Canvas shows each card's line band with its branch when the Flow has a git branch (requirement 3.8). The server
adds ``flow_branch`` and each line's ``branch`` (``<Flow branch>_0N``, F116-3 ``lines.branch_of``); a line no card is
on never gets a branch, and a document-only Flow (no Flow branch) names none.

Rework r1 (requirement 3.7): the names follow the mode the shown run pinned at its first preparation, not the Flow's
stored branch alone: a run started document-only names no branch until the next run, even when git was linked
meanwhile and the Flow has a branch now.
"""
from __future__ import annotations

import json

import pytest

from flowgate.flow.graph.canvas import canvas
from flowgate.flow.graph.model import line_model as lm
from flowgate.flow.graph.run.execution import lines as line_branches
from flowgate.flow.graph.run.execution import workspace
from flowgate.flow.graph.run.result import join as join_run


def N(*keys, join=()):
    return [{"node_key": k, "node_type": "join" if k in join else "document"} for k in keys]


def E(*pairs):
    return [{"edge_id": f"e{i}", "source": s, "target": t} for i, (s, t) in enumerate(pairs)]


@pytest.fixture
def branch(monkeypatch):
    value = {"name": "flowgate_v02test_0116"}
    monkeypatch.setattr(line_branches, "flow_branch", lambda flow_id: value["name"])
    monkeypatch.setattr(canvas, "_branch_mode", lambda project_id, run: "worktree")
    return value


@pytest.fixture
def pinned(monkeypatch):
    """The real ``_branch_mode`` over a fake run store and git setting: ``run_modes`` maps a run id to the mode its
    first preparation recorded (absent: nothing prepared yet), ``git`` is the project's git setting of now."""
    state = {"run_modes": {}, "git": True, "queries": []}

    def events(sql, params):
        state["queries"].append((sql, list(params)))
        assert workspace.CAUSE in params
        mode = state["run_modes"].get(params[0])
        return [{"payload_json": json.dumps({"mode": mode})}] if mode else []

    monkeypatch.setattr(join_run.run_store, "_all", events)
    monkeypatch.setattr(join_run.git.db_git, "get_config", lambda project_id: {"enabled": state["git"]})
    monkeypatch.setattr(line_branches, "flow_branch", lambda flow_id: "flowgate_v02test_0116")
    return state


def _branches(wire):
    return [line["branch"] for line in wire["lines"]]


def test_each_line_with_a_card_is_named_after_the_flow_branch(branch):
    # A -> B, A -> C -> J, B -> J (J a join card); A -> D straight into nothing else: four lines, all with a card.
    lines = lm.compute(N("A", "B", "C", "D", "J", join=("J",)),
                       E(("A", "B"), ("A", "C"), ("A", "D"), ("B", "J"), ("C", "J")))
    wire = canvas._lines_wire("flow-1", lines)
    assert wire["flow_branch"] == "flowgate_v02test_0116"
    assert [(line["line_no"], line["suffix"], line["branch"]) for line in wire["lines"]] == [
        (1, None, "flowgate_v02test_0116"),
        (2, "_02", "flowgate_v02test_0116_02"),
        (3, "_03", "flowgate_v02test_0116_03"),
    ]
    # the F116-2 fields stay as they were
    assert {key for key in wire} == {"lines", "mainlines", "violations", "flow_branch"}
    assert wire["lines"][1]["head_node_key"] == "C"


def test_a_line_that_is_only_an_arrow_gets_no_branch(branch):
    # A -> B -> J and A -> J: the branch arrow A -> J carries line 2 straight into the join point (no card of its own).
    lines = lm.compute(N("A", "B", "J", join=("J",)), E(("A", "B"), ("B", "J"), ("A", "J")))
    wire = canvas._lines_wire("flow-1", lines)
    by_no = {line["line_no"]: line for line in wire["lines"]}
    assert by_no[2]["head_node_key"] is None and by_no[2]["branch"] is None
    assert by_no[1]["branch"] == "flowgate_v02test_0116"


def test_a_document_only_flow_names_no_branch(branch):
    branch["name"] = ""
    lines = lm.compute(N("A", "B", "C"), E(("A", "B"), ("A", "C")))
    wire = canvas._lines_wire("flow-1", lines)
    assert wire["flow_branch"] is None
    assert [line["branch"] for line in wire["lines"]] == [None, None]
    assert [line["suffix"] for line in wire["lines"]] == [None, "_02"]


def test_a_failing_branch_read_still_draws_the_lines(monkeypatch):
    def broken(flow_id):
        raise RuntimeError("git state unavailable")

    monkeypatch.setattr(line_branches, "flow_branch", broken)
    wire = canvas._lines_wire("flow-1", lm.compute(N("A", "B"), E(("A", "B"))))
    assert wire["flow_branch"] is None
    assert [(line["line_no"], line["branch"]) for line in wire["lines"]] == [(1, None)]


def test_a_run_started_document_only_names_no_branch_after_git_is_linked(pinned):
    # The run's first card was prepared without git (document_only); git was linked meanwhile, so the project's git
    # setting is on and the Flow has a branch now -- the run stays document-only until the next run.
    pinned["run_modes"]["run-1"] = "document_only"
    pinned["git"] = True
    lines = lm.compute(N("A", "B", "C"), E(("A", "B"), ("A", "C")))
    wire = canvas._lines_wire("flow-1", lines, "proj-1", {"run_id": "run-1", "status": "running"})
    assert wire["flow_branch"] is None
    assert _branches(wire) == [None, None]
    assert [line["suffix"] for line in wire["lines"]] == [None, "_02"]        # the bands and names stay
    assert pinned["queries"] and pinned["queries"][0][1][0] == "run-1"


def test_a_run_started_with_git_keeps_its_branch_names(pinned):
    pinned["run_modes"]["run-1"] = "worktree"
    pinned["git"] = False                                                     # git setting turned off since
    wire = canvas._lines_wire("flow-1", lm.compute(N("A", "B", "C"), E(("A", "B"), ("A", "C"))), "proj-1",
                              {"run_id": "run-1"})
    assert wire["flow_branch"] == "flowgate_v02test_0116"
    assert _branches(wire) == ["flowgate_v02test_0116", "flowgate_v02test_0116_02"]


def test_with_no_run_prepared_yet_the_git_setting_of_now_decides(pinned):
    lines = lm.compute(N("A", "B", "C"), E(("A", "B"), ("A", "C")))
    # a run whose cards were not prepared yet, and no run at all: the mode the next preparation pins
    for run in ({"run_id": "run-2"}, None):
        pinned["git"] = True
        assert _branches(canvas._lines_wire("flow-1", lines, "proj-1", run)) == [
            "flowgate_v02test_0116", "flowgate_v02test_0116_02"]
        pinned["git"] = False
        assert _branches(canvas._lines_wire("flow-1", lines, "proj-1", run)) == [None, None]


def test_the_canvas_read_hands_its_run_to_the_branch_names():
    import inspect

    source = inspect.getsource(canvas._read)
    assert "_lines_wire(flow_id, lines, project_id, run)" in source


def test_the_public_flow_branch_reads_the_flow_git_state(monkeypatch):
    monkeypatch.setattr(line_branches.git.db_git, "get_state", lambda flow_id: {"branch": " flowgate_x_0001 "})
    assert line_branches.flow_branch("flow-1") == "flowgate_x_0001"
    monkeypatch.setattr(line_branches.git.db_git, "get_state", lambda flow_id: None)
    assert line_branches.flow_branch("flow-1") == ""
