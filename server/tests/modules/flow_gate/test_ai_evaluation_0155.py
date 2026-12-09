"""0155 AI evaluation routes: batch start, groups, save-as-set and the extended set input."""
from __future__ import annotations

import os
import sqlite3
import sys
from pathlib import Path

import pytest

os.environ["TESTING"] = "1"
os.environ.setdefault("SECRET_KEY", "test-secret-key-for-testing-only-32c")
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from pydantic import ValidationError  # noqa: E402

from flowgate.ai.evaluation import routes  # noqa: E402
from flowgate.ai.evaluation.repository import ai_evaluations  # noqa: E402

USER = {"user_id": "u"}


def test_static_paths_match_before_evaluation_id():
    paths = [(sorted(route.methods)[0], route.path) for route in routes.router.routes]
    assert paths.index(("GET", "/ai-evaluations/groups")) < paths.index(("GET", "/ai-evaluations/{evaluation_id}"))
    assert paths.index(("POST", "/ai-evaluations/batch")) < paths.index(
        ("POST", "/ai-evaluations/{evaluation_id}/cancel"))
    assert ("POST", "/ai-evaluations/{evaluation_id}/save-as-set") in paths


def _owners(monkeypatch, manage: bool) -> None:
    owners = {"mine": "u", "theirs": "v"}
    monkeypatch.setattr(routes.ai_providers, "get_user_row",
                        lambda provider_id: {"owner_user_id": owners[provider_id]} if provider_id in owners else None)
    monkeypatch.setattr(routes._rbac, "_has_permission", lambda *args: manage)


def test_batch_checks_each_target_and_the_judge_owner(monkeypatch):
    calls = []
    monkeypatch.setattr(routes.service, "start_batch",
                        lambda *args, **kwargs: calls.append((args, kwargs)) or {"started": [], "failed": []})
    _owners(monkeypatch, False)
    body = routes.EvaluationBatchStart(target_provider_ids=["a", "mine"], judge_provider_id="j",
                                       evaluation_set_id="aies_1", locale="ko")
    response = routes.start_evaluation_batch(body, user=USER)
    assert response.status_code == 202
    args, kwargs = calls[0]
    # target_limit_min omitted: not passed on, the service default (30 minutes) applies.
    assert args[:5] == (["a", "mine"], "j", "u", "ko", "aies_1") and kwargs == {"viewer": ("u", False)}
    check = args[5]
    check("mine")
    for target, code in (("a", "forbidden"), ("theirs", "evaluation_provider_not_owned")):
        with pytest.raises(routes.service.EvaluationError) as exc:
            check(target)
        assert exc.value.code == code
    _owners(monkeypatch, True)
    check("a")
    other = routes.EvaluationBatchStart(target_provider_ids=["mine"], judge_provider_id="theirs")
    assert routes.start_evaluation_batch(other, user=USER).status_code == 403
    assert len(calls) == 1
    with pytest.raises(ValidationError):
        routes.EvaluationBatchStart(target_provider_ids=[], judge_provider_id="j")


def test_start_allows_the_owner_without_manage(monkeypatch):
    calls = []
    monkeypatch.setattr(routes.service, "start", lambda *args, **kwargs: calls.append(args) or {})
    _owners(monkeypatch, False)
    start = routes.start_evaluation
    assert start(routes.EvaluationStart(target_provider_id="mine", judge_provider_id="sys"), user=USER).status_code == 202
    assert start(routes.EvaluationStart(target_provider_id="sys", judge_provider_id="mine"), user=USER).status_code == 403
    assert start(routes.EvaluationStart(target_provider_id="mine", judge_provider_id="theirs"),
                 user=USER).status_code == 403
    assert len(calls) == 1


def test_groups_and_save_as_set_call_the_service(monkeypatch):
    monkeypatch.setattr(routes._rbac, "_has_permission", lambda *args: False)
    monkeypatch.setattr(routes.service, "groups", lambda *args, **kwargs: {"args": args, **kwargs})
    assert routes.evaluation_groups(20, None, "q", "t", user=USER) == {"args": (20, None, "q", "t"),
                                                                       "viewer": ("u", False)}
    saved = []
    monkeypatch.setattr(routes.service, "save_as_set", lambda *args: saved.append(args) or {"set_id": "aies_1"})
    response = routes.save_evaluation_as_set("aie_1", routes.SaveAsSet(name="x"), user=USER)
    assert response.status_code == 201 and saved == [("aie_1", "x", "u")]


