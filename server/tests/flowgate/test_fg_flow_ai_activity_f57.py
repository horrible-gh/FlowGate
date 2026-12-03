"""F57 ⓪ (0057 0001-R 4.3.2 종 버튼, Q-9) — the bell's run tab shows a Flow's Q&A responder AI to every viewer.

``/ai-invoke/active-all`` lists only the requesting user's own runs, so a responder another person's run dispatched was
invisible. ``GET /ai-invoke/flow-activity?project_id=`` (``ai.invoke.flow_activity``) lists the project's live runs that
hold a question item's live claim (``dispatched``, unanswered) with the card whose AI asked it (its title), for anyone
with the project's read permission; another project's runs and a run that is no responder are never listed.
"""
from __future__ import annotations

import json

import pytest

PROJECT, FLOW = "proj_f57", "proj_f57.none.0001"


@pytest.fixture()
def world(monkeypatch):
    from flowgate.ai.invoke import service as ai_invoke_service
    from flowgate.workspace.question.repository import question_items
    from flowgate.flow.graph.store import run_store
    from flowgate.flow.card.identity import document_cards

    state = {
        "live": [
            {"run_id": "aiv_resp", "group_id": FLOW, "project_id": PROJECT, "doc_ref": "doc_1", "status": "running",
             "mode": "single", "provider_name": "Codex", "started_at": "2026-12-01T00:00:00Z"},
            {"run_id": "aiv_card", "group_id": FLOW, "project_id": PROJECT, "doc_ref": "doc_2", "status": "running",
             "mode": "single", "provider_name": "Claude", "started_at": "2026-12-01T00:00:00Z"},
        ],
        "claims": {"aiv_resp": [{"id": 7, "seq": 2, "responder_state": "dispatched", "answer_count": 0,
                                 "asker_ai_run_id": "aiv_asker"}]},
        "graph_run": {"run_id": "run_1"},
        "rows": [{"run_id": "run_1", "node_key": "gn_done", "status": "done"},
                 {"run_id": "run_1", "node_key": "gn_work", "status": "open"}],
        "ai_runs": {"gn_done": ["aiv_asker"], "gn_work": ["aiv_old", "aiv_asker"]},
        "titles": {"gn_work": "작업 B"},
        "asked_projects": [],
    }

    def list_live_runs(*, project_id=None, group_id=None):
        state["asked_projects"].append(project_id)
        return [dict(r) for r in state["live"] if r["project_id"] == project_id]

    def by_responder(run_id):
        claims = state["claims"].get(run_id, [])
        if isinstance(claims, Exception):
            raise claims
        return [dict(c) for c in claims]

    monkeypatch.setattr(ai_invoke_service, "list_live_runs", list_live_runs)
    monkeypatch.setattr(question_items, "list_by_responder_run", by_responder)
    monkeypatch.setattr(run_store, "active_run", lambda flow_id: state["graph_run"] if flow_id == FLOW else None)
    monkeypatch.setattr(run_store, "node_runs", lambda run_id: [dict(r) for r in state["rows"]])
    monkeypatch.setattr(run_store, "ai_runs_of_node", lambda run_id, key: list(state["ai_runs"].get(key, [])))
    monkeypatch.setattr(document_cards, "card_titles",
                        lambda flow_id, keys: {k: state["titles"].get(k, k) for k in keys})
    return state


def _activity(project=PROJECT):
    from flowgate.ai.invoke import flow_activity
    return flow_activity.flow_ai_activity(project)


def test_a_live_responder_is_listed_with_the_card_whose_ai_asked(world):
    out = _activity()
    assert out["ok"] is True
    assert out["runs"] == [{
        "run_id": "aiv_resp", "group_id": FLOW, "doc_ref": "doc_1", "status": "running", "mode": "single",
        "provider_name": "Codex", "started_at": "2026-12-01T00:00:00Z", "kind": "qa_answer",
        "node_key": "gn_work", "card_name": "작업 B", "item_seq": 2,
    }]                                                    # the card AI's own run (no claim) is not listed here


@pytest.mark.parametrize("change", [{"responder_state": "answered"}, {"responder_state": "user_decision"},
                                    {"responder_state": "failed"}, {"answer_count": 1}])
def test_a_settled_claim_is_no_responder(world, change):
    world["claims"]["aiv_resp"][0].update(change)
    assert _activity()["runs"] == []


def test_only_the_given_project_is_read(world):
    world["live"].append({"run_id": "aiv_other", "group_id": "other.none.0001", "project_id": "other",
                          "doc_ref": "doc_9", "status": "running", "mode": "single"})
    world["claims"]["aiv_other"] = [{"id": 9, "seq": 1, "responder_state": "dispatched", "answer_count": 0}]
    assert [r["run_id"] for r in _activity()["runs"]] == ["aiv_resp"]
    assert world["asked_projects"] == [PROJECT]


def test_flows_name_every_flow_with_a_live_ai_of_any_kind(world):
    # F57-3 (Q-9): the bell's progress mark for a viewer who has not opened the Flow — the card AI (no claim) counts too
    world["live"].append({"run_id": "aiv_x", "group_id": "proj_f57.none.0002", "project_id": PROJECT,
                          "doc_ref": "d", "status": "running", "mode": "single"})
    world["live"].append({"run_id": "aiv_other", "group_id": "other.none.0001", "project_id": "other",
                          "doc_ref": "d", "status": "running", "mode": "single"})
    assert _activity()["flows"] == [{"group_id": FLOW, "ai_runs": 2}, {"group_id": "proj_f57.none.0002", "ai_runs": 1}]
    world["live"].clear()
    assert _activity() == {"ok": True, "runs": [], "flows": []}


def test_a_responder_without_a_card_is_still_listed(world):
    world["graph_run"] = None                             # a Flow with no Graph run (legacy)
    [row] = _activity()["runs"]
    assert row["node_key"] is None and row["card_name"] is None


def test_one_unreadable_run_leaves_only_that_run_out(world):
    world["live"].insert(0, {"run_id": "aiv_bad", "group_id": FLOW, "project_id": PROJECT, "doc_ref": "d",
                             "status": "running", "mode": "single"})
    world["claims"]["aiv_bad"] = RuntimeError("db down")
    assert [r["run_id"] for r in _activity()["runs"]] == ["aiv_resp"]


# ── the route: every viewer of the project, nobody else ──────────────────────────────────────────────────────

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
    response = routes.get_flow_ai_activity(project, request=None)
    return response.status_code, json.loads(response.body)


def test_route_lists_the_responder_for_a_viewer_who_did_not_start_it(route):
    status, body = _get()
    assert status == 200
    assert [r["card_name"] for r in body["runs"]] == ["작업 B"]


def test_route_refuses_a_person_without_read_permission(route):
    route["readers"].clear()
    assert _get()[0] == 403


def test_route_refuses_an_unknown_or_malformed_project(route):
    assert _get("nope")[0] == 404
    assert _get("Bad Id!")[0] == 422


def test_route_is_classified_in_the_access_inventory():
    from flowgate.account.identity.auth.access_boundary import INVENTORY
    assert INVENTORY["GET /api/v1/ai-invoke/flow-activity"] == "authenticated"
