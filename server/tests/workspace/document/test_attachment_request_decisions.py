"""A person's decision on AI attachment requests: one at a time and several in one call."""
import pytest

from testkit import seed
from testkit.seed import workspace_document_requests as requests_seed


@pytest.fixture
def pending(flow, document):
    return requests_seed.create_request(flow)


@pytest.fixture
def viewer_client(api_client, flow):
    viewer = seed.users.create_user(project_roles=[{"project_id": flow["project_id"], "role_id": "role_viewer"}])
    return api_client(viewer)


def test_rejecting_closes_the_request_and_drops_the_staged_file(client, pending, admin_user):
    response = client.post(f"/api/v1/attachment-requests/{pending['request_id']}/decision", json={"decision": "reject"})

    assert response.status_code == 200
    request = response.json()["request"]
    assert request["status"] == "rejected" and request["decided_by"] == admin_user["user_id"]
    assert client.get(f"/api/v1/attachment-requests/{pending['request_id']}/content").status_code == 410


def test_approving_registers_the_file_on_the_document(client, pending, document):
    response = client.post(f"/api/v1/attachment-requests/{pending['request_id']}/decision",
                           json={"decision": "approve", "expected_doc_id": document["doc_id"]})

    assert response.status_code == 200, response.json()
    request = response.json()["request"]
    assert request["status"] == "approved" and request["final_doc_id"] == document["doc_id"]
    assert request["final_filename"] == "report.md" and request["decision"] == "keep_both"


def test_a_decided_request_cannot_be_decided_again(client, pending):
    path = f"/api/v1/attachment-requests/{pending['request_id']}/decision"
    client.post(path, json={"decision": "reject"})

    response = client.post(path, json={"decision": "reject"})

    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "attachment_request_already_decided" and error["details"]["current_status"] == "rejected"


def test_deciding_needs_update_access_to_the_project(viewer_client, pending):
    response = viewer_client.post(f"/api/v1/attachment-requests/{pending['request_id']}/decision",
                                  json={"decision": "reject"})

    assert response.status_code == 403
    assert response.json()["error"]["details"]["permission"] == "project.document.update"


@pytest.mark.parametrize("body, code", [
    ({"decision": "maybe"}, "attachment_request_invalid_decision"),
    ({"decision": "reject", "extra": 1}, "attachment_request_invalid"),
    ({"decision": "approve"}, "attachment_request_invalid"),
    ({"decision": "approve", "expected_doc_id": "x", "conflict": "overwrite"}, "attachment_request_invalid"),
    ({"decision": "approve", "expected_doc_id": "x", "conflict": "merge"}, "attachment_request_invalid"),
    (["reject"], "attachment_request_invalid"),
])
def test_a_malformed_decision_is_refused(client, pending, body, code):
    response = client.post(f"/api/v1/attachment-requests/{pending['request_id']}/decision", json=body)

    assert response.status_code == 422 and response.json()["error"]["code"] == code


def test_deciding_an_unknown_request_is_not_found(client):
    response = client.post("/api/v1/attachment-requests/aur_" + "0" * 24 + "/decision", json={"decision": "reject"})

    assert response.status_code == 404, response.json()


def test_approving_into_a_document_of_another_flow_is_refused(client, pending, admin_user):
    other_flow = seed.flows.create_flow(seed.projects.create_project(admin_user))
    stranger = seed.documents.create_document(other_flow, admin_user)

    response = client.post(f"/api/v1/attachment-requests/{pending['request_id']}/decision",
                           json={"decision": "approve", "expected_doc_id": stranger["doc_id"]})

    assert response.status_code == 409 and response.json()["error"]["code"] == "attachment_target_changed"


def test_overwriting_a_file_that_is_not_there_is_refused(client, pending, document):
    response = client.post(f"/api/v1/attachment-requests/{pending['request_id']}/decision",
                           json={"decision": "approve", "expected_doc_id": document["doc_id"],
                                 "conflict": "overwrite", "expected_existing_sha256": "0" * 64})

    assert response.status_code == 409 and response.json()["error"]["code"] == "attachment_existing_changed"


def test_approving_without_the_staged_file_is_gone(client, pending, document):
    requests_seed.drop_staged_file(pending)

    response = client.post(f"/api/v1/attachment-requests/{pending['request_id']}/decision",
                           json={"decision": "approve", "expected_doc_id": document["doc_id"]})

    assert response.status_code == 410 and response.json()["error"]["code"] == "attachment_request_file_missing"


def test_bulk_reject_decides_every_listed_request(client, flow, document):
    rows = [requests_seed.create_request(flow, filename=f"{name}.md") for name in ("one", "two")]

    response = client.post("/api/v1/attachment-requests/decisions", json={
        "decision": "reject", "items": [{"request_id": row["request_id"]} for row in rows]})

    assert response.status_code == 200
    body = response.json()
    assert body["counts"] == {"done": 2, "skipped": 0, "failed": 0}
    assert {r["request"]["status"] for r in body["results"]} == {"rejected"}


def test_bulk_approval_skips_a_same_name_file_and_a_decided_request(client, flow, document, pending):
    same_name = requests_seed.create_request(flow)
    decided = requests_seed.create_request(flow, filename="decided.md")
    client.post(f"/api/v1/attachment-requests/{decided['request_id']}/decision", json={"decision": "reject"})
    items = [{"request_id": row["request_id"], "expected_doc_id": document["doc_id"]}
             for row in (pending, same_name, decided)]

    response = client.post("/api/v1/attachment-requests/decisions", json={"decision": "approve", "items": items})

    assert response.status_code == 200, response.json()
    outcomes = {r["request_id"]: r for r in response.json()["results"]}
    assert outcomes[pending["request_id"]]["outcome"] == "done"
    assert outcomes[same_name["request_id"]]["error"]["code"] == "attachment_name_conflict"
    assert outcomes[same_name["request_id"]]["outcome"] == "skipped"
    assert outcomes[decided["request_id"]]["outcome"] == "skipped"


def test_bulk_decision_reports_a_refused_item_as_failed(viewer_client, pending):
    response = viewer_client.post("/api/v1/attachment-requests/decisions", json={
        "decision": "reject", "items": [{"request_id": pending["request_id"]}, {"request_id": "nope"}]})

    assert response.status_code == 200
    results = response.json()["results"]
    assert [(r["outcome"], r["status"]) for r in results] == [("failed", 403), ("failed", 404)]


@pytest.mark.parametrize("body, code", [
    ({"decision": "reject", "items": []}, "attachment_request_invalid"),
    ({"decision": "keep", "items": [{"request_id": "x"}]}, "attachment_request_invalid_decision"),
    ({"decision": "approve", "items": [{"request_id": "x"}]}, "attachment_request_invalid"),
    ({"decision": "reject", "items": [{"request_id": "x", "note": "n"}]}, "attachment_request_invalid"),
    ({"decision": "reject", "items": [{"request_id": f"r{n}"} for n in range(101)]}, "attachment_request_too_many"),
    (None, "attachment_request_invalid"),
])
def test_a_malformed_bulk_decision_is_refused(client, body, code):
    response = client.post("/api/v1/attachment-requests/decisions", json=body)

    assert response.status_code == 422 and response.json()["error"]["code"] == code


def test_bulk_decision_needs_a_signed_in_user(api_client):
    response = api_client().post("/api/v1/attachment-requests/decisions", json={"decision": "reject", "items": []})

    assert response.status_code == 401
