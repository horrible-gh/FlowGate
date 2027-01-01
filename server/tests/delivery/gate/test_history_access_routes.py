"""Who may read the commit history of a project, and what a project without a repository answers."""


def test_history_of_an_unconnected_project_is_refused_like_the_branch_list(client, project):
    response = client.get(f"/api/v1/projects/{project['project_id']}/git/history")
    branches = client.get(f"/api/v1/projects/{project['project_id']}/git/branches")

    assert response.status_code == branches.status_code == 409
    assert response.json() == branches.json()


def test_history_refuses_a_user_without_a_project_role(outsider_client, project):
    assert outsider_client.get(f"/api/v1/projects/{project['project_id']}/git/history").status_code == 403
