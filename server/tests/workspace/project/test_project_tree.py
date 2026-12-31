"""The project file explorer (tree, upload, download, delete) and the Flow tree with Flow disposal."""
import io
import os
import zipfile

import pytest

from flowgate.delivery.gate.merge import review as git_service
from flowgate.infra.storage import temp_root
from testkit import seed
from testkit.fakes.temp_folders import no_default_temp  # noqa: F401 -- fixture
from testkit.seed import delivery_gate

# File explorer requests read and write the project source folder: keep it inside the test storage root.
pytestmark = pytest.mark.usefixtures("storage_root")


def upload_hello(client, project_id, target="docs", name="hello.txt", data=b"hello world"):
    return client.post(f"/api/v1/projects/{project_id}/files/upload",
                       data={"target_path": target}, files=[("files[]", (name, data))])


def test_uploaded_file_is_downloadable_and_listed_in_the_tree(client, project):
    pid = project["project_id"]

    uploaded = client.post(f"/api/v1/projects/{pid}/files/upload",
                           data={"target_path": "docs"}, files=[("files[]", ("hello.txt", b"hello world"))])
    downloaded = client.get(f"/api/v1/projects/{pid}/files/download", params={"path": "docs/hello.txt"})
    tree = client.get(f"/api/v1/projects/{pid}/files/tree")

    assert uploaded.status_code == 200, uploaded.text
    assert [item["path"] for item in uploaded.json()["uploaded"]] == ["docs/hello.txt"]
    assert downloaded.status_code == 200 and downloaded.content == b"hello world"
    assert 'filename="hello.txt"' in downloaded.headers["content-disposition"]
    assert tree.status_code == 200 and "hello.txt" in tree.text


def test_download_zip_packs_a_folder_with_its_structure(client, project):
    pid = project["project_id"]
    assert upload_hello(client, pid, target="docs/deep").status_code == 200

    response = client.get(f"/api/v1/projects/{pid}/files/download-zip", params={"path": "docs"})

    assert response.status_code == 200
    assert response.headers["content-type"] == "application/zip"
    assert zipfile.ZipFile(io.BytesIO(response.content)).namelist() == ["deep/hello.txt"]


def big_file(folder):
    """A file that keeps the ZIP of ``folder`` above the 16 MB held in memory (random bytes do not shrink)."""
    folder.mkdir(parents=True, exist_ok=True)
    data = os.urandom(17 * 1024 * 1024)
    (folder / "big.bin").write_bytes(data)
    return data


def assert_zip_of_big_file(response, data):
    assert response.status_code == 200, response.text
    assert zipfile.ZipFile(io.BytesIO(response.content)).read("big.bin") == data


def test_a_large_zip_of_the_base_checkout_is_kept_in_the_temp_folders_of_the_storage(client, project, storage_root,
                                                                                    no_default_temp):
    pid = project["project_id"]
    data = big_file(git_service.base_src_root(pid, project["project_name"], "main") / "large")

    response = client.get(f"/api/v1/projects/{pid}/files/download-zip", params={"path": "large"})

    assert_zip_of_big_file(response, data)
    owner = temp_root.run_root()
    assert owner.parent == storage_root / "runtime" / "server" and list(owner.iterdir()) == []


def test_a_large_zip_of_a_flow_is_kept_in_its_work_folder(client, project, flow, git_remote, storage_root,
                                                          no_default_temp):
    delivery_gate.connect_git(project, git_remote("main"))
    state = delivery_gate.open_worktree(flow)
    data = big_file(delivery_gate.worktree_path(flow, state) / "large")

    response = client.get(f"/api/v1/projects/{project['project_id']}/files/download-zip",
                          params={"path": "large", "group_id": flow["group_id"]})

    assert_zip_of_big_file(response, data)
    assert list((delivery_gate.work_folder(flow) / "runtime").iterdir()) == []


