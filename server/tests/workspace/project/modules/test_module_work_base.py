"""The work base branch a Group (module) stores: saving, changing, clearing and reading it back."""
import pytest

from testkit import seed
from testkit.seed import flow_workflow

BRANCH = "feature/v0.2.0"


@pytest.fixture
def checkout(project, storage_root, git_remote):
    """The base checkout of ``project`` with Git enabled (local branches: main, feature/v0.2.0; remote-only)."""
    return flow_workflow.connect_git(project, git_remote("feature-branch"))


def create_module(client, project, name="rel", **fields):
    return client.post(f"/api/v1/projects/{project['project_id']}/modules", json={"name": name, **fields})


def patch_module(client, project, name="rel", **fields):
    return client.patch(f"/api/v1/projects/{project['project_id']}/modules/{name}", json=fields)


def read_back(client, project, name="rel"):
    """``(GET /modules, tree Group node)`` work base of the Group ``name``."""
    pid = project["project_id"]
    items = client.get("/api/v1/modules", params={"project_id": pid}).json()["items"]
    nodes = client.get(f"/api/v1/projects/{pid}/groups/tree", params={"force": "true"}).json()["data"]["nodes"]
    [item] = [found for found in items if found["name"] == name]
    [node] = [found for found in nodes if found["id"] == f"module:{pid}:{name}"]
    return item["work_base_ref"], node["work_base_ref"]


def test_create_stores_the_given_work_base_and_every_read_returns_it(client, project, checkout):
    response = create_module(client, project, work_base_ref=BRANCH)

    assert response.status_code == 201, response.text
    assert response.json()["work_base_ref"] == BRANCH
    assert read_back(client, project) == (BRANCH, BRANCH)


@pytest.mark.parametrize("fields", [{}, {"work_base_ref": None}], ids=["omitted", "null"])
def test_create_without_a_work_base_leaves_it_not_set(client, project, checkout, fields):
    response = create_module(client, project, **fields)

    assert response.status_code == 201, response.text
    assert response.json()["work_base_ref"] is None
    assert read_back(client, project) == (None, None)


def test_patch_sets_keeps_changes_and_clears_the_work_base(client, project, checkout):
    create_module(client, project)

    for fields, stored in (({"work_base_ref": BRANCH}, BRANCH), ({"title": "Release"}, BRANCH),
                           ({"work_base_ref": "main"}, "main"), ({"work_base_ref": None}, None),
                           ({"title": "Later"}, None)):
        response = patch_module(client, project, **fields)

        assert response.status_code == 200, response.text
        assert response.json()["work_base_ref"] == stored, fields
        assert read_back(client, project) == (stored, stored), fields


@pytest.mark.parametrize("value, status, code", [
    ("nowhere", 404, "group_work_base_not_found"), ("remote-only", 409, "group_work_base_remote_only"),
    ("HEAD", 422, "group_work_base_invalid"), ("", 422, "group_work_base_invalid")])
def test_an_unusable_branch_is_refused_and_nothing_is_saved(client, project, checkout, value, status, code):
    create_module(client, project, work_base_ref="main", title="Before")

    patched = patch_module(client, project, title="After", work_base_ref=value)
    created = create_module(client, project, name="other", work_base_ref=value)

    for response in (patched, created):
        assert (response.status_code, response.json()["code"]) == (status, code), response.text
    items = client.get("/api/v1/modules", params={"project_id": project["project_id"]}).json()["items"]
    assert [(item["name"], item["title"], item["work_base_ref"]) for item in items[1:]] == [("rel", "Before", "main")]


@pytest.mark.parametrize("value", [BRANCH, None])
def test_patch_of_a_group_known_only_from_its_flows_makes_its_row(client, project, checkout, value):
    seed.flows.create_flow(project, module="legacy")

    response = patch_module(client, project, name="legacy", work_base_ref=value)

    assert response.status_code == 200, response.text
    assert read_back(client, project, name="legacy") == (value, value)


def test_renaming_the_identifier_keeps_the_work_base(client, project, checkout):
    create_module(client, project, work_base_ref=BRANCH)
    seed.flows.create_flow(project, module="rel")

    moved = client.patch(f"/api/v1/projects/{project['project_id']}/modules/rel", json={"name": "fresh"})

    assert moved.status_code == 200, moved.text
    assert moved.json()["work_base_ref"] == BRANCH
    assert read_back(client, project, name="fresh") == (BRANCH, BRANCH)
