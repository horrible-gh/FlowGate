"""Command card (node type ``exec``): the definition accepts it, its commands run in order and their end is the
node event that completes the card."""
from __future__ import annotations

import shlex
import sys

import pytest

from flowgate.card_commands import repository, runner, service
from modules.flow_gate.graph_workflow.domain import draft_request, frontier
from modules.flow_gate.graph_workflow.domain.graph_model import Graph, GraphEdge, GraphNode, NODE_TYPES, node_kind

pytestmark = pytest.mark.area("card.settings")

PY = shlex.quote(sys.executable)


def _commands(*lines, **over):
    items, errors = service.parse_commands([{"command": line, **over} for line in lines])
    assert errors == []
    return items


def _run(tmp_path, items):
    results = runner.blank_results(items)
    seen = []
    status, succeeded, stopped_at = runner.run(items, results, tmp_path, lambda r, n: seen.append(n))
    return status, succeeded, stopped_at, results, seen


def test_exec_is_a_node_type_with_its_own_kind():
    assert "exec" in NODE_TYPES
    assert node_kind(GraphNode("gn_1", "exec", None, "run"), lambda _t: "unknown") == "exec"
    errors: list = []
    assert draft_request._node(errors, 0, {"client_key": "tmp_1", "node_type": "exec", "doc_type": None,
                                           "label": "copy"}) is not None
    assert errors == []
    draft_request._node(errors, 0, {"client_key": "tmp_1", "node_type": "exec", "doc_type": "T", "label": "copy"})
    assert errors == [{"field": "nodes[0].doc_type", "reason": "must_be_null_for_non_document"}]


def test_commands_succeeded_completes_an_open_command_card():
    graph = Graph((GraphNode("gn_a", "document", "T", "work"), GraphNode("gn_b", "exec", None, "copy")),
                  (GraphEdge("ge_1", "gn_a", "gn_b"),))
    state = frontier.RunState("paused", {"gn_a": frontier.NodeRun("gn_a", "done"),
                                         "gn_b": frontier.NodeRun("gn_b", "open")})
    decision = frontier.resolve(graph, state, frontier.RunEvent("commands_succeeded", "gn_b"), {})
    assert not decision.ignored
    assert [(t.node, t.from_status, t.to_status) for t in decision.node_transitions] == [("gn_b", "open", "done")]
    assert [(p.node, p.outcome) for p in decision.propagation_new] == [("gn_b", "approved")]
    pending = frontier.RunState("paused", {"gn_b": frontier.NodeRun("gn_b", "pending")})
    assert frontier.resolve(graph, pending, frontier.RunEvent("commands_succeeded", "gn_b"), {}).ignored


@pytest.mark.parametrize("raw, reason", [
    ("not a list", "not_a_list"),
    ([{"command": ""}], "invalid_command"),
    ([{"command": "echo 'open"}], "unbalanced_quote"),
    ([{"command": "echo a", "cwd": "/abs"}], "invalid_cwd"),
    ([{"command": "echo a", "cwd": "../up"}], "invalid_cwd"),
    ([{"command": "echo a", "timeout_seconds": 0}], "not_in:1..3600"),
    ([{"command": "echo a", "on_failure": "retry"}], "not_one_of:stop,continue"),
    ([{"command": "echo a", "shell": True}], "unknown_field"),
])
def test_parse_commands_refuses(raw, reason):
    items, errors = service.parse_commands(raw)
    assert items == [] and reason in [e["reason"] for e in errors]


def test_parse_commands_fills_defaults():
    assert _commands(" echo a ") == [{"command": "echo a", "cwd": ".", "timeout_seconds": 300, "on_failure": "stop"}]


def test_all_commands_succeed(tmp_path):
    items = _commands(f"{PY} -c \"open('a.txt','w').write('1')\"", f"{PY} -c \"print('done')\"")
    status, succeeded, stopped_at, results, seen = _run(tmp_path, items)
    assert (status, succeeded, stopped_at) == (repository.SUCCEEDED, 2, None)
    assert (tmp_path / "a.txt").read_text() == "1"
    assert [r["status"] for r in results] == ["succeeded", "succeeded"]
    assert results[1]["exit_code"] == 0 and "done" in results[1]["output_tail"]
    assert seen[-1] == 2


def test_a_failure_stops_the_list_and_the_rest_is_not_run(tmp_path):
    items = _commands(f"{PY} -c \"import sys; print('token=abc123'); sys.exit(3)\"",
                      f"{PY} -c \"open('never.txt','w')\"")
    status, succeeded, stopped_at, results, _seen = _run(tmp_path, items)
    assert (status, succeeded, stopped_at) == (repository.FAILED, 0, 1)
    assert [r["status"] for r in results] == ["failed", "skipped"]
    assert results[0]["exit_code"] == 3
    assert "abc123" not in results[0]["output_tail"] and runner.MASK in results[0]["output_tail"]
    assert not (tmp_path / "never.txt").exists()


def test_continue_runs_the_next_command_after_a_failure(tmp_path):
    items = _commands(f"{PY} -c \"import sys; sys.exit(1)\"", on_failure="continue") + _commands(f"{PY} -c \"print(1)\"")
    status, succeeded, stopped_at, results, _seen = _run(tmp_path, items)
    assert (status, succeeded, stopped_at) == (repository.PARTIAL, 1, None)
    assert [r["status"] for r in results] == ["failed", "succeeded"]


def test_timeout_and_unknown_program_are_failures(tmp_path):
    items = (_commands(f"{PY} -c \"import time; time.sleep(30)\"", timeout_seconds=1, on_failure="continue")
             + _commands("no-such-program-flowgate --x"))
    status, _succeeded, stopped_at, results, _seen = _run(tmp_path, items)
    assert status == repository.FAILED and stopped_at == 2
    assert results[0]["status"] == "timed_out"
    assert results[1]["status"] == "failed" and "program_not_found" in results[1]["output_tail"]


def test_no_shell_is_involved(tmp_path):
    items = _commands(f"{PY} -c \"import sys; print(sys.argv[1:])\" a && b $(c)")
    _status, _succeeded, _stopped, results, _seen = _run(tmp_path, items)
    assert "['a', '&&', 'b', '$(c)']" in results[0]["output_tail"]


def test_no_worktree_fails_the_first_command():
    items = _commands("echo a", "echo b")
    results = runner.blank_results(items)
    status, succeeded, stopped_at = runner.run(items, results, None, lambda r, n: None)
    assert (status, succeeded, stopped_at) == (repository.FAILED, 0, 1)
    assert "worktree_unavailable" in results[0]["output_tail"] and results[1]["status"] == "skipped"
