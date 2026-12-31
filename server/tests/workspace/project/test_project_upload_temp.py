"""Project file upload (``POST /projects/{project_id}/files/upload``): a large file is kept in the server's temp folder
while it is read, whatever Flow the request names, and only the Flow of the form is written."""
import pytest

from testkit import seed
from testkit.fakes.temp_folders import made_run_folders, no_default_temp, upload_spools  # noqa: F401 -- fixtures
from testkit.seed import delivery_gate

LARGE = b"x" * (1024 * 1024 + 1)


@pytest.fixture
def flows(storage_root, project, admin_user, git_remote):
    """``a`` and ``b`` are Flows of ``project`` and ``c`` one of another project, each with a worktree; ``bare`` is a
    Flow of ``project`` without one."""
    other = seed.projects.create_project(admin_user)
    for connected in (project, other):
        delivery_gate.connect_git(connected, git_remote("main"))
    made = {"a": seed.flows.create_flow(project), "b": seed.flows.create_flow(project),
            "c": seed.flows.create_flow(other), "bare": seed.flows.create_flow(project)}
    for name in ("a", "b", "c"):
        made[name]["state"] = delivery_gate.open_worktree(made[name])
    return made


def files_of(flow):
    root = delivery_gate.worktree_path(flow, flow["state"])
    return {path.relative_to(root).as_posix(): path.stat().st_size for path in root.rglob("*")
            if path.is_file() and ".git" not in path.relative_to(root).parts}


def work_tmp(flow):
    folder = delivery_gate.work_folder(flow) / "runtime"
    return sorted(folder.iterdir()) if folder.exists() else None


def everything(flows):
    """The sources and ``W/runtime`` of the Flows that have a worktree."""
    return {name: (files_of(flows[name]), work_tmp(flows[name])) for name in ("a", "b", "c")}


def upload(client, project, group_id, name, query=None):
    return client.post(f"/api/v1/projects/{project['project_id']}/files/upload", params=query,
                       data={"target_path": "", "group_id": group_id}, files=[("files[]", (name, LARGE))])


def assert_only_the_storage_temp_folder_was_used(kept, made, storage_root, count):
    [folder] = set(kept.folders)
    assert folder.name.startswith("upload-") and folder.parent.parent == storage_root / "runtime" / "server"
    assert len(kept.spools) == count and all(spool.closed for spool in kept.spools)
    assert list(folder.iterdir()) == [] and made == []


def test_only_the_flow_of_the_form_is_written_whatever_the_query_names(client, project, flows, storage_root,
                                                                       no_default_temp, made_run_folders, upload_spools):
    before = everything(flows)

    response = upload(client, project, flows["b"]["group_id"], "one.bin", {"flow_id": flows["a"]["group_id"]})
    other_project = upload(client, project, flows["a"]["group_id"], "two.bin", {"flow_id": flows["c"]["group_id"]})

    assert response.status_code == 200, response.text
    assert [item["path"] for item in response.json()["uploaded"]] == ["one.bin"]
    # a query naming a Flow of another project is refused by the access boundary, before the form is read
    assert other_project.status_code == 403, other_project.text
    sources, temp = before["b"]
    assert everything(flows) == {**before, "b": ({**sources, "one.bin": len(LARGE)}, temp)}
    assert_only_the_storage_temp_folder_was_used(upload_spools, made_run_folders, storage_root, count=1)


def test_a_refused_flow_leaves_every_source_as_it_was(client, api_client, outsider, project, flows, storage_root,
                                                      no_default_temp, made_run_folders, upload_spools):
    before = everything(flows)

    for group_id in (flows["c"]["group_id"], flows["bare"]["group_id"], flows["a"]["group_id"] + "9"):
        response = upload(client, project, group_id, "no.bin")

        assert response.status_code == 409, response.text
        assert response.json()["error"]["code"] == "SOURCE_WORKTREE_UNAVAILABLE"
    forbidden = upload(api_client(outsider), project, flows["a"]["group_id"], "no.bin")

    assert forbidden.status_code == 403, forbidden.text
    assert everything(flows) == before
    assert_only_the_storage_temp_folder_was_used(upload_spools, made_run_folders, storage_root, count=3)


def test_a_flow_cleaned_up_while_its_upload_is_read_is_refused(client, project, flows, storage_root, no_default_temp,
                                                              made_run_folders, upload_spools):
    from flowgate.delivery.gate.merge import cleanup
    from flowgate.workspace.document.workflow import process

    flow, worktree = flows["a"], delivery_gate.worktree_path(flows["a"], flows["a"]["state"])

    def clean_up():
        process.dispose_group(flow["group_id"], "other", "Dropped plan")
        assert cleanup.cleanup_disposed_group(project["project_id"], flow["group_id"])["cleaned"]

    upload_spools.while_reading.append(clean_up)

    response = upload(client, project, flow["group_id"], "late.bin")

    assert response.status_code == 409, response.text
    assert not worktree.exists()
    assert_only_the_storage_temp_folder_was_used(upload_spools, made_run_folders, storage_root, count=1)
