"""Numbering digit jobs: the queued -> running -> succeeded / failed transitions and the ID rewrite."""
import pytest

from testkit import wait
from testkit.seed import workspace_project as numbered


def queue_group_job(client, pid, from_width=4, to_width=5, target="group"):
    response = client.post(f"/api/v1/projects/{pid}/numbering/migrate",
                           json={"target": target, "from_width": from_width, "to_width": to_width})
    assert response.status_code == 202, response.text
    return response.json()["job"]


def use_group_width(client, pid, width):
    assert client.patch(f"/api/v1/projects/{pid}/settings", json={"digits_group": width}).status_code == 200


def group_ids(project):
    from flowgate.workspace.project.repository import groups

    return [row["group_id"] for row in groups.list_groups(project["project_id"])]


def test_queued_job_is_running_while_its_result_is_validated_and_then_succeeds(client, project, tmp_path,
                                                                                 numbering_job_watch):
    from flowgate.workspace.project.numbering import migration_service

    numbered.create_numbered_group(project, "0001")
    use_group_width(client, project["project_id"], 5)
    job = queue_group_job(client, project["project_id"])
    assert job["status"] == "queued" and job["started_at"] is None

    done = migration_service.process_job(job["id"], backup_dir=tmp_path / "backup")

    assert numbering_job_watch.running == [[job["id"]]]
    assert done["status"] == "succeeded" and done["affected_count"] == 1
    assert done["started_at"] and done["finished_at"] and not done["error_message"]
    assert client.get(f"/api/v1/jobs/{job['id']}/status").json()["status"] == "succeeded"
    assert group_ids(project) == ["00001"]
    assert len(list((tmp_path / "backup").glob("snapshot_*.json"))) == 1


def test_job_that_fails_validation_ends_failed_with_the_reason(client, project, tmp_path):
    from flowgate.workspace.project.numbering import migration_service

    numbered.create_numbered_group(project, "0001")
    job = queue_group_job(client, project["project_id"])   # the setting stays at 4 digits: 5 digits cannot validate

    failed = migration_service.process_job(job["id"], backup_dir=tmp_path / "backup")

    assert failed["status"] == "failed" and failed["finished_at"] and failed["affected_count"] in (None, 0)
    assert "Validation failed" in failed["error_message"]
    status = client.get(f"/api/v1/jobs/{job['id']}/status").json()
    assert status["status"] == "failed" and status["error_message"] == failed["error_message"]


def test_job_that_fails_validation_leaves_the_group_ids_as_they_were(client, project, tmp_path):
    from flowgate.workspace.project.numbering import migration_service

    numbered.create_numbered_group(project, "0001")
    job = queue_group_job(client, project["project_id"])

    migration_service.process_job(job["id"], backup_dir=tmp_path / "backup")

    assert group_ids(project) == ["0001"]


@pytest.mark.parametrize("outcome", ["succeeded", "failed"])
def test_job_that_already_ended_is_not_run_again(client, project, tmp_path, outcome):
    from flowgate.workspace.project.numbering import migration_service

    numbered.create_numbered_group(project, "0001")
    if outcome == "succeeded":
        use_group_width(client, project["project_id"], 5)
    job = queue_group_job(client, project["project_id"])
    ended = migration_service.process_job(job["id"], backup_dir=tmp_path / "backup")
    assert ended["status"] == outcome
    ids_after_first_run = group_ids(project)

    with pytest.raises(RuntimeError, match="not queued"):
        migration_service.process_job(job["id"], backup_dir=tmp_path / "backup")

    assert group_ids(project) == ids_after_first_run
    assert client.get(f"/api/v1/jobs/{job['id']}/status").json()["status"] == outcome


def test_job_that_does_not_exist_cannot_be_processed(client, tmp_path):
    from flowgate.workspace.project.numbering import migration_service

    with pytest.raises(ValueError, match="not found"):
        migration_service.process_job(987654, backup_dir=tmp_path / "backup")


