"""System-wide teams and the teams added to a workspace."""
import pytest


def test_create_adds_the_team_and_a_preview_does_not(client, change):
    previewed = client.post("/api/v1/teams", params={"preview": "true"}, json={"name": "Preview Team"})
    created = change(client, "POST", "/api/v1/teams", {"name": "  Real Team "})

    listed = client.get("/api/v1/teams").json()
    assert previewed.status_code == 201
    assert created["name"] == "Real Team" and created["is_active"] is True
    assert [row["name"] for row in listed["teams"]] == ["Real Team"]
    assert listed["can_manage"] is True


def test_create_with_the_previewed_revision_returns_the_next_revision(client, revision_of):
    revision = revision_of(client, "POST", "/api/v1/teams", {"name": "Revised"})

    response = client.post("/api/v1/teams", params={"revision": revision}, json={"name": "Revised"})

    assert response.status_code == 201
    assert response.json()["revision"] == revision + 1


def test_create_without_a_revision_is_a_conflict(client):
    response = client.post("/api/v1/teams", json={"name": "No Revision"})

    assert response.status_code == 409
    assert response.json() == {"detail": {"code": "revision_conflict"}}


def test_create_with_a_taken_name_is_a_conflict_whatever_the_case(client, team):
    response = client.post("/api/v1/teams", params={"preview": "true"}, json={"name": team["name"].upper()})

    assert response.status_code == 409
    assert response.json() == {"detail": {"code": "team_name_exists"}}
    assert [row["name"] for row in client.get("/api/v1/teams").json()["teams"]] == [team["name"]]


def test_create_with_a_blank_name_is_refused(client):
    response = client.post("/api/v1/teams", params={"preview": "true"}, json={"name": "   "})

    assert response.status_code == 422
    assert response.json() == {"detail": {"code": "name_required"}}
    assert client.get("/api/v1/teams").json()["teams"] == []


@pytest.mark.parametrize("body", [{}, {"name": ""}, {"name": "x" * 121}], ids=["missing", "empty", "too-long"])
def test_create_with_an_invalid_name_is_a_validation_error(client, body):
    response = client.post("/api/v1/teams", json=body)

    assert response.status_code == 422


def test_create_is_for_system_administrators_only(client, user_client):
    response = user_client.post("/api/v1/teams", params={"preview": "true"}, json={"name": "Sneaky"})

    assert response.status_code == 403
    assert response.json() == {"detail": {"code": "forbidden"}}
    assert client.get("/api/v1/teams").json()["teams"] == []


def test_team_reads_need_a_session_and_a_right_to_manage_members(anon_client, user_client, team):
    anonymous = anon_client.get("/api/v1/teams")
    refused = user_client.get(f"/api/v1/teams/{team['team_id']}")
    refused_list = user_client.get("/api/v1/teams")

    assert anonymous.status_code == 401
    assert refused.status_code == 403 and refused_list.status_code == 403


def test_detail_shows_members_workspaces_and_project_roles(client, linked_team, change, user, workspace_id, member):
    change(client, "PUT", f"/api/v1/teams/{linked_team['team_id']}/members/{member['user_id']}")

    response = client.get(f"/api/v1/teams/{linked_team['team_id']}")

    body = response.json()
    assert response.status_code == 200
    assert [row["user_id"] for row in body["members"]] == [member["user_id"]]
    assert [(row["workspace_id"], row["role"]) for row in body["workspaces"]] == [(workspace_id, "member")]
    assert body["project_roles"] == [] and body["can_manage"] is True


def test_detail_of_an_unknown_team_is_not_found(client):
    response = client.get("/api/v1/teams/no-such-team")

    assert response.status_code == 404
    assert response.json() == {"detail": {"code": "team_not_found"}}


def test_a_workspace_manager_who_is_not_a_system_administrator_may_read_teams(api_client, team, workspace_id, user, change, client):
    change(client, "POST", f"/api/v1/workspaces/{workspace_id}/members", {"user_id": user["user_id"], "role": "admin"})

    response = api_client(user).get("/api/v1/teams")

    assert response.status_code == 200
    assert response.json()["can_manage"] is False


