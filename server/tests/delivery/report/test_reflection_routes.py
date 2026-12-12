"""Read-only reflections of a card: the commits it made, their files and the zip of all of them."""
import io
import zipfile

import pytest

from testkit.seed import delivery_report

@pytest.fixture
def reflection(flow, card, storage_root):
    """One recorded work commit of ``card`` that changed ``src/app.py`` from ``old`` to ``new``."""
    return delivery_report.record_reflection(flow, card, path="src/app.py", before=b"old\n", after=b"new\n")


def test_routes_refuse_an_anonymous_caller(anonymous_client):
    assert anonymous_client.get("/api/v1/flows/f/nodes/n/reflections").status_code == 401
    assert anonymous_client.get("/api/v1/flows/f/nodes/n/reflections/summary").status_code == 401
    assert anonymous_client.get("/api/v1/flows/f/nodes/n/reflections/zip").status_code == 401
    assert anonymous_client.get("/api/v1/flows/f/nodes/n/reflections/files/1").status_code == 401
    assert anonymous_client.get("/api/v1/flows/f/nodes/n/reflections/files/1/after/download").status_code == 401


def test_a_card_without_commits_has_an_empty_listing(client, flow, card):
    response = client.get(f"/api/v1/flows/{flow['group_id']}/nodes/{card}/reflections")

    assert response.status_code == 200, response.json()
    body = response.json()
    assert body["flow_id"] == flow["group_id"] and body["node_key"] == card and body["commits"] == []
    assert body["summary"]["commit_count"] == 0 and body["summary"]["store_available"] is True


def test_a_recorded_commit_is_listed_with_its_files(client, flow, card, reflection):
    response = client.get(f"/api/v1/flows/{flow['group_id']}/nodes/{card}/reflections")

    assert response.status_code == 200
    [commit] = response.json()["commits"]
    assert commit["commit_kind"] == "work" and commit["recorded"] is True and commit["file_count"] == 1
    [file] = commit["files"]
    assert file["file_id"] == reflection["file_id"] and file["path"] == "src/app.py" and file["change_type"] == "M"


def test_the_summary_counts_the_net_change_of_each_path(client, flow, card, reflection):
    response = client.get(f"/api/v1/flows/{flow['group_id']}/nodes/{card}/reflections/summary")

    assert response.status_code == 200
    body = response.json()
    assert body["commit_count"] == 1 and body["work_count"] == 1 and body["revert_count"] == 0
    assert body["file_count"] == 1 and body["counts"] == {"M": 1, "A": 0, "D": 0}
    assert body["unrecorded_count"] == 0 and body["revertible"] is True


def test_a_file_shows_both_sides_as_text(client, flow, card, reflection):
    response = client.get(f"/api/v1/flows/{flow['group_id']}/nodes/{card}/reflections/files/{reflection['file_id']}")

    assert response.status_code == 200
    file = response.json()["file"]
    assert file["before"]["text"] == "old\n" and file["after"]["text"] == "new\n"
    assert file["commit_kind"] == "work" and file["is_binary"] is False


@pytest.mark.parametrize("side, text", [("before", b"old\n"), ("after", b"new\n")])
def test_one_side_of_a_file_is_downloaded(client, flow, card, reflection, side, text):
    response = client.get(
        f"/api/v1/flows/{flow['group_id']}/nodes/{card}/reflections/files/{reflection['file_id']}/{side}/download")

    assert response.status_code == 200
    assert response.content == text
    assert f"app.{side}.py" in response.headers["content-disposition"]


def test_the_side_a_new_file_does_not_have_is_not_found(client, flow, card, storage_root):
    added = delivery_report.record_reflection(flow, card, path="new.txt", before=None, after=b"x\n")

    response = client.get(
        f"/api/v1/flows/{flow['group_id']}/nodes/{card}/reflections/files/{added['file_id']}/before/download")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "reflection_side_empty"


def test_a_side_that_is_not_before_or_after_is_refused(client, flow, card, reflection):
    response = client.get(
        f"/api/v1/flows/{flow['group_id']}/nodes/{card}/reflections/files/{reflection['file_id']}/middle/download")

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_request"


def test_a_file_id_that_is_not_a_number_is_a_validation_error(client, flow, card):
    assert client.get(f"/api/v1/flows/{flow['group_id']}/nodes/{card}/reflections/files/x").status_code == 422
    assert client.get(f"/api/v1/flows/{flow['group_id']}/nodes/{card}/reflections/files/x/after/download").status_code == 422


def test_a_file_of_another_card_is_not_found(client, flow, card, reflection):
    response = client.get(f"/api/v1/flows/{flow['group_id']}/nodes/other/reflections/files/{reflection['file_id']}")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "node_not_found"


def test_an_unknown_file_is_not_found(client, flow, card):
    detail = client.get(f"/api/v1/flows/{flow['group_id']}/nodes/{card}/reflections/files/999")
    download = client.get(f"/api/v1/flows/{flow['group_id']}/nodes/{card}/reflections/files/999/after/download")

    assert detail.status_code == 404 and detail.json()["error"]["code"] == "reflection_file_not_found"
    assert download.status_code == 404 and download.json()["error"]["code"] == "reflection_file_not_found"


def test_the_zip_holds_every_file_of_the_card_and_a_manifest(client, flow, card, reflection):
    response = client.get(f"/api/v1/flows/{flow['group_id']}/nodes/{card}/reflections/zip")

    assert response.status_code == 200
    assert response.headers["content-type"] == "application/zip"
    names = zipfile.ZipFile(io.BytesIO(response.content)).namelist()
    assert "manifest.json" in names
    assert any(name.endswith("before/src/app.py") for name in names) and any(name.endswith("after/src/app.py") for name in names)


def test_the_zip_of_a_card_without_commits_holds_only_the_manifest(client, flow, card):
    response = client.get(f"/api/v1/flows/{flow['group_id']}/nodes/{card}/reflections/zip")

    assert response.status_code == 200
    assert zipfile.ZipFile(io.BytesIO(response.content)).namelist() == ["manifest.json"]


def test_an_unknown_card_is_not_found(client, flow, card):
    for tail in ("", "/summary", "/zip"):
        response = client.get(f"/api/v1/flows/{flow['group_id']}/nodes/missing/reflections{tail}")

        assert response.status_code == 404 and response.json()["error"]["code"] == "node_not_found"


def test_an_unknown_flow_is_not_found(client):
    response = client.get("/api/v1/flows/proj.none.9999/nodes/n/reflections")

    assert response.status_code == 404


@pytest.mark.parametrize("tail", ["", "/summary", "/zip"])
def test_a_card_whose_commits_cannot_be_checked_is_unavailable(client, flow, card, reflection_attempts_unreadable, tail):
    response = client.get(f"/api/v1/flows/{flow['group_id']}/nodes/{card}/reflections{tail}")

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "reflection_unavailable"


def test_a_user_without_a_project_role_is_refused(outsider_client, flow, card, reflection):
    base = f"/api/v1/flows/{flow['group_id']}/nodes/{card}/reflections"

    for tail in ("", "/summary", "/zip", f"/files/{reflection['file_id']}", f"/files/{reflection['file_id']}/after/download"):
        response = outsider_client.get(base + tail)

        assert response.status_code == 403


def test_a_worker_token_cannot_read_reflections(api_client, worker_token, flow, card):
    response = api_client(token=worker_token()).get(f"/api/v1/flows/{flow['group_id']}/nodes/{card}/reflections")

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "token_kind_not_allowed"
