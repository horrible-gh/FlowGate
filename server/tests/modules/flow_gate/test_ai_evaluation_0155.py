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
