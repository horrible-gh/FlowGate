"""AI Overview composes Connections, Evaluation, and AI Group authoritative reads.

Evaluation and AI Groups are system-wide now (no per-project policy), so the
overview only reshapes what those services already return.
"""
from flowgate.workspace.project.dashboard import ai_overview_routes as route


def _member(provider_id, available=True):
    return {"member_id": "m_" + provider_id, "provider_id": provider_id,
            "provider_name": provider_id.upper(), "is_available": available,
            "status": "available" if available else "unavailable",
            "role_ids": [], "latest_evaluation": None, "fit_score": None, "created_at": "t"}


def _group(group_id, status, members):
    return {"ai_group_id": group_id, "group_type": "general", "name": group_id.title(),
            "description": None, "enabled": True, "is_default": group_id == "g1",
            "members": members, "roles": [{"role_id": "r1", "name": "Reviewer", "description": None,
                                           "criteria": [], "position": 0, "member_ids": []}],
            "supervisor": None, "runtime_binding": {}, "member_count": len(members),
            "role_count": 1, "status": status, "created_at": "t", "updated_at": "t"}


def test_evaluation_section_is_the_system_summary(monkeypatch):
    summary = {"recent": [], "active_runs": 0, "judge": None, "last_evaluated_at": None}
    monkeypatch.setattr(route.ai_evaluation_service, "summary", lambda: summary)
    assert route._evaluation("project") is summary


def test_groups_section_counts_attention_and_keeps_team_shape(monkeypatch):
    monkeypatch.setattr(route.ai_group_service, "list_groups", lambda: {"items": [
        _group("g1", "ok", [_member("p1")]),
        _group("g2", "attention", [_member("p1"), _member("p2", available=False)]),
        _group("g3", "empty", []),
    ]})
    result = route._groups("project")
    assert result["total"] == 3
    assert result["attention"] == 1
    first = result["items"][0]
    assert first["ai_group_id"] == "g1" and first["is_default"] is True
    assert first["member_count"] == 1 and first["role_count"] == 1
    assert first["roles"] == [{"role_id": "r1", "name": "Reviewer"}]
    assert first["members"] == [{"member_id": "m_p1", "provider_id": "p1", "provider_name": "P1",
                                 "is_available": True, "status": "available"}]
    assert [m["is_available"] for m in result["items"][1]["members"]] == [True, False]


def test_partial_failure_keeps_other_sections(monkeypatch):
    monkeypatch.setattr(route.projects, "get_by_id", lambda project: {"id": project})
    monkeypatch.setattr(route, "_connections", lambda project: {"source": "system", "total": 1,
        "usable": 1, "default_provider_id": "p1", "items": []})
    monkeypatch.setattr(route, "_evaluation", lambda project: (_ for _ in ()).throw(RuntimeError("db")))
    monkeypatch.setattr(route, "_groups", lambda project: {"total": 2, "attention": 0, "items": []})
    result = route.ai_overview("project", user={})
    assert result["connections"]["total"] == 1
    assert result["evaluation"] is None
    assert result["ai_groups"] == {"total": 2, "attention": 0, "items": []}
    assert result["errors"] == [{"section": "evaluation", "code": "overview_section_failed"}]


def test_missing_project_is_whole_request_failure(monkeypatch):
    monkeypatch.setattr(route.projects, "get_by_id", lambda project: None)
    response = route.ai_overview("missing", user={})
    assert response.status_code == 404