def test_rename_changes_the_name_and_refuses_a_name_in_use(client, team, change):
    other = change(client, "POST", "/api/v1/teams", {"name": "Other Team"})
    renamed = change(client, "PATCH", f"/api/v1/teams/{team['team_id']}", {"name": "Renamed Team"})

    clash = client.patch(f"/api/v1/teams/{other['team_id']}", params={"preview": "true"}, json={"name": "renamed team"})

    assert renamed["name"] == "Renamed Team"
    assert clash.status_code == 409 and clash.json() == {"detail": {"code": "team_name_exists"}}


def test_rename_applies_with_the_previewed_revision(client, team, revision_of):
    revision = revision_of(client, "PATCH", f"/api/v1/teams/{team['team_id']}", {"name": "Applied"})

    response = client.patch(f"/api/v1/teams/{team['team_id']}", params={"revision": revision}, json={"name": "Applied"})

    assert response.status_code == 200
    assert response.json()["result"]["name"] == "Applied"


def test_rename_of_an_unknown_team_is_not_found(client):
    response = client.patch("/api/v1/teams/no-such-team", params={"preview": "true"}, json={"name": "Whatever"})

    assert response.status_code == 404
    assert response.json() == {"detail": {"code": "team_not_found"}}


def test_rename_without_a_name_is_a_validation_error(client, team):
    response = client.patch(f"/api/v1/teams/{team['team_id']}", json={})

    assert response.status_code == 422


def test_rename_is_for_system_administrators_only(user_client, team):
    response = user_client.patch(f"/api/v1/teams/{team['team_id']}", params={"preview": "true"}, json={"name": "Sneaky"})

    assert response.status_code == 403


def test_disable_and_enable_switch_the_team(client, team, revision_of):
    off_revision = revision_of(client, "POST", f"/api/v1/teams/{team['team_id']}/disable")
    off = client.post(f"/api/v1/teams/{team['team_id']}/disable", params={"revision": off_revision})
    on_revision = revision_of(client, "POST", f"/api/v1/teams/{team['team_id']}/enable")
    on = client.post(f"/api/v1/teams/{team['team_id']}/enable", params={"revision": on_revision})

    assert off.status_code == 200 and off.json()["result"]["is_active"] is False
    assert on.status_code == 200 and on.json()["result"]["is_active"] is True


@pytest.mark.parametrize("action", ["disable", "enable"])
def test_disable_and_enable_of_an_unknown_team_are_not_found(client, action):
    response = client.post(f"/api/v1/teams/no-such-team/{action}", params={"preview": "true"})

    assert response.status_code == 404
    assert response.json() == {"detail": {"code": "team_not_found"}}


def test_disable_and_enable_are_for_system_administrators_only(user_client, team):
    off = user_client.post(f"/api/v1/teams/{team['team_id']}/disable", params={"preview": "true"})
    on = user_client.post(f"/api/v1/teams/{team['team_id']}/enable", params={"preview": "true"})

    assert (off.status_code, on.status_code) == (403, 403)


def test_a_person_is_added_to_and_removed_from_a_team(client, team, user, revision_of):
    path = f"/api/v1/teams/{team['team_id']}/members/{user['user_id']}"
    add_revision = revision_of(client, "PUT", path)
    added = client.put(f"/api/v1/teams/{team['team_id']}/members/{user['user_id']}", params={"revision": add_revision})
    remove_revision = revision_of(client, "DELETE", path)
    removed = client.delete(f"/api/v1/teams/{team['team_id']}/members/{user['user_id']}", params={"revision": remove_revision})

    assert added.status_code == 200 and added.json()["result"] == {"team_id": team["team_id"], "user_id": user["user_id"], "member": True}
    assert removed.status_code == 200 and removed.json()["result"]["member"] is False


def test_removing_someone_who_is_not_a_member_changes_nothing(client, team, user):
    response = client.delete(f"/api/v1/teams/{team['team_id']}/members/{user['user_id']}", params={"preview": "true"})

    assert response.status_code == 200
    assert response.json()["impact"] == []


def test_adding_to_a_disabled_team_is_refused(client, team, user, change):
    change(client, "POST", f"/api/v1/teams/{team['team_id']}/disable")

    response = client.put(f"/api/v1/teams/{team['team_id']}/members/{user['user_id']}", params={"preview": "true"})

    assert response.status_code == 409
    assert response.json() == {"detail": {"code": "team_disabled"}}


