"""Direct source edits of the Console: read and save one file, and bring back a file a group deleted."""
import hashlib

import pytest

from testkit import seed
from testkit.seed import delivery_gate


@pytest.fixture
def project(admin_user):
    return seed.projects.create_project(admin_user)


@pytest.fixture
def repo_project(project, git_remote, storage_root):
    """``project`` connected to a real repository whose base checkout holds README.md and shared.txt."""
    delivery_gate.connect_git(project, git_remote("main"))
    return project


@pytest.fixture
def worktree(repo_project):
    """A Flow of ``repo_project`` with its branch and worktree created: ``(flow, folder)``."""
    flow = seed.flows.create_flow(repo_project)
    state = delivery_gate.open_worktree(flow)
    return flow, delivery_gate.worktree_path(flow, state)


@pytest.fixture
def outsider_client(api_client, outsider):
    return api_client(outsider)


def etag(text):
    return f'"{hashlib.sha256(text.encode()).hexdigest()}"'


def code_of(response):
    body = response.json()
    detail = body.get("detail", body.get("error"))
    return detail.get("code") if isinstance(detail, dict) else detail


def test_source_content_reads_a_file_of_the_base_checkout(client, repo_project):
    response = client.get(f"/api/v1/projects/{repo_project['project_id']}/files/src-content",
                          params={"path": "README.md"})

    assert response.status_code == 200
    assert response.text == "hello\n" and response.headers["etag"] == etag("hello\n")
    assert "x-flowgate-group-id" not in response.headers


def test_source_content_reads_a_group_worktree_when_asked(client, repo_project, worktree):
    flow, folder = worktree
    (folder / "shared.txt").write_text("group change\n", encoding="utf-8")

    response = client.get(f"/api/v1/projects/{repo_project['project_id']}/files/src-content",
                          params={"path": "shared.txt", "group_id": flow["group_id"]})

    assert response.status_code == 200 and response.text == "group change\n"
    assert response.headers["x-flowgate-group-id"] == flow["group_id"]


def test_source_content_needs_git_read_access(outsider_client, repo_project):
    response = outsider_client.get(f"/api/v1/projects/{repo_project['project_id']}/files/src-content",
                                   params={"path": "README.md"})

    assert response.status_code == 403


def test_source_content_without_a_path_is_an_input_error(client, repo_project):
    assert client.get(f"/api/v1/projects/{repo_project['project_id']}/files/src-content").status_code == 422


@pytest.mark.parametrize("path, status", [("../outside.txt", 403), ("/etc/hosts", 403), ("missing.txt", 404)])
def test_source_content_refuses_a_path_outside_or_missing(client, repo_project, path, status):
    response = client.get(f"/api/v1/projects/{repo_project['project_id']}/files/src-content", params={"path": path})

    assert response.status_code == status


def test_source_content_of_a_group_of_another_project_is_refused(client, repo_project, admin_user):
    stranger = seed.flows.create_flow(seed.projects.create_project(admin_user))

    response = client.get(f"/api/v1/projects/{repo_project['project_id']}/files/src-content",
                          params={"path": "README.md", "group_id": stranger["group_id"]})

    assert response.status_code == 403


def test_source_content_of_a_group_without_a_worktree_never_falls_back_to_the_base(client, repo_project):
    flow = seed.flows.create_flow(repo_project)

    response = client.get(f"/api/v1/projects/{repo_project['project_id']}/files/src-content",
                          params={"path": "README.md", "group_id": flow["group_id"]})

    assert response.status_code == 409


def test_saving_source_content_writes_the_file_and_reports_the_checkout(client, repo_project):
    path = f"/api/v1/projects/{repo_project['project_id']}/files/src-content"

    response = client.patch(path, params={"path": "README.md"}, json={"content": "hello again\n"},
                            headers={"If-Match": etag("hello\n")})

    assert response.status_code == 200, response.json()
    body = response.json()
    assert body["path"] == "README.md" and body["etag"] == etag("hello again\n") and "base_git" in body
    assert client.get(path, params={"path": "README.md"}).text == "hello again\n"


def test_saving_over_a_file_changed_since_it_was_opened_is_a_conflict(client, repo_project):
    path = f"/api/v1/projects/{repo_project['project_id']}/files/src-content"

    response = client.patch(path, params={"path": "README.md"}, json={"content": "mine\n"},
                            headers={"If-Match": etag("an older text\n")})

    assert response.status_code == 409
    assert client.get(path, params={"path": "README.md"}).text == "hello\n"


