"""Conflict resolution in the API tool loop: no submission next to a failed read, and bounded reading."""
import json

import pytest

from flowgate.ai.source.tools.api_server import ToolError
from testkit.fakes.ai_api_loop import api_loop, call  # noqa: F401  (fixture)

DONE = {"files": [], "complete": True}
PART = {"files": [{"path": "a.py", "content": "x = 1\n"}], "complete": False}
READ = {"path": "a.py"}
ELIDED = ('{"ok": true, "elided": "Dropped after a later resolve_git_conflict call was accepted; '
          'read again if still needed."}')


def read(call_id):
    return call("read_source_file", READ, call_id)


def resolve(data=None, call_id="submit"):
    return call("resolve_git_conflict", DONE if data is None else data, call_id)


@pytest.mark.parametrize("failure", [
    (404, {"ok": False, "error": {"code": "not_found", "message": "no such file"}}),
    ToolError(409, "group_worktree_unavailable"),
    OSError("disk"),
    (200, {}),
], ids=["refused", "tool error", "crash", "malformed result"])
def test_submission_next_to_a_failed_read_is_not_sent(api_loop, failure):
    api_loop.answer("read_source_file", 200, {"ok": True}).answer("read_source_file", failure)
    api_loop.model(read("a"), read("b"), resolve()).model(read("c")).model(resolve(call_id="again"))

    assert api_loop.execute(scope="resolve_conflict") == ("started_ok", None)

    assert len(api_loop.http.requests) == 1 and len(api_loop.requests) == 3
    results = dict(api_loop.tool_results())
    assert json.loads(results["b"])["ok"] is False
    assert json.loads(results["submit"]) == {
        "ok": False, "op": "resolve_git_conflict",
        "error": {"code": "conflict", "details": {"reason": "prerequisite_tool_failed"}, "message": (
            "not submitted: read_source_file failed in this same turn, so this resolution was written without "
            "that result. Nothing was written or staged. Re-read what you need until it succeeds and submit in a "
            "later turn, or stop without guessing.")}}
    assert api_loop.run["conflict_blocked_submits"] == 1
    assert api_loop.run["tool_calls_executed"] == 4
    assert api_loop.run["api_turn_trace"][0]["disposition"] == "completion_blocked"


def test_failed_read_reasons_shown_to_the_model(api_loop):
    api_loop.answer("read_source_file", OSError("disk")).answer("read_source_file", 200, {})
    api_loop.model(read("a"), read("b")).model(resolve())

    api_loop.execute(scope="resolve_conflict")

    assert api_loop.result_reasons()[:2] == [("a", "tool_failed"), ("b", "malformed_tool_result")]


def test_refused_call_of_the_turn_also_blocks_the_submission(api_loop):
    api_loop.model(call("write_source_file", {"path": "a.py", "content": ""}, "a"), resolve()).model(
        resolve(call_id="again"))

    api_loop.execute(scope="resolve_conflict")

    assert api_loop.result_reasons()[:2] == [("a", "invalid_tool_call"), ("submit", "prerequisite_tool_failed")]
    assert len(api_loop.http.requests) == 1


def test_submission_after_successful_reads_of_the_same_turn_is_sent(api_loop):
    api_loop.model(read("a"), resolve())

    api_loop.execute(scope="resolve_conflict")

    assert len(api_loop.http.requests) == 1
    assert "conflict_blocked_submits" not in api_loop.run


def test_reads_beyond_the_budget_are_refused_and_block_the_submission(api_loop):
    api_loop.conflicts = (0, 0)
    reads = [read(f"r{number}") for number in range(13)]
    api_loop.model(*reads, resolve()).model(resolve(call_id="again"))

    api_loop.execute(scope="resolve_conflict")

    assert api_loop.run["api_turn_budget"] == 4
    assert len(api_loop.inputs("read_source_file")) == 12
    assert json.loads(dict(api_loop.tool_results())["r12"])["error"] == {
        "code": "unavailable", "details": {"reason": "tool_call_budget_exhausted"},
        "message": ("this run's 12 read-tool calls are used up; submit what you have fully read, "
                    "or stop without guessing")}
    assert dict(api_loop.result_reasons())["submit"] == "prerequisite_tool_failed"


@pytest.mark.parametrize("files, chunks, turns", [(0, 0, 4), (2, 5, 16), (10, 100, 60)])
def test_turn_budget_follows_the_size_of_the_conflict(api_loop, files, chunks, turns):
    api_loop.conflicts = (files, chunks)
    api_loop.model(resolve())

    api_loop.execute(scope="resolve_conflict")

    assert api_loop.run["api_turn_budget"] == turns


def test_read_result_over_the_limit_is_refused_instead_of_cut(api_loop):
    payload = {"ok": True, "content": "x" * 20000}
    api_loop.answer("read_source_file", 200, payload)
    api_loop.model(read("a"), resolve()).model(resolve(call_id="again"))

    api_loop.execute(scope="resolve_conflict")

    assert json.loads(api_loop.tool_results()[0][1])["error"] == {
        "code": "unavailable", "details": {"reason": "result_too_large"},
        "message": (f"the result is {len(json.dumps(payload))} characters and tool results are limited to 16000; "
                    "read a narrower start_line/end_line range")}
    assert api_loop.result_reasons()[1] == ("submit", "prerequisite_tool_failed")


@pytest.mark.parametrize("remaining, instruction", [
    (["b.py"], "Accepted. Continue with remaining_conflicts, then call resolve_git_conflict with complete=true."),
    ([], 'Accepted. No conflicts remain: call resolve_git_conflict with {"files": [], "complete": true} to finish.'),
], ids=["some remain", "none remain"])
@pytest.mark.parametrize("provider", ["openai", "claude"])
def test_accepted_part_continues_and_drops_the_earlier_reads(api_loop, provider, remaining, instruction):
    answer = {"ok": True, "result": {"status": "conflict", "remaining_conflicts": remaining}}
    api_loop.http.answer(200, answer)
    api_loop.model(read("old")).model(read("same"), resolve(PART, "part")).model(resolve(call_id="last"))

    assert api_loop.execute(scope="resolve_conflict", provider=provider) == ("started_ok", None)

    assert api_loop.tool_results() == [("old", ELIDED), ("same", '{"ok": true}'),
                                       ("part", json.dumps(answer) + "\n" + instruction), ("last", '{"ok": true}')]
    assert [sent["body"] for sent in api_loop.http.requests] == [PART, DONE]
    assert api_loop.run["conflict_partial_submits"] == 1
