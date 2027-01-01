"""Creating a Flow with a ``work_base_ref`` (``POST /api/v1/groups``): the refusals of the branch, the checkout and the
parent Flow, and the work base a Flow gets when none is named (its Group's base, else the project base). The Flow's work
base is fixed at creation."""
import pytest

from flowgate.delivery.gate.merge import review
from flowgate.flow.workflow.pipeline import group_service
from flowgate.infra.git import config as git_config
from flowgate.infra.git.credentials import GitServiceError
from flowgate.workspace.document.workflow import process
from flowgate.workspace.project.numbering import service as numbering
from flowgate.workspace.project.repository import groups
from testkit import git, seed
from testkit.seed import flow_workflow

BRANCH = "feature/v0.2.0"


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


def add_module(client, project, name, **fields):
    response = client.post(f"/api/v1/projects/{project['project_id']}/modules", json={"name": name, **fields})
    assert response.status_code == 201, response.text


def by_route(client, project, module, **fields):
    """``(work base, error code)`` of a Flow made by ``POST /api/v1/groups``."""
    response = create(client, project, module=module, **fields)
    if response.status_code != 201:
        return None, response.json()["detail"]["code"]
    return groups.get_by_id(response.json()["group_id"])["work_base_ref"], None


def by_root_document(client, project, module, **fields):
    """The same for a Flow made with its requirement (``create_workflow_root``)."""
    result = process.create_workflow_root(project=project["project_id"], module=module, title="Made by the test",
                                          slug="", priority="medium", body="", **fields)
    if result["status"] != "success":
        return None, result["errors"][0]["code"]
    return groups.get_by_id(result["group_id"])["work_base_ref"], None


def by_pipeline(client, project, module, **fields):
    """The same for a Flow made by the workflow pipeline's group service."""
    pid = project["project_id"]
    group_id = f"{pid}.{module}.{numbering.reserve_group(pid, module)}"
    try:
        row = group_service.create_group(project_id=pid, module=module, title="Made by the test", actor_user_id="admin",
                                         user_permissions={"project.group.manage"}, group_id=group_id, **fields)
    except GitServiceError as exc:
        return None, exc.code
    return row["work_base_ref"], None


CREATORS = pytest.mark.parametrize("make", [by_route, by_root_document, by_pipeline])


@CREATORS
def test_a_new_flow_takes_its_groups_base_else_the_project_base(client, project, checkout, make):
    add_module(client, project, "rel", work_base_ref=BRANCH)
    add_module(client, project, "plain")

    assert make(client, project, "rel") == (BRANCH, None)
    assert make(client, project, "plain") == ("main", None)
    assert make(client, project, "rel", work_base_ref="main") == ("main", None)


def test_changing_the_groups_base_leaves_existing_flows_and_applies_to_later_ones(client, project, checkout):
    add_module(client, project, "rel")
    url = f"/api/v1/projects/{project['project_id']}/modules/rel"
    made = []

    for value, expected in ((None, "main"), (BRANCH, BRANCH), (None, "main")):
        assert client.patch(url, json={"work_base_ref": value}).status_code == 200
        response = create(client, project, module="rel")
        assert response.status_code == 201, response.text
        made.append((response.json()["group_id"], expected))
        assert [groups.get_by_id(flow_id)["work_base_ref"] for flow_id, _ in made] == [ref for _, ref in made]


@CREATORS
def test_a_groups_base_that_is_gone_is_reported_and_no_flow_is_made(client, project, checkout, make):
    add_module(client, project, "rel", work_base_ref=BRANCH)
    git.run(["branch", "-m", BRANCH, "renamed-away"], checkout)  # the checkout is on it, so it cannot be deleted
    git.run(["update-ref", "-d", f"refs/remotes/origin/{BRANCH}"], checkout)  # else it is "remote only", not gone

    assert make(client, project, "rel") == (None, "group_work_base_not_found")
    assert not [row for row in groups.get_all_groups()
                if (row["project_id"], row["module"]) == (project["project_id"], "rel")]


def test_a_groups_base_is_not_used_once_the_project_has_git_off(client, project, checkout):
    add_module(client, project, "rel", work_base_ref=BRANCH)
    stored = review.db_git.get_config(project["project_id"])
    git_config.save_config(project["project_id"], {
        "repo_url": stored["repo_url"], "provider": "generic", "base_branch": "main", "enabled": False})

    assert by_route(client, project, "rel") == (None, None)
