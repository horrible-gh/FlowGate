"""Evidence files of a scenario's cases: list, upload, preview and download."""
import pytest

from flowgate.delivery.gate import run_folders
from testkit.fakes.temp_folders import made_run_folders, no_default_temp  # noqa: F401 -- fixtures


def upload(client, doc, case_id="TC-001", kind="output", attempt="1", name="out.txt", data=b"hello\n"):
    return client.post(f"/api/v1/documents/{doc['doc_id']}/test-spec/cases/{case_id}/evidence",
                       files={"file": (name, data, "text/plain")}, data={"kind": kind, "attempt": attempt})


@pytest.fixture
def evidence(client, spec_ts):
    """The key of an output file an administrator attached to TC-001."""
    response = upload(client, spec_ts)
    assert response.status_code == 201, response.text
    listed = client.get(f"/api/v1/documents/{spec_ts['doc_id']}/test-spec/evidence").json()
    return listed["attachments"][0]["key"]


def test_routes_refuse_an_anonymous_caller(anonymous_client):
    files = {"file": ("a.txt", b"a", "text/plain")}

    assert anonymous_client.get("/api/v1/documents/ts/test-spec/evidence").status_code == 401
    assert anonymous_client.post("/api/v1/documents/ts/test-spec/cases/TC-001/evidence",
                                 files=files, data={"kind": "log", "attempt": "1"}).status_code == 401
    assert anonymous_client.get("/api/v1/documents/ts/test-spec/evidence/k/preview").status_code == 401
    assert anonymous_client.get("/api/v1/documents/ts/test-spec/evidence/k/download").status_code == 401


def test_a_scenario_without_files_lists_the_attempt_of_each_case(client, spec_ts):
    response = client.get(f"/api/v1/documents/{spec_ts['doc_id']}/test-spec/evidence")

    assert response.status_code == 200, response.text
    assert response.json() == {"ok": True, "attachments": [],
                               "cases": {"TC-001": {"attempt": 1, "pass_reason": None}}}


def test_an_uploaded_file_is_listed_under_its_case_and_kind(client, spec_ts, evidence):
    response = client.get(f"/api/v1/documents/{spec_ts['doc_id']}/test-spec/evidence?case_id=TC-001&kind=output")

    assert response.status_code == 200
    [item] = response.json()["attachments"]
    assert item["key"] == evidence and item["filename"] == "out.txt" and item["size"] == 6
    assert item["test_evidence"]["case_id"] == "TC-001" and item["test_evidence"]["kind"] == "output"
    assert item["test_evidence"]["attempt"] == 1


def test_a_large_file_is_kept_in_the_work_folder_of_the_flow(client, flow, spec_ts, no_default_temp, made_run_folders):
    root = run_folders.tmp_root(flow["project_id"], flow["group_id"])

    response = upload(client, spec_ts, data=b"x" * (1024 * 1024 + 1))

    assert response.status_code == 201, response.text
    assert [(folder.parent, folder.name.split("-")[0]) for folder in made_run_folders] == [(root, "upload")]
    assert list(root.iterdir()) == []


def test_the_list_can_be_narrowed_by_kind(client, spec_ts, evidence):
    response = client.get(f"/api/v1/documents/{spec_ts['doc_id']}/test-spec/evidence?kind=input")

    assert response.status_code == 200 and response.json()["attachments"] == []


def test_the_list_refuses_an_unknown_kind(client, spec_ts):
    assert client.get(f"/api/v1/documents/{spec_ts['doc_id']}/test-spec/evidence?kind=video").status_code == 422


def test_a_text_file_is_previewed_and_downloaded(client, spec_ts, evidence):
    preview = client.get(f"/api/v1/documents/{spec_ts['doc_id']}/test-spec/evidence/{evidence}/preview")
    download = client.get(f"/api/v1/documents/{spec_ts['doc_id']}/test-spec/evidence/{evidence}/download")

    assert preview.status_code == 200 and preview.json() == {"kind": "text", "text": "hello"}
    assert download.status_code == 200 and download.content == b"hello\n"


def test_a_file_that_is_not_listed_is_not_found(client, spec_ts):
    preview = client.get(f"/api/v1/documents/{spec_ts['doc_id']}/test-spec/evidence/missing/preview")
    download = client.get(f"/api/v1/documents/{spec_ts['doc_id']}/test-spec/evidence/missing/download")

    assert preview.status_code == 404
    assert download.status_code == 404


def test_an_upload_for_another_attempt_is_refused(client, spec_ts):
    response = upload(client, spec_ts, attempt="2")

    assert response.status_code == 409


def test_an_upload_of_an_unknown_kind_is_refused(client, spec_ts):
    assert upload(client, spec_ts, kind="video").status_code == 422


def test_an_upload_for_an_unknown_case_is_not_found(client, spec_ts):
    assert upload(client, spec_ts, case_id="TC-777").status_code == 404


def test_an_upload_without_a_file_is_a_validation_error(client, spec_ts):
    response = client.post(f"/api/v1/documents/{spec_ts['doc_id']}/test-spec/cases/TC-001/evidence",
                           data={"kind": "log", "attempt": "1"})

    assert response.status_code == 422


def test_files_of_an_executable_scenario_are_refused(client, legacy_ts):
    listed = client.get(f"/api/v1/documents/{legacy_ts['doc_id']}/test-spec/evidence")
    sent = upload(client, legacy_ts)

    assert listed.status_code == 422
    assert sent.status_code == 422


def test_files_of_an_unknown_document_are_not_found(client):
    assert client.get("/api/v1/documents/flowgate.none.0001.0001-TS/test-spec/evidence").status_code == 404


def test_files_of_a_document_that_is_not_a_scenario_are_not_found(client, flow, admin_user):
    from testkit import seed

    note = seed.documents.create_document(flow, admin_user, type_code="N")

    assert client.get(f"/api/v1/documents/{note['doc_id']}/test-spec/evidence").status_code == 404


def test_a_user_without_a_project_role_is_refused(outsider_client, spec_ts, evidence):
    listed = outsider_client.get(f"/api/v1/documents/{spec_ts['doc_id']}/test-spec/evidence")
    sent = upload(outsider_client, spec_ts)
    preview = outsider_client.get(f"/api/v1/documents/{spec_ts['doc_id']}/test-spec/evidence/{evidence}/preview")
    download = outsider_client.get(f"/api/v1/documents/{spec_ts['doc_id']}/test-spec/evidence/{evidence}/download")

    assert [r.status_code for r in (listed, sent, preview, download)] == [403, 403, 403, 403]


def test_a_token_bound_to_the_scenario_reads_its_files(api_client, worker_token, spec_ts, evidence):
    response = api_client(token=worker_token(spec_ts)).get(f"/api/v1/documents/{spec_ts['doc_id']}/test-spec/evidence")

    assert response.status_code == 200
    assert [item["key"] for item in response.json()["attachments"]] == [evidence]


def test_a_token_bound_to_another_document_is_refused(api_client, worker_token, flow, admin_user, spec_ts, storage_root):
    from testkit.seed import delivery_verify

    other = delivery_verify.create_ts(flow, admin_user, delivery_verify.SPEC_BODY, title="Other")

    response = api_client(token=worker_token(other)).get(f"/api/v1/documents/{spec_ts['doc_id']}/test-spec/evidence")

    assert response.status_code == 403
