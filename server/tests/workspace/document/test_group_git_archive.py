"""Reversible Git archives of a group: the project list and the archive, restore and purge requests."""
import pytest

from testkit import seed
from testkit.seed import delivery_gate

WORK = "draft.txt"


@pytest.fixture
def outsider_client(api_client, outsider):
    return api_client(outsider)


@pytest.fixture
def repo_flow(admin_user, git_remote, storage_root):
    """A Flow of a project connected to a real repository, with its branch and worktree created."""
    project = seed.projects.create_project(admin_user)
    delivery_gate.connect_git(project, git_remote("main"))
    flow = seed.flows.create_flow(project)
    state = delivery_gate.open_worktree(flow)
    return {**flow, "path": delivery_gate.worktree_path(flow, state)}


@pytest.fixture
def archivable(repo_flow, admin_user):
    """``repo_flow`` after its root's final approval, one uncommitted file in its worktree: it waits for a finalize choice."""
    delivery_gate.job_worker()
    delivery_gate.root_document(repo_flow, admin_user, review_status="wf_done")
    (repo_flow["path"] / WORK).write_text("work in progress\n", encoding="utf-8")
    return repo_flow


def code_of(response):
    body = response.json()
    error = body.get("error", body.get("detail"))
    return error.get("code") if isinstance(error, dict) else error


def archive(client, flow, **body):
    response = client.post(f"/api/v1/groups/{flow['group_id']}/git/archive", json=body)
    assert response.status_code == 200, response.json()
    return response.json()["result"]


def listed(client, flow):
    response = client.get(f"/api/v1/projects/{flow['project_id']}/git/archives")
    assert response.status_code == 200, response.json()
    return response.json()


def test_a_project_without_archives_lists_none(client, flow):
    response = client.get(f"/api/v1/projects/{flow['project_id']}/git/archives")

    assert response.status_code == 200 and response.json() == {"ok": True, "items": [], "count": 0}


def test_the_archive_list_needs_project_settings_access(outsider_client, flow):
    assert outsider_client.get(f"/api/v1/projects/{flow['project_id']}/git/archives").status_code == 403


def test_archiving_pins_the_work_releases_the_worktree_and_lists_the_archive(client, archivable, admin_user):
    response = client.post(f"/api/v1/groups/{archivable['group_id']}/git/archive", json={"reason": " pause \n now "})

    assert response.status_code == 200, response.json()
    result = response.json()["result"]
    assert result["status"] == "archived" and result["group_id"] == archivable["group_id"]
    assert result["changed_file_count"] == 1 and result["stash_ref"] and result["head_ref"].endswith("/head")
    assert result["reason"] == "pause now" and result["actor_user_id"] == admin_user["user_id"]
    assert not archivable["path"].exists()
    items = listed(client, archivable)["items"]
    assert [(i["group_id"], i["kind"], i["status"]) for i in items] == [(archivable["group_id"], "group_archive", "archived")]


def test_archiving_an_archived_group_again_answers_the_same_archive(client, archivable):
    first = archive(client, archivable)

    again = archive(client, archivable)

    assert again["idempotent"] is True and again["head_sha"] == first["head_sha"]


def test_archiving_while_a_new_worktree_holds_the_group_is_refused(client, archivable):
    archive(client, archivable)
    delivery_gate.open_worktree(archivable)

    response = client.post(f"/api/v1/groups/{archivable['group_id']}/git/archive", json={})

    assert response.status_code == 409 and code_of(response) == "archive_already_exists"


def test_archiving_without_git_integration_is_refused(client, flow):
    response = client.post(f"/api/v1/groups/{flow['group_id']}/git/archive", json={"reason": "pause"})

    assert response.status_code == 409 and code_of(response) == "invalid_state"


def test_archiving_a_group_that_is_not_waiting_for_a_finalize_choice_is_refused(client, repo_flow):
    response = client.post(f"/api/v1/groups/{repo_flow['group_id']}/git/archive", json={})

    assert response.status_code == 409 and code_of(response) == "invalid_state"


