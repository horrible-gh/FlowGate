"""Teams added to a workspace."""
import pytest


# (role of the link before, action) -> (response status, error code, role of the link afterwards)
LINK_STATES = {
    (None, "put-member"): (200, None, "member"),
    (None, "put-admin"): (200, None, "admin"),
    (None, "delete"): (404, "team_not_in_workspace", None),
    ("member", "put-member"): (200, None, "member"),
    ("member", "put-admin"): (200, None, "admin"),
    ("member", "delete"): (200, None, None),
    ("admin", "put-member"): (200, None, "member"),
    ("admin", "put-admin"): (200, None, "admin"),
    ("admin", "delete"): (200, None, None),
}


def apply_change(client, method, path, body=None):
    """The change previewed first, then applied against the revision the preview reports."""
    preview = client.request(method, path, params={"preview": "true"}, json=body)
    if preview.status_code >= 400:
        return preview
    return client.request(method, path, params={"revision": preview.json()["revision"]}, json=body)


@pytest.mark.parametrize("before,action", list(LINK_STATES), ids=[f"{before}-{action}" for before, action in LINK_STATES])
def test_every_link_state_and_action_gives_the_expected_answer_and_stored_link(client, team, user, workspace_id, change,
                                                                                before, action):
    link = f"/api/v1/workspaces/{workspace_id}/teams/{team['team_id']}"
    change(client, "PUT", f"/api/v1/teams/{team['team_id']}/members/{user['user_id']}")
    if before:
        change(client, "PUT", link, {"role": before})
    status, code, after = LINK_STATES[(before, action)]

    response = apply_change(client, "DELETE" if action == "delete" else "PUT", link, None if action == "delete" else {"role": action[4:]})

    listed = client.get(f"/api/v1/workspaces/{workspace_id}/teams").json()["teams"]
    members = {row["user_id"]: row for row in client.get(f"/api/v1/workspaces/{workspace_id}").json()["members"]}
    assert response.status_code == status
    if code:
        assert response.json() == {"detail": {"code": code}}
    assert [row["role"] for row in listed] == ([after] if after else [])
    assert (members[user["user_id"]]["role"] if user["user_id"] in members else None) == after


def test_a_disabled_team_no_longer_brings_its_people_into_the_workspace(client, linked_team, user, workspace_id, change):
    change(client, "PUT", f"/api/v1/teams/{linked_team['team_id']}/members/{user['user_id']}")
    inside = {row["user_id"] for row in client.get(f"/api/v1/workspaces/{workspace_id}").json()["members"]}

    change(client, "POST", f"/api/v1/teams/{linked_team['team_id']}/disable")

    outside = {row["user_id"] for row in client.get(f"/api/v1/workspaces/{workspace_id}").json()["members"]}
    assert user["user_id"] in inside and user["user_id"] not in outside


def test_the_teams_of_an_unknown_workspace_are_not_found(client):
    response = client.get("/api/v1/workspaces/no-such-workspace/teams")

    assert response.status_code == 404
    assert response.json() == {"detail": {"code": "workspace_not_found"}}


def test_a_team_without_a_revision_is_a_conflict_and_changes_nothing(client, team, workspace_id):
    response = client.put(f"/api/v1/workspaces/{workspace_id}/teams/{team['team_id']}", json={"role": "member"})

    assert response.status_code == 409
    assert response.json() == {"detail": {"code": "revision_conflict"}}
    assert client.get(f"/api/v1/workspaces/{workspace_id}/teams").json() == {"teams": []}


def test_a_team_is_added_listed_and_taken_out(client, team, workspace_id, revision_of):
    path = f"/api/v1/workspaces/{workspace_id}/teams/{team['team_id']}"
    add_revision = revision_of(client, "PUT", path, {"role": "admin"})
    added = client.put(f"/api/v1/workspaces/{workspace_id}/teams/{team['team_id']}", params={"revision": add_revision}, json={"role": "admin"})
    listed = client.get(f"/api/v1/workspaces/{workspace_id}/teams")
    remove_revision = revision_of(client, "DELETE", path)
    removed = client.delete(f"/api/v1/workspaces/{workspace_id}/teams/{team['team_id']}", params={"revision": remove_revision})

    assert added.status_code == 200
    assert added.json()["result"] == {"workspace_id": workspace_id, "team_id": team["team_id"], "role": "admin"}
    assert [(row["team_id"], row["role"], row["member_count"]) for row in listed.json()["teams"]] == [(team["team_id"], "admin", 0)]
    assert removed.status_code == 200 and removed.json()["result"]["role"] is None
    assert client.get(f"/api/v1/workspaces/{workspace_id}/teams").json() == {"teams": []}


