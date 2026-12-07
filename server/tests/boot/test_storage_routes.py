"""POST /api/v1/storage/folder and /api/v1/storage/file: the console file explorer's "new folder / new file"."""
import pytest

from testkit import seed

FOLDER = "/api/v1/storage/folder"
FILE = "/api/v1/storage/file"


@pytest.fixture(autouse=True)
def _storage(storage_root):
    """Every request writes below this test's storage root."""


@pytest.fixture
def request_body(project):
    """``request_body(**fields)``: a create request for ``project``; ``fields`` replace the defaults."""
    def make(**fields):
        body = {"project_id": project["project_id"], "parent_path": "", "name": "notes"}
        body.update(fields)
        return body
    return make


@pytest.fixture
def flow(project):
    """A Flow of the project; it has no worktree yet."""
    return seed.flows.create_flow(project)


@pytest.fixture
def foreign_flow(admin_user):
    """A Flow of another project."""
    return seed.flows.create_flow(seed.projects.create_project(admin_user))


# ââ folder âââââââââââââââââââââââââââââââââââââââââââââââââââââââââ

def test_folder_is_created_for_an_administrator(client, request_body):
    response = client.post("/api/v1/storage/folder", json=request_body())

    assert response.status_code == 200
    assert response.json() == {"status": "success"}


def test_folder_is_created_for_a_member_who_may_change_documents(api_client, developer, request_body):
    response = api_client(developer).post("/api/v1/storage/folder", json=request_body(name="by-member"))

    assert response.status_code == 200
    assert response.json() == {"status": "success"}


def test_folder_is_created_below_a_parent_path(client, request_body):
    parent = client.post("/api/v1/storage/folder", json=request_body(name="parent"))
    child = client.post("/api/v1/storage/folder", json=request_body(parent_path="parent", name="child"))

    assert parent.status_code == child.status_code == 200
    assert child.json() == {"status": "success"}


def test_folder_request_of_a_viewer_is_refused(api_client, viewer, request_body):
    response = api_client(viewer).post("/api/v1/storage/folder", json=request_body())

    assert response.status_code == 403


def test_folder_request_of_a_user_outside_the_project_is_refused(api_client, outsider, request_body):
    response = api_client(outsider).post("/api/v1/storage/folder", json=request_body())

    assert response.status_code == 403


def test_folder_request_of_a_user_who_names_no_project_is_refused(api_client, outsider):
    response = api_client(outsider).post("/api/v1/storage/folder", json={"parent_path": "", "name": "x"})

    assert response.status_code == 403


def test_folder_request_without_a_login_is_refused(api_client, request_body):
    response = api_client().post("/api/v1/storage/folder", json=request_body())

    assert response.status_code in (401, 403)


@pytest.mark.parametrize("fields,message", [
    ({"name": "   "}, "Enter a name."),
    ({"name": "a/b"}, "The name contains invalid characters."),
    ({"name": "what?"}, "The name contains invalid characters."),
    ({"parent_path": "../outside"}, "The parent path is invalid."),
    ({"parent_path": "a/../../outside"}, "The parent path is invalid."),
])
def test_folder_with_a_bad_value_is_400_with_the_reason(client, request_body, fields, message):
    response = client.post("/api/v1/storage/folder", json=request_body(**fields))

    assert response.status_code == 400
    assert response.json() == {"status": "error", "message": message}


def test_folder_that_exists_is_not_created_twice(client, request_body):
    first = client.post("/api/v1/storage/folder", json=request_body(name="once"))
    again = client.post("/api/v1/storage/folder", json=request_body(name="once"))

    assert first.status_code == 200
    assert again.status_code == 400
    assert again.json()["message"] == "An item with the same name already exists."


def test_folder_in_a_flow_without_a_worktree_is_400(client, request_body, flow):
    response = client.post("/api/v1/storage/folder", json=request_body(group_id=flow["group_id"]))

    assert response.status_code == 400
    assert response.json()["message"].startswith("Group worktree is unavailable")