def test_a_new_job_can_be_queued_once_the_previous_one_has_ended(client, project, tmp_path):
    from flowgate.workspace.project.numbering import migration_service

    use_group_width(client, project["project_id"], 5)
    numbered.create_numbered_group(project, "0001")
    first = queue_group_job(client, project["project_id"])
    refused = client.post(f"/api/v1/projects/{project['project_id']}/numbering/migrate",
                          json={"target": "group", "from_width": 4, "to_width": 5})
    migration_service.process_job(first["id"], backup_dir=tmp_path / "backup")

    second = client.post(f"/api/v1/projects/{project['project_id']}/numbering/migrate",
                         json={"target": "group", "from_width": 5, "to_width": 6})

    assert refused.status_code == 409
    assert second.status_code == 202 and second.json()["job"]["id"] != first["id"]
    assert second.json()["job"]["status"] == "queued"


def test_pending_jobs_of_a_project_are_run_and_listed(client, project, tmp_path):
    from flowgate.workspace.project.numbering import migration_service

    use_group_width(client, project["project_id"], 5)
    numbered.create_numbered_group(project, "0001")
    numbered.create_numbered_group(project, "0002")
    job = queue_group_job(client, project["project_id"])

    results = migration_service.run_pending_jobs(project["project_id"], backup_dir=tmp_path / "backup")

    assert [(row["id"], row["status"], row["affected_count"]) for row in results] == [(job["id"], "succeeded", 2)]
    assert sorted(group_ids(project)) == ["00001", "00002"]
    assert migration_service.run_pending_jobs(project["project_id"], backup_dir=tmp_path / "backup") == []


@pytest.mark.parametrize("target, from_width, to_width", [("folder", 4, 5), ("group", 4, 4)])
def test_enqueue_with_an_unknown_target_or_unchanged_width_is_refused(project, target, from_width, to_width):
    from flowgate.workspace.project.numbering import migration_service

    with pytest.raises(ValueError):
        migration_service.enqueue_reformat(project["project_id"], "someone", target, from_width, to_width)


def test_worker_picks_up_a_queued_job_and_ends_it(client, project, tmp_path):
    from flowgate.workspace.project.numbering import jobs

    use_group_width(client, project["project_id"], 5)
    numbered.create_numbered_group(project, "0001")
    job = queue_group_job(client, project["project_id"])
    worker = jobs.NumberingWorker(poll_interval=0.05, backup_dir=tmp_path / "backup")

    worker.start()
    try:
        wait.until(lambda: client.get(f"/api/v1/jobs/{job['id']}/status").json()["status"] == "succeeded",
                   timeout=20, message="the worker did not finish the queued job")
    finally:
        worker.stop()

    assert group_ids(project) == ["00001"]


def test_verify_reports_a_group_id_whose_width_differs_from_the_setting(client, project):
    pid = project["project_id"]
    numbered.create_numbered_group(project, "001")

    response = client.post(f"/api/v1/projects/{pid}/numbering/verify")

    body = response.json()
    assert response.status_code == 200 and body["ok"] is False and body["project_id"] == pid
    assert body["width_mismatches"] == [{"entity_type": "group", "id": "001", "expected": 4, "actual": 3}]
    assert body["missing_files"] == [] and body["orphan_files"] == []


def test_verify_of_a_project_whose_ids_match_the_setting_is_ok(client, project):
    numbered.create_numbered_group(project, "0001")

    body = client.post(f"/api/v1/projects/{project['project_id']}/numbering/verify").json()

    assert body["ok"] is True and body["width_mismatches"] == []


def test_job_status_is_refused_for_a_user_without_a_role_on_the_project(api_client, client, outsider, project):
    job = queue_group_job(client, project["project_id"])

    response = api_client(outsider).get(f"/api/v1/jobs/{job['id']}/status")

    assert response.status_code == 403


# The subgroup and document targets: the setting that validates the new width, the old and the new width.
TARGETS = {"subgroup": ("digits_sub_group", 3, 4), "document": ("digits_type", 4, 5)}


