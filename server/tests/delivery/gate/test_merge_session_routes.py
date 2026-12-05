"""Group merge-session routes (conflicts, resolve, review, recovery): access, request checks and unknown sessions."""
import uuid

import pytest

APPROVE = {"attempt_id": str(uuid.uuid4()), "review_fingerprint": "f" * 64}
REJECT = {"reason": "Keep the older wording", "provider_id": "p1", "provider_pinned": True}
MESSAGE = {"message": "Explain the change", "provider_id": "p1", "provider_pinned": True}
RECOVERY = {"request_id": str(uuid.uuid4()), "recovery_version": "1", "approval_attempt_id": None}
PLAN = {"schema_version": "1", "base_fingerprint": "f" * 64}


def test_merge_session_routes_refuse_a_user_without_a_project_role(outsider_client, flow):
    assert outsider_client.get(f"/api/v1/groups/{flow['group_id']}/git/merge/1/conflicts").status_code == 403
    assert outsider_client.post(f"/api/v1/groups/{flow['group_id']}/git/merge/1/resolve", json={}).status_code == 403
    assert outsider_client.post(f"/api/v1/groups/{flow['group_id']}/git/merge/1/hold").status_code == 403
    assert outsider_client.post(f"/api/v1/groups/{flow['group_id']}/git/merge/1/abort").status_code == 403
    assert outsider_client.post(f"/api/v1/groups/{flow['group_id']}/git/merge/1/tr-commit").status_code == 403
    assert outsider_client.get(f"/api/v1/groups/{flow['group_id']}/git/merge/1/review").status_code == 403
    assert outsider_client.get(f"/api/v1/groups/{flow['group_id']}/git/merge/1/review-diff", params={"path": "a.txt"}).status_code == 403
    assert outsider_client.get(f"/api/v1/groups/{flow['group_id']}/git/merge/1/recovery").status_code == 403
    assert outsider_client.post(f"/api/v1/groups/{flow['group_id']}/git/merge/1/recovery/retry", json=RECOVERY).status_code == 403
    assert outsider_client.post(f"/api/v1/groups/{flow['group_id']}/git/merge/1/recovery/abort", json=RECOVERY).status_code == 403
    assert outsider_client.post(f"/api/v1/groups/{flow['group_id']}/git/merge/1/approve", json=APPROVE).status_code == 403
    assert outsider_client.post(f"/api/v1/groups/{flow['group_id']}/git/merge/1/reject", json=REJECT).status_code == 403
    assert outsider_client.post(f"/api/v1/groups/{flow['group_id']}/git/merge/1/review-message", json=MESSAGE).status_code == 403


def test_force_cleanup_is_for_administrators_only(member_client, flow, project):
    preview = member_client.get(f"/api/v1/groups/{flow['group_id']}/git/merge/1/force-cleanup")
    cleanup = member_client.post(f"/api/v1/groups/{flow['group_id']}/git/merge/1/force-cleanup")
    failures = member_client.get(f"/api/v1/projects/{project['project_id']}/git/merge-abort-failures")

    assert preview.status_code == 403
    assert preview.json()["error"]["message"] == "administrator only"
    assert cleanup.status_code == 403
    assert cleanup.json()["error"]["message"] == "administrator only"
    assert failures.status_code == 403
    assert failures.json()["error"]["message"] == "administrator only"


def test_merge_session_routes_refuse_an_anonymous_caller(anonymous_client, flow):
    assert anonymous_client.get(f"/api/v1/groups/{flow['group_id']}/git/merge/1/conflicts").status_code == 401
    assert anonymous_client.post(f"/api/v1/groups/{flow['group_id']}/git/merge/1/abort").status_code == 401
    assert anonymous_client.post(f"/api/v1/groups/{flow['group_id']}/git/merge/1/approve", json=APPROVE).status_code == 401


def test_worker_routes_refuse_a_person_session(client, flow):
    resolve = client.post(f"/api/v1/groups/{flow['group_id']}/git/merge/1/resolve-token", json={})
    plan = client.post(f"/api/v1/groups/{flow['group_id']}/git/merge/1/write-plan-token", json=PLAN)

    assert resolve.status_code == 403
    assert resolve.json()["error"]["code"] == "conflict_token_required"
    assert plan.status_code == 403
    assert plan.json()["error"]["code"] == "conflict_token_required"