def test_saving_source_content_needs_git_write_access(outsider_client, repo_project):
    response = outsider_client.patch(f"/api/v1/projects/{repo_project['project_id']}/files/src-content",
                                     params={"path": "README.md"}, json={"content": "x"})

    assert response.status_code == 403


def test_saving_source_content_without_content_is_an_input_error(client, repo_project):
    response = client.patch(f"/api/v1/projects/{repo_project['project_id']}/files/src-content",
                            params={"path": "README.md"}, json={})

    assert response.status_code == 422


def test_saving_a_file_that_does_not_exist_is_not_found(client, repo_project):
    response = client.patch(f"/api/v1/projects/{repo_project['project_id']}/files/src-content",
                            params={"path": "new.txt"}, json={"content": "x"})

    assert response.status_code == 404


def test_a_file_the_group_deleted_is_restored_from_its_head(client, repo_project, worktree):
    flow, folder = worktree
    (folder / "shared.txt").unlink()

    response = client.post(f"/api/v1/projects/{repo_project['project_id']}/git/groups/{flow['group_id']}/restore",
                           json={"path": "shared.txt"})

    assert response.status_code == 200, response.json()
    assert response.json()["data"] == {"group_id": flow["group_id"], "path": "shared.txt", "restored": True}
    assert (folder / "shared.txt").read_text(encoding="utf-8") == "base\n"


def test_restoring_a_file_that_is_not_deleted_is_refused(client, repo_project, worktree):
    flow, _folder = worktree

    response = client.post(f"/api/v1/projects/{repo_project['project_id']}/git/groups/{flow['group_id']}/restore",
                           json={"path": "shared.txt"})

    assert response.status_code == 409 and code_of(response) == "FILE_NOT_DELETED"


def test_restoring_a_group_file_needs_project_settings_access(outsider_client, repo_project, worktree):
    flow, _folder = worktree

    response = outsider_client.post(
        f"/api/v1/projects/{repo_project['project_id']}/git/groups/{flow['group_id']}/restore", json={"path": "a"})

    assert response.status_code == 403


def test_restoring_a_group_file_without_a_path_is_an_input_error(client, repo_project, worktree):
    flow, _folder = worktree

    response = client.post(f"/api/v1/projects/{repo_project['project_id']}/git/groups/{flow['group_id']}/restore",
                           json={})

    assert response.status_code == 422


def test_saving_source_content_of_a_group_writes_only_its_worktree(client, repo_project, worktree):
    flow, folder = worktree
    path = f"/api/v1/projects/{repo_project['project_id']}/files/src-content"

    response = client.patch(path, params={"path": "README.md", "group_id": flow["group_id"]},
                            json={"content": "group text\n"}, headers={"If-Match": etag("hello\n")})

    assert response.status_code == 200, response.json()
    body = response.json()
    assert body["group_git"]["group_id"] == flow["group_id"] and "base_git" not in body
    assert (folder / "README.md").read_text(encoding="utf-8") == "group text\n"
    assert client.get(path, params={"path": "README.md"}).text == "hello\n"


def test_saving_source_content_of_a_group_without_a_worktree_is_refused(client, repo_project):
    flow = seed.flows.create_flow(repo_project)
    path = f"/api/v1/projects/{repo_project['project_id']}/files/src-content"

    response = client.patch(path, params={"path": "README.md", "group_id": flow["group_id"]},
                            json={"content": "group text\n"}, headers={"If-Match": etag("hello\n")})

    assert response.status_code == 409
    assert client.get(path, params={"path": "README.md"}).text == "hello\n"


def test_a_viewer_reads_source_content_but_cannot_save_it(api_client, repo_project):
    viewer = seed.users.create_user(project_roles=[{"project_id": repo_project["project_id"], "role_id": "role_viewer"}])
    path = f"/api/v1/projects/{repo_project['project_id']}/files/src-content"

    read = api_client(viewer).get(path, params={"path": "README.md"})
    saved = api_client(viewer).patch(path, params={"path": "README.md"}, json={"content": "x\n"},
                                     headers={"If-Match": etag("hello\n")})

    assert read.status_code == 200 and saved.status_code == 403
    assert api_client().get(path, params={"path": "README.md"}).status_code == 401