def add_entity(target, project, admin_user, storage_root):
    """Group ``0001`` with one subgroup ``001`` or one requirement whose file sits in the storage layout."""
    from flowgate.workspace.project.repository import groups
    from testkit import seed

    group = numbered.create_numbered_group(project, "0001")
    if target == "subgroup":
        groups.create_sub_group({"sub_group_id": "001", "group_id": group["group_id"], "title": "Sub"})
        return
    folder = storage_root / "documents" / project["project_id"] / "main" / "none" / "0001"
    folder.mkdir(parents=True)
    (folder / "0001-R_requirement.md").write_text("body\n", encoding="utf-8")
    seed.documents.create_document(
        group, admin_user, type_code="R", seq=1,
        file_path=f"documents/{project['project_id']}/main/none/0001/0001-R_requirement.md")


def entity_ids(target, project):
    from flowgate.workspace.document.repository import documents
    from flowgate.workspace.project.repository import groups

    if target == "subgroup":
        return [row["sub_group_id"] for row in groups.list_sub_groups("0001")]
    return [row["doc_id"] for row in documents.list_documents(project_id=project["project_id"], group_id="0001",
                                                              limit=200)]


def test_subgroup_job_rewrites_the_subgroup_ids_to_the_new_width(client, admin_user, project, tmp_path, storage_root):
    from flowgate.workspace.project.numbering import migration_service

    field, old, new = TARGETS["subgroup"]
    add_entity("subgroup", project, admin_user, storage_root)
    assert client.patch(f"/api/v1/projects/{project['project_id']}/settings", json={field: new}).status_code == 200
    job = queue_group_job(client, project["project_id"], old, new, target="subgroup")

    done = migration_service.process_job(job["id"], backup_dir=tmp_path / "backup")

    assert done["status"] == "succeeded" and done["affected_count"] == 1 and done["finished_at"]
    assert entity_ids("subgroup", project) == ["0001"]
    assert group_ids(project) == ["0001"]


def test_document_job_rewrites_the_document_ids_and_renames_their_files(client, admin_user, project, tmp_path,
                                                                        storage_root):
    from flowgate.infra.storage.paths import resolve_storage_path
    from flowgate.workspace.document.repository import documents
    from flowgate.workspace.project.numbering import migration_service

    field, old, new = TARGETS["document"]
    add_entity("document", project, admin_user, storage_root)
    assert client.patch(f"/api/v1/projects/{project['project_id']}/settings", json={field: new}).status_code == 200
    job = queue_group_job(client, project["project_id"], old, new, target="document")

    done = migration_service.process_job(job["id"], backup_dir=tmp_path / "backup")

    assert done["status"] == "succeeded" and done["affected_count"] == 1
    assert entity_ids("document", project) == ["0001.00001-R"]
    moved = documents.get_by_id("0001.00001-R")
    renamed = resolve_storage_path(moved["file_path"], project["project_id"])
    assert moved["file_path"].endswith("/00001-R_requirement.md")
    assert renamed is not None and renamed.read_text(encoding="utf-8") == "body\n"
    assert not (storage_root / "documents" / project["project_id"] / "main" / "none" / "0001"
                / "0001-R_requirement.md").exists()


def test_document_job_leaves_a_document_that_already_has_the_new_width_alone(client, admin_user, project, tmp_path,
                                                                             storage_root):
    from flowgate.workspace.project.numbering import migration_service
    from testkit import seed

    group = numbered.create_numbered_group(project, "0001")
    seed.documents.create_document(group, admin_user, type_code="R", seq=1)
    assert client.patch(f"/api/v1/projects/{project['project_id']}/settings", json={"digits_type": 4}).status_code == 200
    job = queue_group_job(client, project["project_id"], 5, 4, target="document")

    done = migration_service.process_job(job["id"], backup_dir=tmp_path / "backup")

    assert done["status"] == "succeeded" and done["affected_count"] == 0
    assert entity_ids("document", project) == ["0001.0001-R"]


@pytest.mark.parametrize("target", sorted(TARGETS))
def test_job_whose_new_width_does_not_match_the_setting_ends_failed_for_every_target(
        client, admin_user, project, tmp_path, storage_root, target):
    from flowgate.workspace.project.numbering import migration_service

    _field, old, new = TARGETS[target]
    add_entity(target, project, admin_user, storage_root)
    job = queue_group_job(client, project["project_id"], old, new, target=target)   # the setting keeps the old width

    failed = migration_service.process_job(job["id"], backup_dir=tmp_path / "backup")

    assert failed["status"] == "failed" and failed["finished_at"]
    assert "Validation failed" in failed["error_message"] and f"'{target}'" in failed["error_message"]


