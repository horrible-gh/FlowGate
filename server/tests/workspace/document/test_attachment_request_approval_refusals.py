"""An approval refused by its target, its staged file or the copy, and the approval that overwrites a file."""
import hashlib

import pytest

from testkit.fakes.workspace_document_requests import broken_bulk_lookup, failing_copy  # noqa: F401 -- fixtures
from testkit.seed import delivery_gate
from testkit.seed import workspace_document_requests as requests_seed

ORIGINAL = b"hello report\n"
ORIGINAL_SHA = hashlib.sha256(ORIGINAL).hexdigest()


@pytest.fixture
def pending(flow, document):
    return requests_seed.create_request(flow, data=ORIGINAL)


@pytest.fixture
def card_flow(flow, admin_user):
    """``flow`` with a confirmed ``R -> gate`` revision: the R card holds the root document."""
    return {**flow, **delivery_gate.gate_flow(flow, admin_user)}


def approve(client, row, doc_id, **extra):
    return client.post(f"/api/v1/attachment-requests/{row['request_id']}/decision",
                       json={"decision": "approve", "expected_doc_id": doc_id, **extra})


def stored(client, row):
    return client.get(f"/api/v1/attachment-requests/{row['request_id']}").json()["request"]


def code_of(response):
    return response.json()["error"]["code"]


def test_overwriting_replaces_the_flow_file_of_the_same_name(client, flow, document, pending):
    assert approve(client, pending, document["doc_id"]).status_code == 200
    newer = requests_seed.create_request(flow, data=b"newer report\n")

    response = approve(client, newer, document["doc_id"], conflict="overwrite", expected_existing_sha256=ORIGINAL_SHA)

    assert response.status_code == 200, response.json()
    request = response.json()["request"]
    assert request["status"] == "approved" and request["decision"] == "overwrite"
    assert request["final_filename"] == "report.md" and request["final_doc_id"] == document["doc_id"]


def test_overwriting_a_flow_file_that_changed_since_it_was_seen_is_refused(client, flow, document, pending):
    assert approve(client, pending, document["doc_id"]).status_code == 200
    newer = requests_seed.create_request(flow, data=b"newer report\n")

    response = approve(client, newer, document["doc_id"], conflict="overwrite", expected_existing_sha256="0" * 64)

    assert response.status_code == 409 and code_of(response) == "attachment_existing_changed"
    assert stored(client, newer)["status"] == "pending"


def test_overwriting_a_card_file_whose_name_differs_only_in_case_is_refused(client, card_flow):
    key, root = card_flow["root"], card_flow["root_doc"]
    first = requests_seed.create_request(card_flow, filename="Report.md", data=ORIGINAL, node_key=key,
                                         target={"node_key": key})
    assert approve(client, first, root).status_code == 200
    second = requests_seed.create_request(card_flow, filename="report.md", node_key=key, target={"node_key": key})

    response = approve(client, second, root, conflict="overwrite", expected_existing_sha256=ORIGINAL_SHA)

    assert response.status_code == 409 and code_of(response) == "attachment_overwrite_case_mismatch"


def test_approving_a_staged_file_changed_after_the_request_is_refused(client, pending, document):
    requests_seed.tamper_staged_file(pending, b"changed bytes\n")

    response = approve(client, pending, document["doc_id"])

    assert response.status_code == 409 and code_of(response) == "attachment_request_file_changed"
    assert stored(client, pending)["status"] == "pending"


def test_approving_into_a_full_document_is_refused(client, flow, document, pending):
    saved = client.put(f"/api/v1/projects/{flow['project_id']}/attachment-request-settings",
                       json={"overrides": {"max_attachments_per_doc": 1}})
    assert saved.status_code == 200 and approve(client, pending, document["doc_id"]).status_code == 200
    second = requests_seed.create_request(flow, filename="second.md")

    response = approve(client, second, document["doc_id"])

    assert response.status_code == 409 and code_of(response) == "attachment_doc_full"


@pytest.mark.parametrize("how, status, code", [
    ("archived", 409, "attachment_target_not_mutable"),
    ("deleted", 404, "attachment_target_flow_not_found"),
])
def test_approving_into_a_closed_flow_is_refused(client, flow, document, pending, how, status, code):
    requests_seed.close_flow(flow, how)

    response = approve(client, pending, document["doc_id"])

    assert response.status_code == status and code_of(response) == code


@pytest.mark.parametrize("error, status, code", [
    (PermissionError("the file is open elsewhere"), 409, "attachment_file_busy"),
    (OSError("no space left on device"), 500, "attachment_request_approve_failed"),
])
def test_a_copy_that_fails_leaves_the_request_pending(client, pending, document, failing_copy, error, status, code):
    failing_copy(error)

    response = approve(client, pending, document["doc_id"])

    assert response.status_code == status and code_of(response) == code
    assert stored(client, pending)["status"] == "pending"


def test_a_bulk_item_that_fails_unexpectedly_is_reported_as_failed(client, pending, document, broken_bulk_lookup):
    broken_bulk_lookup()

    response = client.post("/api/v1/attachment-requests/decisions", json={
        "decision": "approve", "items": [{"request_id": pending["request_id"], "expected_doc_id": document["doc_id"]}]})

    assert response.status_code == 200
    [result] = response.json()["results"]
    assert (result["outcome"], result["status"]) == ("failed", 500)
    assert result["error"]["code"] == "attachment_request_decision_failed"


def test_reading_a_request_whose_staging_folder_is_a_link_is_refused(client, pending, tmp_path):
    requests_seed.link_staged_dir(pending, tmp_path / "moved")

    response = client.get(f"/api/v1/attachment-requests/{pending['request_id']}/content")

    assert response.status_code == 403 and code_of(response) == "attachment_request_storage_outside_root"