def test_a_zip_without_a_temp_folder_is_answered_as_an_error(client, project, storage_root):
    pid = project["project_id"]
    assert upload_hello(client, pid).status_code == 200
    (storage_root / "runtime").write_text("a file in the way")

    response = client.get(f"/api/v1/projects/{pid}/files/download-zip", params={"path": "docs"})

    assert response.status_code == 500 and response.json()["error"]["code"] == "TEMP_FOLDER_UNAVAILABLE"


def test_delete_removes_an_uploaded_file(client, project):
    pid = project["project_id"]
    assert upload_hello(client, pid).status_code == 200

    response = client.request("DELETE", f"/api/v1/projects/{pid}/files", json={"path": "docs/hello.txt", "type": "file"})

    assert response.status_code == 200
    assert response.json()["deleted"] == "docs/hello.txt" and response.json()["type"] == "file"
    gone = client.get(f"/api/v1/projects/{pid}/files/download", params={"path": "docs/hello.txt"})
    assert gone.status_code == 404


def test_delete_of_a_folder_removes_everything_in_it(client, project):
    pid = project["project_id"]
    assert upload_hello(client, pid, target="docs/deep").status_code == 200

    response = client.request("DELETE", f"/api/v1/projects/{pid}/files", json={"path": "docs", "type": "folder"})

    assert response.status_code == 200
    gone = client.get(f"/api/v1/projects/{pid}/files/download-zip", params={"path": "docs"})
    assert gone.status_code == 404


@pytest.mark.parametrize("payload, status, code", [
    ({"path": "../outside", "type": "file"}, 400, "INVALID_PATH"),
    ({"path": "/etc/passwd", "type": "file"}, 400, "INVALID_PATH"),
    ({"path": ".", "type": "folder"}, 400, "INVALID_PATH"),
    ({"path": "docs/hello.txt", "type": "symlink"}, 400, "TYPE_MISMATCH"),
    ({"path": "docs/missing.txt", "type": "file"}, 404, "NOT_FOUND"),
    ({"path": "docs", "type": "file"}, 409, "TYPE_MISMATCH"),
])
def test_delete_with_an_unusable_path_or_type_is_refused(client, project, payload, status, code):
    pid = project["project_id"]
    assert upload_hello(client, pid).status_code == 200

    response = client.request("DELETE", f"/api/v1/projects/{pid}/files", json=payload)

    assert response.status_code == status
    assert code in response.text


@pytest.mark.parametrize("path, status", [("../outside", 400), ("/etc/passwd", 400), ("docs/missing.txt", 404)])
def test_download_with_an_unusable_path_is_refused(client, project, path, status):
    response = client.get(f"/api/v1/projects/{project['project_id']}/files/download", params={"path": path})

    assert response.status_code == status


@pytest.mark.parametrize("path, status", [("../outside", 400), ("docs/missing", 404)])
def test_download_zip_with_an_unusable_path_is_refused(client, project, path, status):
    response = client.get(f"/api/v1/projects/{project['project_id']}/files/download-zip", params={"path": path})

    assert response.status_code == status


@pytest.mark.parametrize("form, files, status", [
    ({"target_path": "docs"}, None, 400),
    ({"target_path": "../outside"}, [("files[]", ("a.txt", b"a"))], 400),
])
def test_upload_with_unusable_input_is_refused(client, project, form, files, status):
    response = client.post(f"/api/v1/projects/{project['project_id']}/files/upload", data=form, files=files)

    assert response.status_code == status
    assert "INVALID_PARAM" in response.text


def test_upload_skips_a_file_whose_name_climbs_out_of_the_folder(client, project):
    response = client.post(f"/api/v1/projects/{project['project_id']}/files/upload",
                           data={"target_path": "docs"}, files=[("files[]", ("../escape.txt", b"x"))])

    assert response.status_code == 200
    assert response.json()["uploaded"] == [] and response.json()["skipped"][0]["reason"] == "PATH_TRAVERSAL"