def test_archiving_needs_project_settings_access(outsider_client, flow):
    response = outsider_client.post(f"/api/v1/groups/{flow['group_id']}/git/archive", json={})

    assert response.status_code == 403, response.json()


def test_archiving_an_unknown_group_is_not_found(client, flow):
    response = client.post(f"/api/v1/groups/{flow['project_id']}.none.9999/git/archive", json={})

    assert response.status_code == 404, response.json()


def test_archiving_with_a_malformed_reason_is_an_input_error(client, flow):
    response = client.post(f"/api/v1/groups/{flow['group_id']}/git/archive", json={"reason": ["a"]})

    assert response.status_code == 422


def test_restoring_brings_the_branch_and_the_uncommitted_work_back(client, archivable):
    archive(client, archivable)

    response = client.post(f"/api/v1/groups/{archivable['group_id']}/git/archive/restore", json={})

    assert response.status_code == 200, response.json()
    result = response.json()["result"]
    assert result["status"] == "restored" and result["changed_file_count"] == 1
    assert (archivable["path"] / WORK).read_text(encoding="utf-8") == "work in progress\n"
    assert listed(client, archivable)["count"] == 0


def test_restoring_over_a_recreated_branch_is_a_conflict(client, archivable):
    archive(client, archivable)
    delivery_gate.open_worktree(archivable)

    response = client.post(f"/api/v1/groups/{archivable['group_id']}/git/archive/restore", json={})

    assert response.status_code == 409 and code_of(response) == "restore_conflict"
    assert listed(client, archivable)["count"] == 1


def test_restoring_a_group_without_an_archive_is_not_found(client, flow):
    response = client.post(f"/api/v1/groups/{flow['group_id']}/git/archive/restore", json={})

    assert response.status_code == 404 and code_of(response) == "archive_not_found"


def test_restoring_an_unknown_gate_checkpoint_is_not_found(client, repo_flow):
    response = client.post(f"/api/v1/groups/{repo_flow['group_id']}/git/archive/restore",
                           json={"archive_id": "gcp_missing"})

    assert response.status_code == 404 and code_of(response) == "archive_not_found"


def test_restoring_an_archive_needs_project_settings_access(outsider_client, flow):
    response = outsider_client.post(f"/api/v1/groups/{flow['group_id']}/git/archive/restore", json={})

    assert response.status_code == 403, response.json()


def test_restoring_with_a_malformed_archive_id_is_an_input_error(client, flow):
    response = client.post(f"/api/v1/groups/{flow['group_id']}/git/archive/restore", json={"archive_id": ["x"]})

    assert response.status_code == 422


def test_purging_drops_the_archive_for_good(client, archivable, admin_user):
    archive(client, archivable)

    response = client.delete(f"/api/v1/groups/{archivable['group_id']}/git/archive")

    assert response.status_code == 200, response.json()
    result = response.json()["result"]
    assert result["status"] == "purged" and result["purged_by"] == admin_user["user_id"]
    assert listed(client, archivable)["count"] == 0
    restore = client.post(f"/api/v1/groups/{archivable['group_id']}/git/archive/restore", json={})
    assert restore.status_code == 404 and code_of(restore) == "archive_not_found"


def test_purging_while_a_worktree_holds_the_group_is_refused(client, archivable):
    archive(client, archivable)
    delivery_gate.open_worktree(archivable)

    response = client.delete(f"/api/v1/groups/{archivable['group_id']}/git/archive")

    assert response.status_code == 409 and code_of(response) == "invalid_state"


def test_purging_a_group_without_an_archive_is_not_found(client, flow):
    response = client.delete(f"/api/v1/groups/{flow['group_id']}/git/archive")

    assert response.status_code == 404 and code_of(response) == "archive_not_found"


def test_purging_an_archive_needs_project_settings_access(outsider_client, flow):
    response = outsider_client.delete(f"/api/v1/groups/{flow['group_id']}/git/archive")

    assert response.status_code == 403, response.json()


def test_purging_needs_a_signed_in_user(api_client, flow):
    assert api_client().delete(f"/api/v1/groups/{flow['group_id']}/git/archive").status_code == 401