def test_adding_an_unknown_or_disabled_user_is_refused(client, team, user):
    client.patch(f"/api/v1/users/{user['user_id']}", json={"is_active": 0})

    unknown = client.put(f"/api/v1/teams/{team['team_id']}/members/no-such-user", params={"preview": "true"})
    disabled = client.put(f"/api/v1/teams/{team['team_id']}/members/{user['user_id']}", params={"preview": "true"})

    assert unknown.status_code == 404 and unknown.json() == {"detail": {"code": "user_not_found"}}
    assert disabled.status_code == 422 and disabled.json() == {"detail": {"code": "user_inactive"}}


def test_team_membership_changes_are_for_system_administrators_only(user_client, team, user):
    added = user_client.put(f"/api/v1/teams/{team['team_id']}/members/{user['user_id']}", params={"preview": "true"})
    removed = user_client.delete(f"/api/v1/teams/{team['team_id']}/members/{user['user_id']}", params={"preview": "true"})

    assert (added.status_code, removed.status_code) == (403, 403)


def test_a_team_member_is_a_workspace_member_through_the_team_until_removed(client, linked_team, change, user, workspace_id):
    path = f"/api/v1/teams/{linked_team['team_id']}/members/{user['user_id']}"
    change(client, "PUT", path)

    detail = client.get(f"/api/v1/workspaces/{workspace_id}").json()
    change(client, "DELETE", path)
    after = client.get(f"/api/v1/workspaces/{workspace_id}").json()

    row = next(member for member in detail["members"] if member["user_id"] == user["user_id"])
    assert row["direct_role"] is None and row["role"] == "member"
    assert user["user_id"] not in [member["user_id"] for member in after["members"]]


@pytest.mark.parametrize("steps,active", [
    (("disable",), False),
    (("enable",), True),
    (("disable", "enable"), True),
    (("disable", "disable"), False),
    (("enable", "enable"), True),
    (("disable", "enable", "disable"), False),
], ids=lambda value: "-".join(value) if isinstance(value, tuple) else str(value))
def test_team_state_transitions(client, team, change, steps, active):
    for step in steps:
        result = change(client, "POST", f"/api/v1/teams/{team['team_id']}/{step}")

    listed = {row["team_id"]: row for row in client.get("/api/v1/teams").json()["teams"]}
    assert result["is_active"] is active
    assert listed[team["team_id"]]["is_active"] is active


@pytest.mark.parametrize("steps,member", [
    (("add",), True),
    (("add", "add"), True),
    (("add", "remove"), False),
    (("add", "remove", "add"), True),
    (("remove",), False),
], ids=lambda value: "-".join(value) if isinstance(value, tuple) else str(value))
def test_team_membership_transitions(client, team, user, change, steps, member):
    path = f"/api/v1/teams/{team['team_id']}/members/{user['user_id']}"
    for step in steps:
        change(client, "PUT" if step == "add" else "DELETE", path)

    members = client.get(f"/api/v1/teams/{team['team_id']}").json()["members"]

    assert [row["user_id"] for row in members] == ([user["user_id"]] if member else [])


def test_a_disabled_team_keeps_its_members_and_roles_and_gives_them_back_on_enable(client, user_client, project, linked_team, user, change):
    tid, pid = linked_team["team_id"], project["project_id"]
    change(client, "PUT", f"/api/v1/teams/{tid}/members/{user['user_id']}")
    change(client, "PUT", f"/rbac/projects/{pid}/team-roles/{tid}", {"role_id": "role_admin"})
    mine = f"/rbac/projects/{pid}/my-permissions"

    allowed = user_client.get(mine)
    change(client, "POST", f"/api/v1/teams/{tid}/disable")
    kept = client.get(f"/api/v1/teams/{tid}").json()
    blocked = user_client.get(mine)
    change(client, "POST", f"/api/v1/teams/{tid}/enable")
    restored = user_client.get(mine)

    assert allowed.status_code == 200 and "project.member.manage" in allowed.json()["permissions"]
    assert [row["user_id"] for row in kept["members"]] == [user["user_id"]]
    assert [(row["project_id"], row["role_id"]) for row in kept["project_roles"]] == [(pid, "role_admin")]
    assert "project.member.manage" not in blocked.json().get("permissions", [])
    assert restored.status_code == 200 and "project.member.manage" in restored.json()["permissions"]
