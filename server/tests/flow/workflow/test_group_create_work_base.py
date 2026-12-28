"""Creating a Flow with a ``work_base_ref`` (``POST /api/v1/groups``): the refusals of the branch, the checkout and the
parent Flow, and the work base a Flow gets when none is named. The Flow's work base is fixed at creation."""
from flowgate.delivery.gate.merge import review
from flowgate.workspace.project.repository import groups
from testkit import seed
from testkit.seed import flow_workflow


def create(client, project, **fields):
    return client.post("/api/v1/groups", json={"project_id": project["project_id"], "title": "Made by the test", **fields})


def test_create_without_a_work_base_pins_the_project_base(client, project, checkout):
    response = create(client, project)

    assert response.status_code == 201, response.text
    assert (response.json()["work_base_ref"], response.json()["effective_work_base_ref"]) == ("main", "main")


def test_create_under_an_existing_flow_stores_that_flow_as_its_parent(client, project, git_flow):
    response = create(client, project, parent_id=git_flow["group_id"])

    assert response.status_code == 201, response.text
    assert groups.get_by_id(response.json()["group_id"])["parent_id"] == git_flow["group_id"]


def test_create_under_a_parent_that_does_not_exist_is_refused(client, project, checkout):
    response = create(client, project, parent_id=f"{project['project_id']}.none.9999")

    assert response.status_code == 400, response.text
    assert "Parent group not found" in response.json()["detail"]


def test_create_with_a_work_base_in_a_project_without_git_is_invalid_state(client, project):
    response = create(client, project, work_base_ref="main")

    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "invalid_state"


def test_create_with_a_branch_the_repository_lacks_is_group_work_base_not_found(client, project, checkout):
    response = create(client, project, work_base_ref="nowhere")

    assert response.status_code == 404, response.text
    assert response.json()["detail"]["code"] == "group_work_base_not_found"
    assert response.json()["detail"]["details"] == {"work_base_ref": "nowhere"}


def test_create_with_head_as_the_work_base_is_group_work_base_invalid(client, project, checkout):
    response = create(client, project, work_base_ref="HEAD")

    assert response.status_code == 422, response.text
    assert response.json()["detail"]["code"] == "group_work_base_invalid"


def test_create_with_a_remote_only_branch_is_group_work_base_remote_only(client, project, checkout):
    response = create(client, project, work_base_ref="remote-only")

    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "group_work_base_remote_only"


def test_create_with_a_work_base_while_the_base_checkout_is_gone_is_checkout_unavailable(client, project, checkout):
    flow_workflow.remove_checkout(checkout)

    response = create(client, project, work_base_ref="main")

    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "group_work_base_checkout_unavailable"


def test_create_without_a_work_base_while_the_base_checkout_is_gone_pins_the_project_base(client, project, checkout):
    flow_workflow.remove_checkout(checkout)

    response = create(client, project)

    assert response.status_code == 201, response.text
    assert (response.json()["work_base_ref"], response.json()["effective_work_base_ref"]) == ("main", "main")


def test_create_with_the_worktree_branch_of_another_flow_is_group_work_base_internal(client, project, checkout):
    other = seed.flows.create_flow(project)
    flow_workflow.start_worktree(project, other, checkout)
    branch = review.worktree_branch_name(project["project_id"], other.get("module") or "none", other["group_id"])

    response = create(client, project, work_base_ref=branch)

    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "group_work_base_internal"
    assert response.json()["detail"]["details"] == {"connected_group_id": other["group_id"]}