class _Store:
    def __init__(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript("""
            CREATE TABLE ai_providers (provider_id TEXT PRIMARY KEY, owner_scope TEXT, owner_user_id TEXT);
            CREATE TABLE ai_evaluation_sets (set_id TEXT PRIMARY KEY, name TEXT, updated_at TEXT, revision INTEGER);
            CREATE TABLE ai_evaluations (evaluation_id TEXT PRIMARY KEY, target_provider_id TEXT,
              judge_provider_id TEXT, lifecycle TEXT, created_by TEXT, created_at TEXT, updated_at TEXT,
              finished_at TEXT, total_score INTEGER, human_score INTEGER, evaluation_set_id TEXT, task_title TEXT);
            INSERT INTO ai_providers VALUES ('sys1', 'system', NULL), ('sys2', 'system', NULL), ('mine', 'user', 'alice');
            INSERT INTO ai_evaluation_sets VALUES ('aies_1', 'S', '2026-01-01', 1);
            INSERT INTO ai_evaluations VALUES
              ('aie_pub', 'sys1', 'sys2', 'completed', 'bob', '2026-01-02', '2026-01-02', '2026-01-02', 70, NULL, NULL, 'p'),
              ('aie_mine', 'mine', 'sys2', 'completed', 'alice', '2026-01-03', '2026-01-03', '2026-01-03', 90, NULL, NULL, 'm'),
              ('aie_judge', 'sys1', 'mine', 'running', 'alice', '2026-01-04', '2026-01-04', NULL, NULL, NULL, 'aies_1', 'j'),
              ('aie_set', 'sys1', 'sys2', 'completed', 'bob', '2026-01-05', '2026-01-05', '2026-01-05', 50, NULL, 'aies_1', 's');
        """)

    def _fetch_all(self, sql, params=None):
        return [dict(row) for row in self.conn.execute(sql, params or []).fetchall()]

    def _fetch_one(self, sql, params=None):
        row = self.conn.execute(sql, params or []).fetchone()
        return dict(row) if row else None


def test_user_ai_evaluations_are_visible_to_their_creator_only(monkeypatch):
    monkeypatch.setattr(ai_evaluations, "get_store", _Store)

    def seen(viewer):
        keys = ai_evaluations.group_keys(limit=50, viewer_id=viewer)
        rows = ai_evaluations.evaluations_for_groups(
            ["aies_1"], [key["group_key"] for key in keys if key["kind"] == "adhoc"], viewer_id=viewer)
        return ({row["evaluation_id"] for row in ai_evaluations.history(limit=50, viewer_id=viewer)},
                {row["evaluation_id"] for row in rows},
                {row["evaluation_id"] for row in ai_evaluations.latest_completed(["sys1", "mine"], viewer)},
                ai_evaluations.active_count(viewer))

    public = {"aie_pub", "aie_set"}
    assert seen(None) == seen("bob") == (public, public, {"aie_set"}, 0)
    every = public | {"aie_mine", "aie_judge"}
    assert seen("alice") == (every, every, {"aie_set", "aie_mine"}, 1)
    row = ai_evaluations.get("aie_mine")
    assert row["user_ai"] == 1 and ai_evaluations.get("aie_pub")["user_ai"] == 0
    assert ai_evaluations.is_visible(row, "alice") and not ai_evaluations.is_visible(row, "bob")
    assert [key["group_key"] for key in ai_evaluations.group_keys(
        limit=50, viewer_id="bob", target_id="sys1", q="s")] == ["aies_1"]


def test_set_input_carries_package_fields():
    data = routes.EvaluationSetInput(name="n", instruction="i", sample_files=[{"path": "a.py", "content": "x"}],
                                     criteria={"k": "v"}, reset_package=True).model_dump()
    assert data["sample_files"] == [{"path": "a.py", "content": "x"}]
    assert data["criteria"] == {"k": "v"} and data["reset_package"] is True
    plain = routes.EvaluationSetInput(name="n", instruction="i").model_dump()
    assert plain["sample_files"] is None and plain["criteria"] is None and plain["reset_package"] is None


def test_administrator_cancel_never_reveals_another_users_ai_evaluation(monkeypatch):
    service = routes.service
    running = {"evaluation_id": "aie_x", "target_provider_id": "mine", "judge_provider_id": "sys",
               "lifecycle": "running", "created_by": "alice", "user_ai": 1, "task_instruction": "secret"}
    state = {"row": dict(running)}

    def finish(evaluation_id, **kwargs):
        state["row"]["lifecycle"] = "cancelled"
        return True

    monkeypatch.setattr(service.repo, "get", lambda evaluation_id: dict(state["row"]))
    monkeypatch.setattr(service.repo, "finish", finish)
    monkeypatch.setattr(service.repo, "scores", lambda ids: {})
    monkeypatch.setattr(service, "_emit", lambda *args: None)
    monkeypatch.setattr(service, "_public",
                        lambda row, scores, *, full, viewer=None: {"instruction": row["task_instruction"]})
    # The administrator may stop it, but the reply carries no task, answer, work product or score.
    assert service.cancel("aie_x", viewer=("admin", True)) == {
        "evaluation_id": "aie_x", "lifecycle": "cancelled", "can_cancel": False}
    state["row"] = dict(running)
    assert service.cancel("aie_x", viewer=("alice", False)) == {"instruction": "secret"}
    state["row"] = {**running, "user_ai": 0}
    assert service.cancel("aie_x", viewer=("admin", True)) == {"instruction": "secret"}


def test_text_answer_target_receives_the_starting_file_contents(monkeypatch):
    service = routes.service
    from types import SimpleNamespace
    assert not service._local_cli(SimpleNamespace(exec_type="cli", exec_location="remote"))
    assert not service._local_cli(SimpleNamespace(exec_type="api", exec_location="local"))
    assert service._local_cli(SimpleNamespace(exec_type="cli", exec_location="local"))
    code = "print('a')\n```inner```"
    task = {"title": "t", "instruction": "do it", "constraints": [],
            "files": [{"path": "src/a.py", "content": code}, {"path": "big.txt", "content": "x" * 50}]}
    monkeypatch.setattr(service, "TARGET_FILE_BUDGET_CHARS", 40)
    sample = f"eval_1/{service.SAMPLE_DIR}"
    remote = service._target_prompt(task, False, "eval_1")
    assert f"### {sample}/src/a.py\n````\n{code}\n````" in remote
    assert f"### {sample}/big.txt (50 characters, content not included: prompt budget exceeded)" in remote
    local = service._target_prompt(task, True, "eval_1")
    assert f"- {sample}/src/a.py" in local and code not in local
    empty = service._target_prompt({**task, "files": [], "constraints": ["c"]}, False, "eval_1")
    assert "Starting files:\n- (none)" in empty


_CHECKS = {"files": [{"path": "test_out.py", "content": "import unittest\n"}],
           "command": "python -m unittest discover -s checks"}


def _judge_reply(**over):
    import json
    reply = {"title": "t", "summary": "s", "instruction": "Use only the Python standard library.",
             "files": [{"path": "a.py", "content": "x = 1\n"}], "constraints": [],
             "criteria": {key: "good" for key in routes.service.CRITERION_KEYS}, "checks": _CHECKS}
    reply.update(over)
    return json.dumps({key: value for key, value in reply.items() if value is not None})


def test_judge_checks_accept_python_unittest_only():
    service = routes.service
    assert service._parse_task(_judge_reply())["checks"] == _CHECKS
    three = {**_CHECKS, "command": "python3 -m unittest checks.test_out"}
    assert service._parse_task(_judge_reply(checks=three))["checks"]["command"] == three["command"]
    for bad in (None, {"files": [], "command": _CHECKS["command"]},
                {**_CHECKS, "command": "pytest checks"}, {**_CHECKS, "command": "python -c 'x'"},
                {**_CHECKS, "command": "python -m pytest"}, {**_CHECKS, "command": "python -m 'unittest"},
                {**_CHECKS, "command": "python -m unittest " + "x" * 500},
                {"files": [{"path": "../t.py", "content": ""}], "command": _CHECKS["command"]}):
        with pytest.raises(service._StageFailed) as exc:
            service._parse_task(_judge_reply(checks=bad))
        assert exc.value.reason_code == "judge_output_invalid"
    prompt = service._prepare_prompt("English", "eval_1")
    assert "Python standard library only" in prompt and "eval_1/checks/" in prompt and '"checks"' in prompt
    assert 'State "Use only the Python standard library." in the instruction.' in prompt


def test_set_preparation_keeps_the_standard_library_rule():
    service = routes.service
    prompt = service._prepare_prompt("English", "eval_1", {"instruction": "Do X", "constraints": []})
    assert "FIXED by an evaluation set" in prompt and "Python standard library only" in prompt
    assert 'The server adds "Use only the Python standard library." to the instruction' in prompt
    assert service._with_stdlib_note("Do X\n") == "Do X\n\nUse only the Python standard library."
    assert service._with_stdlib_note("Use only the python standard library.") == \
        "Use only the python standard library."


def test_set_checks_are_fixed_with_the_package():
    import json
    service = routes.service
    fixed = {"sample_files": "[]", "criteria": "{}"}
    errors = []
    out = service._package_fields({"checks": _CHECKS}, fixed, errors)
    assert errors == [] and json.loads(out["checks"]) == _CHECKS
    errors = []
    service._package_fields({"checks": _CHECKS}, {}, errors)
    assert {error["field"] for error in errors} == {"sample_files", "criteria"}
    errors = []
    service._package_fields({"checks": {**_CHECKS, "command": "sh -c x"}}, fixed, errors)
    assert errors == [{"field": "checks", "key": "command", "reason": "invalid"}]
    assert service._package_fields({"reset_package": True}, fixed, []) == {
        "sample_files": None, "criteria": None, "checks": None}
    criteria = json.dumps({key: "c" for key in service.CRITERION_KEYS})
    row = {"set_id": "aies_1", "name": "n", "instruction": "i", "constraints": "[]", "sample_files": "[]",
           "criteria": criteria, "checks": json.dumps(_CHECKS), "created_at": "c", "updated_at": "u"}
    assert service._set_public(row)["checks"] == _CHECKS and service._set_public(row)["fixed"]
    # A set fixed before checks existed stays fixed and runs without them.
    old = {**row, "checks": None}
    assert service._set_public(old)["checks"] is None and service._set_package(old) is not None
    body = routes.EvaluationSetInput(name="n", instruction="i", checks=_CHECKS).model_dump()
    assert body["checks"] == _CHECKS
    with pytest.raises(ValidationError):
        routes.EvaluationSetInput(name="n", instruction="i", checks={"files": [], "command": "x", "more": 1})


class _Handle:
    cancelled = False


def test_checks_are_written_only_after_the_target_and_run_on_the_test_line(monkeypatch, tmp_path):
    service = routes.service
    from flowgate.infra.process import command_limits, command_queue
    monkeypatch.setattr(service.document_write_ports, "write_gate", lambda op, paths, write: write())
    scratch = tmp_path / "aiv_1"
    workspace = scratch / "eval_1"
    (scratch / "tmp").mkdir(parents=True)
    workspace.mkdir()
    task = {"title": "t", "summary": "s", "instruction": "i", "constraints": [], "files": [],
            "criteria": {key: "c" for key in service.CRITERION_KEYS}, "checks": _CHECKS}
    baseline = service._materialize(workspace, task)
    assert not (workspace / "checks").exists()
    assert "import unittest" not in service._target_prompt(task, False, "eval_1")
    (workspace / "checks").mkdir()
    (workspace / "checks" / "planted.py").write_text("x")
    calls = []
    row = {"run_id": "cr_1", "status": "completed", "exit_code": 1, "timed_out": 0, "memory_exceeded": 0,
           "stdout_tail": "", "stderr_tail": "F.\n----\nRan 3 tests in 0.01s\n\nFAILED (failures=1)\n",
           "error_code": None, "started_at": "2026-01-01T00:00:00", "finished_at": "2026-01-01T00:00:02"}

    def enqueue(line, argv, cwd, **kwargs):
        calls.append((line, argv, cwd, kwargs))
        return {"run_id": "cr_1", "status": "queued"}

    monkeypatch.setattr(command_queue, "enqueue", enqueue)
    monkeypatch.setattr(command_queue, "wait", lambda run_id, cancelled=None: dict(row))
    run = service._run_checks("aie_1", scratch, workspace, _CHECKS, _Handle())
    assert run == {"status": "failed", "exit_code": 1, "passed": 2, "total": 3, "duration_ms": 2000,
                   "command": _CHECKS["command"], "output_tail": row["stderr_tail"], "reason_code": None}
    line, argv, cwd, kwargs = calls[0]
    assert line == command_limits.TEST and argv == [sys.executable, "-m", "unittest", "discover", "-s", "checks"]
    assert cwd == workspace and kwargs["timeout_seconds"] == 120 and kwargs["env_ref"].startswith("evalcheck:")
    assert sorted(p.name for p in (workspace / "checks").iterdir()) == ["test_out.py"]
    assert all(not item["path"].startswith("checks/") for item in service._collect(workspace, baseline))

    row.update(exit_code=0, stderr_tail="Ran 2 tests in 0.0s\n\nOK (skipped=1)\n")
    assert service._run_checks("aie_1", scratch, workspace, _CHECKS, _Handle())[
        "status"] == "passed"
    row.update(status="failed", exit_code=None, timed_out=1, error_code="command_timed_out", stderr_tail="")
    timed = service._run_checks("aie_1", scratch, workspace, _CHECKS, _Handle())
    assert timed["status"] == "timed_out" and timed["passed"] is None and timed["total"] is None
    row.update(timed_out=0, error_code="command_wait_expired", started_at=None)
    refused = service._run_checks("aie_1", scratch, workspace, _CHECKS, _Handle())
    assert refused["status"] == "error" and refused["reason_code"] == "command_wait_expired"
    assert refused["output_tail"] and refused["duration_ms"] is None
    cancelled = _Handle()
    cancelled.cancelled = True
    with pytest.raises(service.probe.ProbeCancelled):
        service._run_checks("aie_1", scratch, workspace, _CHECKS, cancelled)


def test_unittest_summary_counts():
    counts = routes.service._unittest_counts
    assert counts("Ran 5 tests in 1.2s\n\nOK\n") == (5, 5)
    assert counts("Ran 1 test in 0.1s\n\nFAILED (failures=1, errors=0)\n") == (0, 1)
    assert counts("Ran 4 tests in 0.1s\n\nFAILED (errors=1, skipped=1)\n") == (2, 4)
    assert counts("Ran 4 tests in 0.1s\n") == (None, 4)
    assert counts("Traceback ...") == (None, None)
    # A verdict before the last Ran line belongs to another run.
    assert counts("Ran 2 tests in 0.1s\n\nOK\nRan 3 tests in 0.1s\nTraceback ...\n") == (None, 3)
    assert counts("Ran 2 tests in 0.1s\n\nFAILED (failures=2)\nRan 3 tests in 0.1s\n\nOK\n") == (3, 3)


def test_judge_scores_execution_on_the_check_run():
    service = routes.service
    task = {"title": "t", "instruction": "i", "constraints": [],
            "criteria": {key: "c" for key in service.CRITERION_KEYS}}
    run = {"status": "failed", "exit_code": 1, "passed": 2, "total": 3, "command": _CHECKS["command"],
           "output_tail": "FAILED (failures=1)"}
    text = service._review_prompt(task, "r", Path("."), "eval_1", [], False, "English", run, False)
    assert _CHECKS["command"] in text and "exit code: 1, 2 of 3 tests passed" in text
    assert 'Base the "execution" score on this result.' in text and "do not mark it down" in text
    local = service._review_prompt(task, "r", Path("."), "eval_1", [], False, "English", run, True)
    assert "do not mark it down" not in local
    assert "Server check run" not in service._review_prompt(task, "r", Path("."), "eval_1", [], False, "English")


def test_check_env_keeps_home_and_temp_in_the_scratch(monkeypatch):
    from flowgate.infra.process import command_requests, process_runner
    monkeypatch.setattr(process_runner, "_registered_env", lambda: ({}, []))
    monkeypatch.setenv("FLOWGATE_TOKEN_PEPPER", "secret")
    env = command_requests._evalcheck('{"home": "/s/home", "tmp": "/s/tmp"}')
    assert env["HOME"] == "/s/home" and env["TMPDIR"] == env["TEMP"] == env["TMP"] == "/s/tmp"
    assert env["PYTHONDONTWRITEBYTECODE"] == "1" and "FLOWGATE_TOKEN_PEPPER" not in env


def test_public_shape_carries_the_check_run():
    import json
    service = routes.service
    row = {"evaluation_id": "aie_1", "target_provider_id": "a", "judge_provider_id": "b", "lifecycle": "completed",
           "check_run": json.dumps({"status": "passed"}),
           "task_package": json.dumps({"checks": _CHECKS}), "artifacts": "[]"}
    assert service._public(row, [], full=False)["check_run"] == {"status": "passed"}
    assert service._public(row, [], full=True)["task"]["checks"] == _CHECKS
    plain = service._public({**row, "check_run": None, "task_package": None}, [], full=True)
    assert plain["check_run"] is None and plain["task"]["checks"] is None


_ANSWER = """I wrote the program.

### eval_1/output/app.py
```python
print('hi')
```

`eval_1/sample-project/a.py`:
````
x = 2
```inner```
````

**eval_1/checks/evil.py**
```
import os
```

eval_1/output/../../escape.py
```
x
```

eval_1/output/RESPONSE.md
```
overwritten
```

output/notes.txt
```
first
```

output/notes.txt (new)
~~~
second
~~~

```
no path before this block
```
"""


def test_text_answer_files_are_read_from_their_path_and_fence():
    files = routes.service.answer_files.files_in_answer(_ANSWER, "eval_1", ("output", "sample-project"))
    assert files == {"output/app.py": "print('hi')\n", "sample-project/a.py": "x = 2\n```inner```\n",
                     "output/RESPONSE.md": "overwritten\n", "output/notes.txt": "second\n"}


def _run_worker(monkeypatch, tmp_path, *, trusted: bool):
    import json
    from types import SimpleNamespace
    from flowgate.infra.process import command_queue
    service = routes.service
    scratch = tmp_path / "aiv_1"
    scratch.mkdir()
    seen = {"advance": {}, "prompts": [], "fixed": []}
    target = SimpleNamespace(exec_type="api", exec_location="local")
    judge = SimpleNamespace(exec_type="api", exec_location="local")

    def advance(evaluation_id, lifecycle, **fields):
        seen["advance"][lifecycle] = fields
        return True

    def call(subject, prompt, *args):
        seen["prompts"].append(prompt)
        if subject is target:
            return _ANSWER
        if "Review the TARGET" in prompt:
            return json.dumps({"scores": {key: {"score": 80, "rationale": "r"} for key in service.CRITERION_KEYS},
                               "review": "ok"})
        return _judge_reply(instruction="ignored")

    def enqueue(line, argv, cwd, **kwargs):
        seen["checked"] = {path.relative_to(cwd).as_posix(): path.read_text()
                           for path in sorted(cwd.rglob("*")) if path.is_file()}
        return {"run_id": "cr_1", "status": "queued"}

    finished = {"run_id": "cr_1", "status": "completed", "exit_code": 0, "timed_out": 0, "memory_exceeded": 0,
                "stdout_tail": "", "stderr_tail": "Ran 1 test in 0.0s\n\nOK\n", "error_code": None,
                "started_at": "2026-01-01T00:00:00", "finished_at": "2026-01-01T00:00:01"}
    monkeypatch.setattr(service.document_write_ports, "write_gate", lambda op, paths, write: write())
    monkeypatch.setattr(service, "_create_eval_scratch", lambda: ("aiv_1", scratch, "n"))
    monkeypatch.setattr(service.probe, "_mark_scratch_completed", lambda *args: None)
    monkeypatch.setattr(service.repo, "write_criteria", lambda *args: None)
    monkeypatch.setattr(service.repo, "complete", lambda *args, **kwargs: True)
    monkeypatch.setattr(service.repo, "finish", lambda *args, **kwargs: seen.setdefault("finish", kwargs))
    monkeypatch.setattr(service.repo, "fix_set_package", lambda *args, **kwargs: seen["fixed"].append(kwargs))
    monkeypatch.setattr(service.repo, "save_target_rounds", lambda evaluation_id, value: None)
    monkeypatch.setattr(service.repo, "get", lambda evaluation_id: None)
    monkeypatch.setattr(service, "_emit", lambda *args: None)
    monkeypatch.setattr(service, "_advance", advance)
    monkeypatch.setattr(service, "_call", call)
    monkeypatch.setattr(command_queue, "enqueue", enqueue)
    monkeypatch.setattr(command_queue, "wait", lambda run_id, cancelled=None: dict(finished))
    unfixed = {"set_id": "aies_1", "name": "S", "instruction": "Do X", "constraints": [], "revision": 1}
    service._worker("aie_1", {"handle": _Handle(), "target": target, "judge": judge, "set": unfixed,
                              "shared": None, "trusted_checks": trusted, "target_commands": trusted,
                              "language": "English"})
    assert "finish" not in seen
    return seen, scratch / "eval_1"


def test_text_answer_files_are_restored_before_the_checks_run(monkeypatch, tmp_path):
    import json
    seen, workspace = _run_worker(monkeypatch, tmp_path, trusted=True)
    checked = seen["checked"]
    assert checked["output/app.py"] == "print('hi')\n" and checked["sample-project/a.py"] == "x = 2\n```inner```\n"
    assert checked["output/RESPONSE.md"] == "## Round 1\n\n" + _ANSWER.rstrip() + "\n" and sorted(
        path for path in checked if path.startswith("checks/")) == ["checks/test_out.py"]
    reviewing = seen["advance"]["reviewing"]
    assert reviewing["check_run"]["status"] == "passed" and reviewing["check_run"]["passed"] == 1
    origins = {item["path"]: item["origin"] for item in reviewing["artifacts"]}
    assert origins["output/app.py"] == "created" and origins["sample-project/a.py"] == "modified"
    assert "Server check run" in seen["prompts"][-1] and "import unittest" not in seen["prompts"][1]
    # The set path: the fixed instruction carries the standard-library rule and the checks are fixed.
    assert (workspace / "instruction.md").read_text().endswith("Do X\n\nUse only the Python standard library.\n")
    assert json.loads(seen["fixed"][0]["checks"]) == _CHECKS


def test_checks_from_an_untrusted_judge_never_run(monkeypatch, tmp_path):
    from types import SimpleNamespace
    service = routes.service
    trusted = service._trusted_checks
    assert trusted(SimpleNamespace(scope="system", owner_user_id=None), ("u", False))
    assert not trusted(SimpleNamespace(scope="user", owner_user_id="u"), ("u", False))
    assert not trusted(SimpleNamespace(scope="system", owner_user_id="u"), None)
    assert trusted(SimpleNamespace(scope="user", owner_user_id="u"), ("u", True))
    seen, workspace = _run_worker(monkeypatch, tmp_path, trusted=False)
    assert "checked" not in seen and not (workspace / "checks").exists()
    assert seen["advance"]["reviewing"]["check_run"] == {
        "status": "error", "exit_code": None, "passed": None, "total": None, "duration_ms": None,
        "command": _CHECKS["command"], "output_tail": "", "reason_code": "checks_untrusted_judge"}
    assert seen["advance"]["running"]["task_package"]["checks"] is None
    assert "Server check run" not in seen["prompts"][-1] and seen["fixed"][0]["checks"] is None
    assert (workspace / "output" / "app.py").read_text() == "print('hi')\n"


def test_target_limit_is_chosen_at_start(monkeypatch):
    service = routes.service
    assert service._target_limit_sec() == 1800
    assert service._target_limit_sec(service.TARGET_LIMIT_OMITTED) == 1800
    assert [service._target_limit_sec(m) for m in (30, 60, 120)] == [1800, 3600, 7200]
    for bad in (None, 0, 45, 90, True, "60", 60.0, -30):
        with pytest.raises(service.EvaluationError) as exc:
            service._target_limit_sec(bad)
        assert (exc.value.code, exc.value.status) == ("invalid_request", 422)
    _owners(monkeypatch, False)
    seen = []
    monkeypatch.setattr(service, "start", lambda *args, **kwargs: seen.append(kwargs) or {})
    body = routes.EvaluationStart(target_provider_id="mine", judge_provider_id="sys", target_limit_min=60)
    assert routes.start_evaluation(body, user=USER).status_code == 202
    assert seen[0]["target_limit_min"] == 60
    omitted = routes.EvaluationStart.model_validate({"target_provider_id": "mine", "judge_provider_id": "sys"})
    assert routes.start_evaluation(omitted, user=USER).status_code == 202
    assert "target_limit_min" not in seen[1]
    monkeypatch.undo()
    _owners(monkeypatch, False)
    refused = routes.start_evaluation(routes.EvaluationStart(target_provider_id="mine", judge_provider_id="sys",
                                                             target_limit_min=45), user=USER)
    assert refused.status_code == 422 and b'"invalid_request"' in refused.body
    batch = routes.EvaluationBatchStart(target_provider_ids=["mine"], judge_provider_id="sys", target_limit_min="x")
    assert routes.start_evaluation_batch(batch, user=USER).status_code == 422
    # An explicit null is not "omitted": both starts refuse it with 422 invalid_request.
    null_single = routes.EvaluationStart.model_validate(
        {"target_provider_id": "mine", "judge_provider_id": "sys", "target_limit_min": None})
    null_batch = routes.EvaluationBatchStart.model_validate(
        {"target_provider_ids": ["mine"], "judge_provider_id": "sys", "target_limit_min": None})
    for response in (routes.start_evaluation(null_single, user=USER),
                     routes.start_evaluation_batch(null_batch, user=USER)):
        assert response.status_code == 422 and b'"invalid_request"' in response.body
    with pytest.raises(service.EvaluationError) as null_exc:
        service.start_batch(["a"], "j", "u", target_limit_min=None)
    assert (null_exc.value.code, null_exc.value.status) == ("invalid_request", 422)
    started = []
    monkeypatch.setattr(service, "start", lambda *args, **kwargs: started.append(kwargs) or {"ok": 1})
    monkeypatch.setattr(service.repo, "get_set", lambda set_id: {"set_id": set_id})
    out = service.start_batch(["a", "b"], "j", "u", set_id="aies_1", target_limit_min=120)
    assert len(out["started"]) == 2 and {kw["target_limit_min"] for kw in started} == {120}


def test_public_shape_carries_the_target_limit_and_timing():
    import json
    service = routes.service
    row = {"evaluation_id": "aie_1", "target_provider_id": "a", "judge_provider_id": "b", "lifecycle": "failed",
           "artifacts": "[]", "target_limit_sec": 3600,
           "target_timing": json.dumps({"limit_sec": 3600, "elapsed_sec": 3601, "agent_received_at": "A",
                                        "agent_started_at": "B"})}
    full = service._public(row, [], full=True)
    assert full["target_limit_sec"] == 3600 and full["target_timing"]["agent_started_at"] == "B"
    old = service._public({**row, "target_limit_sec": None, "target_timing": None}, [], full=False)
    assert old["target_limit_sec"] == 1800 and old["target_timing"] is None


def _timeout_worker(monkeypatch, tmp_path, target, failure, limit=3600):
    from flowgate.infra.process import command_queue
    service = routes.service
    scratch = tmp_path / "aiv_1"
    scratch.mkdir(parents=True)
    seen = {"timeouts": {}}

    def call(subject, prompt, handle, timeout, *rest):
        seen["timeouts"]["target" if subject is target else "judge"] = timeout
        if subject is target:
            raise failure
        return _judge_reply()

    monkeypatch.setattr(service.document_write_ports, "write_gate", lambda op, paths, write: write())
    monkeypatch.setattr(service, "_create_eval_scratch", lambda: ("aiv_1", scratch, "n"))
    monkeypatch.setattr(service.probe, "_mark_scratch_completed", lambda *args: None)
    monkeypatch.setattr(service.repo, "write_criteria", lambda *args: None)
    monkeypatch.setattr(service.repo, "finish", lambda *args, **kwargs: seen.setdefault("finish", kwargs))
    monkeypatch.setattr(service.repo, "get", lambda evaluation_id: None)
    monkeypatch.setattr(service, "_emit", lambda *args: None)
    monkeypatch.setattr(service, "_advance", lambda *args, **kwargs: True)
    monkeypatch.setattr(service.repo, "save_target_rounds", lambda evaluation_id, value: None)
    monkeypatch.setattr(service, "_call", call)
    monkeypatch.setattr(command_queue, "enqueue", lambda *args, **kwargs: pytest.fail("checks must not run"))
    from types import SimpleNamespace
    judge = SimpleNamespace(exec_type="api", exec_location="local")
    state = {"handle": _Handle(), "target": target, "judge": judge, "set": None, "shared": None,
             "trusted_checks": True, "target_commands": True, "language": "English"}
    if limit is not None:
        state["target_limit_sec"] = limit
    service._worker("aie_1", state)
    return seen


def test_target_timeout_records_its_timing(monkeypatch, tmp_path):
    from types import SimpleNamespace
    service = routes.service
    job = {"claimed_at": "2026-12-08T10:00:01.000000Z", "started_at": "2026-12-08T10:00:03.000000Z"}
    remote = SimpleNamespace(exec_type="cli", exec_location="remote")
    seen = _timeout_worker(monkeypatch, tmp_path, remote, service._StageFailed("timeout", agent_job=job))
    # A text-answer target works in rounds: its call gets the time left on the stage clock.
    assert seen["timeouts"]["judge"] == service.PREPARE_TIMEOUT_SEC and 3599 < seen["timeouts"]["target"] <= 3600
    finish = seen["finish"]
    assert finish["reason_code"] == "timeout" and finish["failure_stage"] == "running"
    timing = finish["target_timing"]
    assert isinstance(timing["elapsed_sec"], int) and timing["elapsed_sec"] >= 0
    assert {key: value for key, value in timing.items() if key != "elapsed_sec"} == {
        "limit_sec": 3600, "agent_received_at": job["claimed_at"], "agent_started_at": job["started_at"]}
    assert finish["diagnostic_summary"] is None


def test_local_target_timing_has_no_agent_times_and_other_failures_none(monkeypatch, tmp_path):
    from types import SimpleNamespace
    service = routes.service
    local = SimpleNamespace(exec_type="api", exec_location="local")
    seen = _timeout_worker(monkeypatch, tmp_path / "a", local,
                           service._StageFailed("timeout", agent_job={"claimed_at": "x", "started_at": "y"}),
                           limit=None)
    timing = seen["finish"]["target_timing"]
    assert 1799 < seen["timeouts"]["target"] <= 1800 and timing["limit_sec"] == 1800
    assert timing["agent_received_at"] is None and timing["agent_started_at"] is None
    monkeypatch.undo()
    other = _timeout_worker(monkeypatch, tmp_path / "b", local, service._StageFailed("transport_failed"))
    assert other["finish"]["reason_code"] == "transport_failed" and other["finish"]["target_timing"] is None


class _Jobs:
    def get_ai_job(self, job_id, attempt_id):
        assert (job_id, attempt_id) == ("job_1", "att_1")
        return {"claimed_at": "C", "started_at": "S", "status": "CANCELLED"}


def test_remote_probe_timeout_carries_the_agent_job_times(monkeypatch):
    from types import SimpleNamespace
    from flowgate.ai.agents import jobs as agent_jobs
    from flowgate.ai.invoke.engine import runtime as rt
    from flowgate.ai.invoke.engine.providers import remote, remote_api, remote_prompt
    from flowgate.ai.providers import connection_test as connection
    monkeypatch.setattr(agent_jobs, "AgentJobService", _Jobs)
    seen = {}

    def execute(provider, prompt, run):
        seen["timeout"] = (run["timeout_sec"], run["chat_timeout_sec"])
        run["remote_job"] = {"job_id": "job_1", "attempt_id": "att_1"}
        run["timed_out"] = True
        return "started_ok", None

    monkeypatch.setattr(remote, "execute", execute)
    outcome = remote_prompt.complete_prompt({}, "p", owner_user_id="u", timeout=3600)
    assert seen["timeout"] == (3600, 3600)
    assert outcome.kind == rt.PROBE_TIMEOUT and outcome.agent_job == {"claimed_at": "C", "started_at": "S"}
    assert remote_prompt.agent_job_times(None) is None and remote_prompt.agent_job_times({"job_id": "j"}) is None

    def transport(target, owner, handle, project_id=None, on_job=None):
        on_job({"job_id": "job_1", "attempt_id": "att_1"})
        return "post"

    results = [rt.ProbeOutcome(rt.PROBE_TIMEOUT), rt.ProbeOutcome(rt.PROBE_OK, "hi")]
    monkeypatch.setattr(remote_api, "probe_transport", transport)
    monkeypatch.setattr(connection.provider_api, "probe_api_completion", lambda **kwargs: results.pop(0))
    subject = SimpleNamespace(exec_type="api", exec_location="remote", target_agent_id="ag", owner_user_id="u",
                              kind="openai", api_base_url="https://x", api_model="m", credential="c", scope="user")
    timed = connection.execute_prompt(subject, "p", rt.ProbeHandle(), 3600)
    assert timed.kind == rt.PROBE_TIMEOUT and timed.agent_job == {"claimed_at": "C", "started_at": "S"}
    assert connection.execute_prompt(subject, "p", rt.ProbeHandle(), 3600) == rt.ProbeOutcome(rt.PROBE_OK, "hi")
