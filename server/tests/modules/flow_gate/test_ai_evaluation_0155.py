"""0155 AI evaluation routes: batch start, groups, save-as-set and the extended set input."""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

os.environ["TESTING"] = "1"
os.environ.setdefault("SECRET_KEY", "test-secret-key-for-testing-only-32c")
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from pydantic import ValidationError  # noqa: E402

from flowgate.ai.evaluation import routes  # noqa: E402

USER = {"user_id": "u"}


def test_static_paths_match_before_evaluation_id():
    paths = [(sorted(route.methods)[0], route.path) for route in routes.router.routes]
    assert paths.index(("GET", "/ai-evaluations/groups")) < paths.index(("GET", "/ai-evaluations/{evaluation_id}"))
    assert paths.index(("POST", "/ai-evaluations/batch")) < paths.index(
        ("POST", "/ai-evaluations/{evaluation_id}/cancel"))
    assert ("POST", "/ai-evaluations/{evaluation_id}/save-as-set") in paths


def test_batch_checks_manage_and_passes_a_per_target_check(monkeypatch):
    calls = []
    monkeypatch.setattr(routes.service, "start_batch",
                        lambda *args: calls.append(args) or {"started": [], "failed": []})
    monkeypatch.setattr(routes.ai_providers, "get_system_row", lambda provider_id: None)
    monkeypatch.setattr(routes.ai_providers, "list_user", lambda user_id: [{"provider_id": "mine"}])
    body = routes.EvaluationBatchStart(target_provider_ids=["a", "mine"], judge_provider_id="j",
                                       evaluation_set_id="aies_1", locale="ko")
    monkeypatch.setattr(routes._rbac, "_has_permission", lambda *args: True)
    response = routes.start_evaluation_batch(body, user=USER)
    assert response.status_code == 202
    assert calls[0][:5] == (["a", "mine"], "j", "u", "ko", "aies_1")
    check = calls[0][5]
    check("a")
    with pytest.raises(routes.service.EvaluationError) as exc:
        check("mine")
    assert exc.value.code == "evaluation_user_ai_unsupported"
    monkeypatch.setattr(routes._rbac, "_has_permission", lambda *args: False)
    assert routes.start_evaluation_batch(body, user=USER).status_code == 403
    assert len(calls) == 1
    with pytest.raises(ValidationError):
        routes.EvaluationBatchStart(target_provider_ids=[], judge_provider_id="j")


def test_groups_and_save_as_set_call_the_service(monkeypatch):
    monkeypatch.setattr(routes.service, "groups", lambda *args: {"args": args})
    assert routes.evaluation_groups(20, None, "q", "t", user=USER) == {"args": (20, None, "q", "t")}
    saved = []
    monkeypatch.setattr(routes.service, "save_as_set", lambda *args: saved.append(args) or {"set_id": "aies_1"})
    response = routes.save_evaluation_as_set("aie_1", routes.SaveAsSet(name="x"), user=USER)
    assert response.status_code == 201 and saved == [("aie_1", "x", "u")]


def test_set_input_carries_package_fields():
    data = routes.EvaluationSetInput(name="n", instruction="i", sample_files=[{"path": "a.py", "content": "x"}],
                                     criteria={"k": "v"}, reset_package=True).model_dump()
    assert data["sample_files"] == [{"path": "a.py", "content": "x"}]
    assert data["criteria"] == {"k": "v"} and data["reset_package"] is True
    plain = routes.EvaluationSetInput(name="n", instruction="i").model_dump()
    assert plain["sample_files"] is None and plain["criteria"] is None and plain["reset_package"] is None