def test_worker_routes_refuse_an_anonymous_caller(anonymous_client, flow):
    assert anonymous_client.post(f"/api/v1/groups/{flow['group_id']}/git/merge/1/resolve-token", json={}).status_code == 401
    assert anonymous_client.post(f"/api/v1/groups/{flow['group_id']}/git/merge/1/write-plan-token", json=PLAN).status_code == 401


def test_merge_id_must_be_a_number(client, flow):
    assert client.get(f"/api/v1/groups/{flow['group_id']}/git/merge/abc/conflicts").status_code == 422
    assert client.post(f"/api/v1/groups/{flow['group_id']}/git/merge/abc/hold").status_code == 422
    assert client.get(f"/api/v1/groups/{flow['group_id']}/git/merge/abc/review").status_code == 422


@pytest.mark.parametrize("body, status, code", [
    ({**APPROVE, "attempt_id": "not-a-uuid"}, 400, "invalid_attempt_id"),
])
def test_approve_checks_the_attempt_id(client, flow, body, status, code):
    response = client.post(f"/api/v1/groups/{flow['group_id']}/git/merge/1/approve", json=body)

    assert response.status_code == status
    assert response.json()["error"]["code"] == code


@pytest.mark.parametrize("body, status, code", [
    ({**REJECT, "reason": ""}, 400, "invalid_reason"),
    ({**REJECT, "provider_pinned": False}, 422, "provider_not_pinned"),
])
def test_reject_checks_reason_and_provider(client, flow, body, status, code):
    response = client.post(f"/api/v1/groups/{flow['group_id']}/git/merge/1/reject", json=body)

    assert response.status_code == status
    assert response.json()["error"]["code"] == code


def test_review_message_needs_a_pinned_provider(client, flow):
    response = client.post(f"/api/v1/groups/{flow['group_id']}/git/merge/1/review-message",
                           json={**MESSAGE, "provider_pinned": False})

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "provider_not_pinned"


@pytest.mark.parametrize("body, code", [
    ({**RECOVERY, "request_id": "x"}, "invalid_request_id"),
    ({**RECOVERY, "approval_attempt_id": "y"}, "invalid_attempt_id"),
])
def test_recovery_checks_its_ids(client, flow, body, code):
    response = client.post(f"/api/v1/groups/{flow['group_id']}/git/merge/1/recovery/retry", json=body)

    assert response.status_code == 400
    assert response.json()["error"]["code"] == code


def test_request_bodies_are_validated(client, flow):
    assert client.post(f"/api/v1/groups/{flow['group_id']}/git/merge/1/resolve", json={"files": [], "unknown": 1}).status_code == 422
    assert client.post(f"/api/v1/groups/{flow['group_id']}/git/merge/1/approve", json={}).status_code == 422
    assert client.post(f"/api/v1/groups/{flow['group_id']}/git/merge/1/reject", json={"reason": "x"}).status_code == 422
    assert client.post(f"/api/v1/groups/{flow['group_id']}/git/merge/1/review-message", json={"message": "x"}).status_code == 422
    assert client.post(f"/api/v1/groups/{flow['group_id']}/git/merge/1/recovery/abort", json={}).status_code == 422
    assert client.get(f"/api/v1/groups/{flow['group_id']}/git/merge/1/review-diff").status_code == 422


def test_unknown_merge_session_is_not_found(client, flow):
    conflicts = client.get(f"/api/v1/groups/{flow['group_id']}/git/merge/987654/conflicts")
    review = client.get(f"/api/v1/groups/{flow['group_id']}/git/merge/987654/review")
    abort = client.post(f"/api/v1/groups/{flow['group_id']}/git/merge/987654/abort")

    assert conflicts.status_code == 404, conflicts.json()
    assert conflicts.json()["ok"] is False
    assert review.status_code == 404, review.json()
    assert review.json()["ok"] is False
    assert abort.status_code == 404, abort.json()
    assert abort.json()["ok"] is False