@pytest.mark.parametrize("target", sorted(TARGETS))
def test_job_that_fails_validation_leaves_the_subgroup_and_document_ids_as_they_were(
        client, admin_user, project, tmp_path, storage_root, target):
    from flowgate.workspace.project.numbering import migration_service

    _field, old, new = TARGETS[target]
    add_entity(target, project, admin_user, storage_root)
    before = entity_ids(target, project)
    job = queue_group_job(client, project["project_id"], old, new, target=target)

    migration_service.process_job(job["id"], backup_dir=tmp_path / "backup")

    assert entity_ids(target, project) == before


def test_job_whose_snapshot_cannot_be_saved_ends_failed_without_changing_any_id(client, project, tmp_path):
    from flowgate.workspace.project.numbering import migration_service

    numbered.create_numbered_group(project, "0001")
    use_group_width(client, project["project_id"], 5)
    job = queue_group_job(client, project["project_id"])
    blocker = tmp_path / "blocker"
    blocker.write_text("not a directory", encoding="utf-8")

    failed = migration_service.process_job(job["id"], backup_dir=blocker / "backup")

    assert failed["status"] == "failed" and failed["finished_at"]
    assert "Backup failed" in failed["error_message"]
    assert group_ids(project) == ["0001"]

# -- the worker the server starts ---------------------------------------------------------------

@pytest.fixture
def numbering_worker():
    """The server's numbering worker; stopped again when the test ends."""
    from flowgate.workspace.project.numbering import jobs

    yield jobs
    jobs.get_worker().stop()


def job_status(client, job):
    return client.get(f"/api/v1/jobs/{job['id']}/status").json()


def test_job_processed_without_a_backup_folder_keeps_its_snapshot_under_the_storage_root(client, project,
                                                                                         storage_root):
    from flowgate.workspace.project.numbering import migration_service

    numbered.create_numbered_group(project, "0001")
    use_group_width(client, project["project_id"], 5)
    job = queue_group_job(client, project["project_id"])

    done = migration_service.process_job(job["id"])

    assert done["status"] == "succeeded" and group_ids(project) == ["00001"]
    assert len(list((storage_root / "_backup" / "numbering").glob("snapshot_*.json"))) == 1


def test_queued_job_is_processed_by_the_worker_the_server_starts(client, project, storage_root, numbering_worker):
    from flowgate.app import lifecycle

    numbered.create_numbered_group(project, "0001")
    use_group_width(client, project["project_id"], 5)
    job = queue_group_job(client, project["project_id"])

    lifecycle.start_numbering_worker()

    wait.until(lambda: job_status(client, job)["status"] not in ("queued", "running"), timeout=30,
               message="the queued numbering job was never finished by the worker")
    done = job_status(client, job)
    assert done["status"] == "succeeded" and done["affected_count"] == 1, done
    assert group_ids(project) == ["00001"]
    assert len(list((storage_root / "_backup" / "numbering").glob("snapshot_*.json"))) == 1


def test_server_start_sequence_starts_the_numbering_worker():
    import inspect

    from flowgate.app import lifecycle

    assert "start_numbering_worker()" in inspect.getsource(lifecycle.run_all)


def test_job_left_running_by_a_stopped_server_ends_failed_at_the_next_start(client, project, numbering_worker):
    from flowgate.workspace.project.repository import numbering_jobs

    numbered.create_numbered_group(project, "0001")
    job = queue_group_job(client, project["project_id"])
    numbering_jobs.update(job["id"], {"status": "running", "started_at": "2026-12-08T10:00:00+09:00"})

    numbering_worker.startup()

    left = job_status(client, job)
    assert left["status"] == "failed" and left["finished_at"]
    assert "restart" in left["error_message"]
    again = client.post(f"/api/v1/projects/{project['project_id']}/numbering/migrate",
                        json={"target": "group", "from_width": 4, "to_width": 5})
    assert again.status_code == 202, again.text