def test_folder_pairing_the_project_with_a_flow_of_another_project_is_refused(
        api_client, developer, request_body, foreign_flow):
    response = api_client(developer).post("/api/v1/storage/folder", json=request_body(group_id=foreign_flow["group_id"]))

    assert response.status_code == 403


def test_folder_pairing_the_project_with_a_flow_of_another_project_is_refused_for_an_administrator_too(
        client, request_body, foreign_flow):
    response = client.post("/api/v1/storage/folder", json=request_body(group_id=foreign_flow["group_id"]))

    assert response.status_code == 403


def test_folder_in_an_unknown_project_is_404(client, request_body):
    response = client.post("/api/v1/storage/folder", json=request_body(project_id="no-such-project"))

    assert response.status_code == 404


# ââ file âââââââââââââââââââââââââââââââââââââââââââââââââââââââââââ

def test_file_is_created_for_an_administrator(client, request_body):
    response = client.post("/api/v1/storage/file", json=request_body(name="readme.md"))

    assert response.status_code == 200
    assert response.json() == {"status": "success"}


def test_file_is_created_for_a_member_who_may_change_documents(api_client, developer, request_body):
    response = api_client(developer).post("/api/v1/storage/file", json=request_body(name="by-member.txt"))

    assert response.status_code == 200
    assert response.json() == {"status": "success"}


def test_file_is_created_below_a_parent_path_that_does_not_exist_yet(client, request_body):
    response = client.post("/api/v1/storage/file", json=request_body(parent_path="docs/deep", name="a.txt"))

    assert response.status_code == 200
    assert response.json() == {"status": "success"}


def test_file_request_of_a_viewer_is_refused(api_client, viewer, request_body):
    response = api_client(viewer).post("/api/v1/storage/file", json=request_body())

    assert response.status_code == 403


def test_file_request_of_a_user_outside_the_project_is_refused(api_client, outsider, request_body):
    response = api_client(outsider).post("/api/v1/storage/file", json=request_body())

    assert response.status_code == 403


def test_file_request_without_a_login_is_refused(api_client, request_body):
    response = api_client().post("/api/v1/storage/file", json=request_body())

    assert response.status_code in (401, 403)


@pytest.mark.parametrize("fields,message", [
    ({"name": ""}, "Enter a name."),
    ({"name": "a\\b"}, "The name contains invalid characters."),
    ({"name": "x|y"}, "The name contains invalid characters."),
    ({"parent_path": "../outside"}, "The parent path is invalid."),
])
def test_file_with_a_bad_value_is_400_with_the_reason(client, request_body, fields, message):
    response = client.post("/api/v1/storage/file", json=request_body(**fields))

    assert response.status_code == 400
    assert response.json() == {"status": "error", "message": message}


def test_file_in_an_unknown_project_is_404(client, request_body):
    response = client.post("/api/v1/storage/file", json=request_body(project_id="no-such-project"))

    assert response.status_code == 404


def test_file_that_exists_is_not_created_twice(client, request_body):
    first = client.post("/api/v1/storage/file", json=request_body(name="once.txt"))
    again = client.post("/api/v1/storage/file", json=request_body(name="once.txt"))

    assert first.status_code == 200
    assert again.status_code == 400
    assert again.json()["message"] == "An item with the same name already exists."


def test_file_in_a_flow_without_a_worktree_is_400(client, request_body, flow):
    response = client.post("/api/v1/storage/file", json=request_body(group_id=flow["group_id"]))

    assert response.status_code == 400
    assert response.json()["message"].startswith("Group worktree is unavailable")


def test_file_pairing_the_project_with_a_flow_of_another_project_is_refused(
        api_client, developer, request_body, foreign_flow):
    response = api_client(developer).post("/api/v1/storage/file", json=request_body(group_id=foreign_flow["group_id"]))

    assert response.status_code == 403
