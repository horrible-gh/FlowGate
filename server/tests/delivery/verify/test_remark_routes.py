"""Remarks on the cases of a scenario: list, add, resolve and open again."""
import pytest

from testkit import seed


@pytest.fixture
def remark(client, spec_ts):
    """The remark an administrator left on TC-001."""
    response = client.post(f"/api/v1/documents/{spec_ts['doc_id']}/test-spec/cases/TC-001/remarks",
                           json={"text": "the title is unclear"})
    assert response.status_code == 201, response.json()
    return response.json()["remark"]


def test_routes_refuse_an_anonymous_caller(anonymous_client):
    assert anonymous_client.get("/api/v1/documents/ts/test-spec/remarks").status_code == 401
    assert anonymous_client.post("/api/v1/documents/ts/test-spec/cases/TC-001/remarks", json={"text": "a"}).status_code == 401
    assert anonymous_client.patch("/api/v1/documents/ts/test-spec/remarks/r1", json={"state": "open"}).status_code == 401


def test_an_added_remark_is_open_and_belongs_to_a_person(client, spec_ts):
    response = client.post(f"/api/v1/documents/{spec_ts['doc_id']}/test-spec/cases/TC-001/remarks",
                           json={"text": "  the title is unclear  "})

    assert response.status_code == 201, response.json()
    remark = response.json()["remark"]
    assert response.json()["ok"] is True and remark["remark_id"]
    assert remark["case_id"] == "TC-001" and remark["text"] == "the title is unclear"
    assert remark["state"] == "open" and remark["phase"] == "case_write"
    assert remark["author"]["kind"] == "human"


def test_a_remark_on_the_scenario_is_listed_with_the_count_of_its_case(client, spec_ts, remark):
    response = client.get(f"/api/v1/documents/{spec_ts['doc_id']}/test-spec/remarks")

    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True and body["doc_id"] == spec_ts["doc_id"]
    assert [item["remark_id"] for item in body["remarks"]] == [remark["remark_id"]]
    assert body["counts"] == {"TC-1": {"open": 1, "resolved": 0}}


def test_the_list_can_be_narrowed_to_one_case(client, spec_ts, remark):
    other = client.get(f"/api/v1/documents/{spec_ts['doc_id']}/test-spec/remarks?case_id=TC-002")
    same = client.get(f"/api/v1/documents/{spec_ts['doc_id']}/test-spec/remarks?case_id=TC-001")

    assert other.status_code == 200 and other.json()["remarks"] == []
    assert same.status_code == 200 and len(same.json()["remarks"]) == 1


def test_a_resolved_remark_can_be_opened_again(client, spec_ts, remark):
    path = f"/api/v1/documents/{spec_ts['doc_id']}/test-spec/remarks/{remark['remark_id']}"

    resolved = client.patch(path, json={"state": "resolved"})
    reopened = client.patch(path, json={"state": "open"})

    assert resolved.status_code == 200 and resolved.json()["remark"]["state"] == "resolved"
    assert resolved.json()["remark"]["resolved_by"]
    assert reopened.status_code == 200 and reopened.json()["remark"]["state"] == "open"


def test_a_reply_can_be_set_without_changing_the_state(client, spec_ts, remark):
    response = client.patch(f"/api/v1/documents/{spec_ts['doc_id']}/test-spec/remarks/{remark['remark_id']}",
                            json={"ai_reply": "renamed\nthe case"})

    assert response.status_code == 200
    assert response.json()["remark"]["ai_reply"] == "renamed the case"
    assert response.json()["remark"]["state"] == "open"


@pytest.mark.parametrize("body", [{"text": ""}, {"text": "   "}, {"text": "a", "phase": "later"}])
def test_a_remark_that_does_not_validate_is_refused(client, spec_ts, body):
    response = client.post(f"/api/v1/documents/{spec_ts['doc_id']}/test-spec/cases/TC-001/remarks", json=body)

    assert response.status_code == 422
    assert response.json()["error"] == "invalid_remark"


def test_a_remark_without_text_is_a_validation_error(client, spec_ts):
    assert client.post(f"/api/v1/documents/{spec_ts['doc_id']}/test-spec/cases/TC-001/remarks", json={}).status_code == 422


def test_a_remark_on_an_unknown_case_is_not_found(client, spec_ts):
    response = client.post(f"/api/v1/documents/{spec_ts['doc_id']}/test-spec/cases/TC-777/remarks", json={"text": "a"})

    assert response.status_code == 404
    assert response.json()["error"] == "case_not_found"


@pytest.mark.parametrize("body", [{}, {"state": "later"}])
def test_an_update_without_a_valid_change_is_refused(client, spec_ts, remark, body):
    response = client.patch(f"/api/v1/documents/{spec_ts['doc_id']}/test-spec/remarks/{remark['remark_id']}", json=body)

    assert response.status_code == 422
    assert response.json()["error"] == "invalid_remark"


def test_an_update_of_an_unknown_remark_is_not_found(client, spec_ts):
    response = client.patch(f"/api/v1/documents/{spec_ts['doc_id']}/test-spec/remarks/missing", json={"state": "open"})

    assert response.status_code == 404
    assert response.json()["error"] == "remark_not_found"


def test_remarks_of_an_unknown_document_are_not_found(client):
    listed = client.get("/api/v1/documents/flowgate.none.0001.0001-TS/test-spec/remarks")
    added = client.post("/api/v1/documents/flowgate.none.0001.0001-TS/test-spec/cases/TC-001/remarks", json={"text": "a"})
    updated = client.patch("/api/v1/documents/flowgate.none.0001.0001-TS/test-spec/remarks/r1", json={"state": "open"})

    assert [listed.status_code, added.status_code, updated.status_code] == [404, 404, 404]


def test_remarks_of_a_document_that_is_not_a_scenario_are_refused(client, flow, admin_user):
    note = seed.documents.create_document(flow, admin_user, type_code="N")

    response = client.get(f"/api/v1/documents/{note['doc_id']}/test-spec/remarks")

    assert response.status_code == 422
    assert response.json()["error"] == "not_ts"


def test_a_user_without_a_project_role_is_refused(outsider_client, spec_ts, remark):
    listed = outsider_client.get(f"/api/v1/documents/{spec_ts['doc_id']}/test-spec/remarks")
    added = outsider_client.post(f"/api/v1/documents/{spec_ts['doc_id']}/test-spec/cases/TC-001/remarks", json={"text": "a"})
    updated = outsider_client.patch(
        f"/api/v1/documents/{spec_ts['doc_id']}/test-spec/remarks/{remark['remark_id']}", json={"state": "resolved"})

    for response in (listed, added, updated):
        assert response.status_code == 403


def test_a_token_bound_to_another_document_is_refused(api_client, worker_token, flow, admin_user, spec_ts, storage_root):
    from testkit.seed import delivery_verify

    other = delivery_verify.create_ts(flow, admin_user, delivery_verify.SPEC_BODY, title="Other")

    response = api_client(token=worker_token(other)).get(f"/api/v1/documents/{spec_ts['doc_id']}/test-spec/remarks")

    assert response.status_code == 403
    assert response.json()["error"] == "remark_scope_forbidden"