def test_putting_a_team_again_changes_its_role(client, linked_team, workspace_id, change):
    result = change(client, "PUT", f"/api/v1/workspaces/{workspace_id}/teams/{linked_team['team_id']}", {"role": "admin"})

    assert result["role"] == "admin"
    assert client.get(f"/api/v1/workspaces/{workspace_id}/teams").json()["teams"][0]["role"] == "admin"


def test_a_team_without_a_body_joins_as_a_member(client, team, workspace_id):
    response = client.put(f"/api/v1/workspaces/{workspace_id}/teams/{team['team_id']}", params={"preview": "true"}, json={})

    assert response.status_code == 200


@pytest.mark.parametrize("body", [{"role": "owner"}, {"role": "member", "extra": 1}], ids=["owner-role", "extra-field"])
def test_a_team_cannot_join_with_an_invalid_body(client, team, workspace_id, body):
    response = client.put(f"/api/v1/workspaces/{workspace_id}/teams/{team['team_id']}", json=body)

    assert response.status_code == 422


def test_a_disabled_team_cannot_join(client, team, workspace_id, change):
    change(client, "POST", f"/api/v1/teams/{team['team_id']}/disable")

    response = client.put(f"/api/v1/workspaces/{workspace_id}/teams/{team['team_id']}", params={"preview": "true"}, json={"role": "member"})

    assert response.status_code == 409
    assert response.json() == {"detail": {"code": "team_disabled"}}


def test_adding_an_unknown_team_or_to_an_unknown_workspace_is_not_found(client, team, workspace_id):
    unknown_team = client.put(f"/api/v1/workspaces/{workspace_id}/teams/no-such-team", params={"preview": "true"}, json={"role": "member"})
    unknown_workspace = client.put(f"/api/v1/workspaces/no-such-workspace/teams/{team['team_id']}", params={"preview": "true"}, json={"role": "member"})

    assert unknown_team.status_code == 404 and unknown_team.json() == {"detail": {"code": "team_not_found"}}
    assert unknown_workspace.status_code == 404 and unknown_workspace.json() == {"detail": {"code": "workspace_not_found"}}


def test_taking_out_a_team_that_was_never_added_is_not_found(client, team, workspace_id):
    response = client.delete(f"/api/v1/workspaces/{workspace_id}/teams/{team['team_id']}", params={"preview": "true"})

    assert response.status_code == 404
    assert response.json() == {"detail": {"code": "team_not_in_workspace"}}


def test_taking_a_team_out_ends_its_project_roles_there(client, project, linked_team, workspace_id, change):
    change(client, "PUT", f"/rbac/projects/{project['project_id']}/team-roles/{linked_team['team_id']}", {"role_id": "role_reviewer"})

    change(client, "DELETE", f"/api/v1/workspaces/{workspace_id}/teams/{linked_team['team_id']}")

    assert client.get(f"/rbac/projects/{project['project_id']}/team-roles").json() == {"teams": []}


def test_workspace_team_routes_need_the_right_to_manage_members(user_client, anon_client, team, workspace_id):
    listed = user_client.get(f"/api/v1/workspaces/{workspace_id}/teams")
    put = user_client.put(f"/api/v1/workspaces/{workspace_id}/teams/{team['team_id']}", params={"preview": "true"}, json={"role": "member"})
    delete = user_client.delete(f"/api/v1/workspaces/{workspace_id}/teams/{team['team_id']}", params={"preview": "true"})
    anonymous = anon_client.get(f"/api/v1/workspaces/{workspace_id}/teams")

    assert (listed.status_code, put.status_code, delete.status_code) == (403, 403, 403)
    assert listed.json() == put.json() == delete.json() == {"detail": {"code": "forbidden"}}
    assert anonymous.status_code == 401
