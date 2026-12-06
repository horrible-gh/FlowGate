"""Test assets a specification lists: manifest, read and compare-and-swap edit."""
import hashlib

from testkit.seed import delivery_verify

PATH = "tests/data/sample.json"
EMPTY_HASH = hashlib.sha256(b"{}\n").hexdigest()


def test_routes_refuse_an_anonymous_caller(anonymous_client):
    assert anonymous_client.get("/api/v1/documents/ts/test-spec/assets").status_code == 401
    assert anonymous_client.get(f"/api/v1/documents/ts/test-spec/assets/{PATH}").status_code == 401
    assert anonymous_client.put(f"/api/v1/documents/ts/test-spec/assets/{PATH}",
                                json={"expected_hash": "h", "content": "c"}).status_code == 401


def test_manifest_lists_the_assets_of_the_specification_with_their_hashes(client, asset_ts):
    response = client.get(f"/api/v1/documents/{asset_ts['doc_id']}/test-spec/assets")

    assert response.status_code == 200, response.json()
    body = response.json()
    assert body["doc_id"] == asset_ts["doc_id"] and body["manifest_hash"]
    assert body["assets"] == [{"path": PATH, "content_hash": EMPTY_HASH, "role": "fixture", "kind": "fixture"}]
    assert body["basis_id"] is None and body["basis_valid"] is None


def test_manifest_of_a_specification_without_assets_is_empty(client, spec_ts, source_mirror):
    response = client.get(f"/api/v1/documents/{spec_ts['doc_id']}/test-spec/assets")

    assert response.status_code == 200
    assert response.json()["assets"] == []


def test_an_asset_is_read_with_its_hash_and_role(client, asset_ts):
    response = client.get(f"/api/v1/documents/{asset_ts['doc_id']}/test-spec/assets/{PATH}")

    assert response.status_code == 200, response.json()
    assert response.json() == {"path": PATH, "content": "{}\n", "content_hash": EMPTY_HASH, "role": "fixture"}


def test_an_asset_outside_the_specification_is_refused(client, asset_ts, source_mirror):
    delivery_verify.write_source(source_mirror, "tests/data/other.json", "{}\n")

    response = client.get(f"/api/v1/documents/{asset_ts['doc_id']}/test-spec/assets/tests/data/other.json")

    assert response.status_code == 403
    assert response.json()["error"] == "test_asset_not_allowlisted"


def test_a_listed_asset_that_is_not_on_disk_is_refused(client, flow, admin_user, source_mirror):
    ts = delivery_verify.create_ts(flow, admin_user, delivery_verify.SPEC_ASSET_BODY)

    response = client.get(f"/api/v1/documents/{ts['doc_id']}/test-spec/assets/{PATH}")

    assert response.status_code == 409
    assert response.json()["error"] == "test_asset_missing"


def test_an_edit_with_the_current_hash_replaces_the_file(client, asset_ts, source_mirror):
    response = client.put(f"/api/v1/documents/{asset_ts['doc_id']}/test-spec/assets/{PATH}",
                          json={"expected_hash": EMPTY_HASH, "content": '{"a": 1}\n'})

    assert response.status_code == 200, response.json()
    body = response.json()
    assert body["path"] == PATH and body["old_hash"] == EMPTY_HASH and body["results_stale"] is True
    assert body["content_hash"] == hashlib.sha256(b'{"a": 1}\n').hexdigest()
    assert (source_mirror / PATH).read_text(encoding="utf-8") == '{"a": 1}\n'


def test_an_edit_with_an_old_hash_is_refused_and_leaves_the_file(client, asset_ts, source_mirror):
    response = client.put(f"/api/v1/documents/{asset_ts['doc_id']}/test-spec/assets/{PATH}",
                          json={"expected_hash": "0" * 64, "content": "changed\n"})

    assert response.status_code == 409
    assert response.json()["error"] == "expected_hash_mismatch" and response.json()["current_hash"] == EMPTY_HASH
    assert (source_mirror / PATH).read_text(encoding="utf-8") == "{}\n"


def test_an_edit_that_changes_nothing_is_refused(client, asset_ts):
    response = client.put(f"/api/v1/documents/{asset_ts['doc_id']}/test-spec/assets/{PATH}",
                          json={"expected_hash": EMPTY_HASH, "content": "{}\n"})

    assert response.status_code == 409
    assert response.json()["error"] == "test_asset_unchanged"


def test_an_edit_of_an_asset_outside_the_specification_is_refused(client, asset_ts):
    response = client.put(f"/api/v1/documents/{asset_ts['doc_id']}/test-spec/assets/tests/data/other.json",
                          json={"expected_hash": EMPTY_HASH, "content": "x\n"})

    assert response.status_code == 403
    assert response.json()["error"] == "test_asset_not_allowlisted"


def test_an_edit_without_its_body_is_a_validation_error(client, asset_ts):
    assert client.put(f"/api/v1/documents/{asset_ts['doc_id']}/test-spec/assets/{PATH}", json={}).status_code == 422


def test_assets_of_an_unapproved_specification_are_refused(client, flow, admin_user, source_mirror):
    draft = delivery_verify.create_ts(flow, admin_user, delivery_verify.SPEC_ASSET_BODY, approved=False)

    response = client.get(f"/api/v1/documents/{draft['doc_id']}/test-spec/assets")

    assert response.status_code == 409
    assert response.json()["error"] == "doc_not_approved"


def test_assets_of_an_executable_scenario_are_refused(client, legacy_ts, source_mirror):
    response = client.get(f"/api/v1/documents/{legacy_ts['doc_id']}/test-spec/assets")

    assert response.status_code == 422
    assert response.json()["error"] == "legacy_ts_requires_execution"


def test_assets_of_an_unknown_document_are_not_found(client):
    response = client.get("/api/v1/documents/flowgate.none.0001.0001-TS/test-spec/assets")

    assert response.status_code == 404


def test_assets_are_refused_to_a_user_without_the_run_permission(outsider_client, asset_ts):
    listed = outsider_client.get(f"/api/v1/documents/{asset_ts['doc_id']}/test-spec/assets")
    read = outsider_client.get(f"/api/v1/documents/{asset_ts['doc_id']}/test-spec/assets/{PATH}")
    edited = outsider_client.put(f"/api/v1/documents/{asset_ts['doc_id']}/test-spec/assets/{PATH}",
                                 json={"expected_hash": EMPTY_HASH, "content": "x\n"})

    for response in (listed, read, edited):
        assert response.status_code == 403


def test_assets_are_refused_to_a_worker_token(api_client, worker_token, asset_ts):
    client = api_client(token=worker_token(asset_ts))

    listed = client.get(f"/api/v1/documents/{asset_ts['doc_id']}/test-spec/assets")
    read = client.get(f"/api/v1/documents/{asset_ts['doc_id']}/test-spec/assets/{PATH}")
    edited = client.put(f"/api/v1/documents/{asset_ts['doc_id']}/test-spec/assets/{PATH}",
                        json={"expected_hash": EMPTY_HASH, "content": "x\n"})

    for response in (listed, read, edited):
        assert response.status_code == 403 and response.json()["error"] == "user_session_required"
