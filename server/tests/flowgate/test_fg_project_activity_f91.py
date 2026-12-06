"""F91-20: ``GET /ai-invoke/project-activity`` — Graph run state and live chat per Flow of one project, no card data."""
from __future__ import annotations

import json

import pytest

PROJECT = "proj_f91"
F1, F2, F3 = "proj_f91.none.0001", "proj_f91.none.0002", "proj_f91.none.0003"


@pytest.fixture()
def world(monkeypatch):
    from flowgate.ai.invoke import service as ai_invoke_service
    from flowgate.flow.graph.store import run_store

    state = {
        "runs": [{"run_id": "r1", "active_group_id": F1, "status": "running"},
                 {"run_id": "r2", "active_group_id": F2, "status": "idle"},
                 {"run_id": "r9", "active_group_id": "other.none.0001", "status": "running"}],
        "live": [{"run_id": "a1", "group_id": F2, "project_id": PROJECT, "doc_ref": "proj_f91.none.0002.0003-CH"},
                 {"run_id": "a2", "group_id": F3, "project_id": PROJECT, "doc_ref": "proj_f91.none.0003.0001-T"}],
    }
    monkeypatch.setattr(run_store, "project_active_runs", lambda pid: [dict(r) for r in state["runs"]])
    monkeypatch.setattr(ai_invoke_service, "list_live_runs",
                        lambda *, project_id=None, group_id=None:
                        [dict(r) for r in state["live"] if r["project_id"] == project_id])
    return state


def _activity(project=PROJECT):
    from flowgate.ai.invoke import project_activity
    return project_activity.project_activity(project)


def test_locked_run_and_live_chat_per_flow(world):
    assert _activity() == {"ok": True, "flows": [
        {"group_id": F1, "run_status": "running", "chat_running": False},
        {"group_id": F2, "run_status": None, "chat_running": True},
    ]}                                                    # idle run, non-chat AI and another project are left out


@pytest.mark.parametrize("status", ["running", "paused", "stopping"])
def test_every_locked_status_is_reported(world, status):
    world["runs"][0]["status"] = status
    assert _activity()["flows"][0]["run_status"] == status


def test_nothing_live_is_an_empty_list(world):
    world["runs"].clear()
    world["live"].clear()
    assert _activity() == {"ok": True, "flows": []}


def test_store_reads_only_the_projects_flows(monkeypatch):
    from flowgate.flow.graph.store import run_store
    seen = {}

    def fake_all(sql, params):
        seen["params"] = params
        return [{"run_id": "r1", "active_group_id": F1, "status": "stopped"},
                {"run_id": "r2", "active_group_id": "proj9f91.none.0001", "status": "running"}]

    monkeypatch.setattr(run_store, "available", lambda: True)
    monkeypatch.setattr(run_store, "_all", fake_all)
    rows = run_store.project_active_runs(PROJECT)
    assert seen["params"] == ["proj!_f91.%"]
    assert [(r["active_group_id"], r["status"]) for r in rows] == [(F1, "paused")]


@pytest.fixture()
def route(monkeypatch, world):
    from flowgate.ai.invoke import routes

    who = {"auth": {"issued_to": "viewer", "_is_user_jwt": True}, "readers": {"viewer"}}
    monkeypatch.setattr(routes, "_require_user", lambda request: who["auth"])
    monkeypatch.setattr(routes.db_projects, "get_by_id", lambda pid: {"project_id": pid} if pid == PROJECT else None)
    monkeypatch.setattr(routes, "has_permission",
                        lambda user, project, perm: perm == "project.document.read" and user in who["readers"])
    return who


def _get(project=PROJECT):
    from flowgate.ai.invoke import routes
    response = routes.get_project_activity(project, request=None)
    return response.status_code, json.loads(response.body)


def test_route_answers_a_reader(route):
    status, body = _get()
    assert status == 200 and [f["group_id"] for f in body["flows"]] == [F1, F2]


def test_route_refusals(route):
    assert _get("nope")[0] == 404
    assert _get("Bad Id!")[0] == 422
    route["readers"].clear()
    assert _get()[0] == 403


def test_route_is_classified_in_the_access_inventory():
    from flowgate.account.identity.auth.access_boundary import INVENTORY
    assert INVENTORY["GET /api/v1/ai-invoke/project-activity"] == "authenticated"