def test_file_explorer_routes_are_refused_without_a_role_on_the_project(api_client, outsider, project):
    outsider_client = api_client(outsider)
    pid = project["project_id"]

    tree = outsider_client.get(f"/api/v1/projects/{pid}/files/tree")
    download = outsider_client.get(f"/api/v1/projects/{pid}/files/download", params={"path": "a.txt"})
    zipped = outsider_client.get(f"/api/v1/projects/{pid}/files/download-zip", params={"path": "docs"})
    upload = outsider_client.post(f"/api/v1/projects/{pid}/files/upload",
                                  data={"target_path": ""}, files=[("files[]", ("a.txt", b"a"))])
    delete = outsider_client.request("DELETE", f"/api/v1/projects/{pid}/files", json={"path": "a.txt", "type": "file"})

    assert [r.status_code for r in (tree, download, zipped, upload, delete)] == [403] * 5


def test_file_explorer_routes_without_credentials_are_refused(api_client, project):
    guest_client = api_client()
    pid = project["project_id"]

    tree = guest_client.get(f"/api/v1/projects/{pid}/files/tree")
    download = guest_client.get(f"/api/v1/projects/{pid}/files/download", params={"path": "a.txt"})
    delete = guest_client.request("DELETE", f"/api/v1/projects/{pid}/files", json={"path": "a.txt", "type": "file"})

    assert [r.status_code for r in (tree, download, delete)] == [401] * 3


@pytest.mark.parametrize("flag", ["include_terminal", "include_archived", "include_summary", "force"])
def test_groups_tree_with_a_non_boolean_flag_is_refused(client, project, flag):
    response = client.get(f"/api/v1/projects/{project['project_id']}/groups/tree", params={flag: "maybe"})

    assert response.status_code == 422
    assert "data" not in response.json()


def test_groups_tree_lists_the_flows_of_the_project(client, project, flow):
    response = client.get(f"/api/v1/projects/{project['project_id']}/groups/tree")

    assert response.status_code == 200
    assert flow["group_id"] in response.text
    assert "overview_summary" not in response.json()["data"]


def test_groups_tree_with_summary_adds_the_overview(client, project, flow):
    response = client.get(f"/api/v1/projects/{project['project_id']}/groups/tree", params={"include_summary": "true"})

    assert response.status_code == 200
    assert "overview_summary" in response.json()["data"]


def test_groups_tree_without_terminal_flows_drops_a_disposed_flow(client, project, flow):
    pid = project["project_id"]
    disposed = client.post(f"/api/v1/groups/{flow['group_id']}/dispose",
                           json={"reason_option": "other", "reason_detail": "Dropped plan"})

    full = client.get(f"/api/v1/projects/{pid}/groups/tree", params={"force": "true"})
    pruned = client.get(f"/api/v1/projects/{pid}/groups/tree", params={"include_terminal": "false"})

    assert disposed.status_code == 200 and disposed.json()["status"] == "success"
    assert flow["group_id"] in full.text
    assert flow["group_id"] not in pruned.text


def test_dispose_of_a_missing_flow_is_refused(client):
    response = client.post("/api/v1/groups/no.such.group/dispose", json={"reason_option": "other"})

    assert response.status_code == 404


def test_groups_tree_and_dispose_are_refused_without_a_role_on_the_project(api_client, client, outsider, project, flow):
    outsider_client = api_client(outsider)

    tree = outsider_client.get(f"/api/v1/projects/{project['project_id']}/groups/tree")
    dispose = outsider_client.post(f"/api/v1/groups/{flow['group_id']}/dispose", json={"reason_option": "other"})

    assert [tree.status_code, dispose.status_code] == [403, 403]
    assert flow["group_id"] not in tree.text
    assert flow["group_id"] in client.get(f"/api/v1/projects/{project['project_id']}/groups/tree").text


def test_groups_tree_and_dispose_without_credentials_are_refused(api_client, project, flow):
    guest_client = api_client()

    tree = guest_client.get(f"/api/v1/projects/{project['project_id']}/groups/tree")
    dispose = guest_client.post(f"/api/v1/groups/{flow['group_id']}/dispose", json={"reason_option": "other"})

    assert [tree.status_code, dispose.status_code] == [401, 401]
