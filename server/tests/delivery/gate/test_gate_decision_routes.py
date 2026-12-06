"""Gate decision history, the cancel before a decision and the recovery routes on a run waiting at its gate,
and the manual remote sync of a Flow.

``gate_run`` starts ``R -> gate``; a confirm in hold mode needs no Git and finishes at once (200). The recovery
actions of a parked decision are in ``test_gate_publish.py``.
"""
import pytest

from flowgate.delivery.gate.decisions import repository as decisions

RECOVERY = {"request_id": "req-1", "expected_decision_version": 1}
RESOLVE = {**RECOVERY, "resolution": "abandon", "reason": "Pushed by hand", "evidence_version": 1,
           "evidence_refs": []}
CANCEL = {"request_id": "req-1", "expected_attempt_id": "attempt-1", "expected_settings_version": 0}


def current(client, run):
    response = client.get(f"/api/v1/flows/{run['flow_id']}/runs/current")
    assert response.status_code == 200, response.json()
    return response.json()["run"]


def gate_row(client, run):
    return next(row for row in current(client, run)["node_runs"] if row["node_key"] == run["gate"])


def cancel_body(client, run, request_id="cancel-1"):
    settings = client.get(f"/api/v1/flows/{run['flow_id']}/nodes/{run['gate']}/settings")
    assert settings.status_code == 200, settings.json()
    return {"request_id": request_id, "expected_attempt_id": gate_row(client, run)["attempt_id"],
            "expected_settings_version": settings.json()["settings_version"]}


def confirmed(client, run, request_id="confirm-1"):
    response = client.post(f"/api/v1/runs/{run['run_id']}/nodes/{run['gate']}/gate-decision",
                           json={"decision": "confirm", "request_id": request_id})
    assert response.status_code == 200, response.json()
    return response.json()["decision"]


def errors_of(response):
    assert response.status_code == 422, response.json()
    error = response.json()["error"]
    assert error["code"] == "invalid_request"
    return error["params"]["errors"]


def test_history_lists_the_gate_decision_as_the_latest(client, gate_run):
    run = gate_run()
    decision = confirmed(client, run)

    response = client.get(f"/api/v1/runs/{run['run_id']}/nodes/{run['gate']}/gate-decisions")

    assert response.status_code == 200, response.json()
    body = response.json()
    assert (body["flow_id"], body["run_id"], body["node_key"]) == (run["flow_id"], run["run_id"], run["gate"])
    assert [item["decision_id"] for item in body["items"]] == [decision["decision_id"]]
    assert body["latest"]["decision_id"] == decision["decision_id"] and body["next_cursor"] is None
    assert decision["status"] == "succeeded" and gate_row(client, run)["status"] == "done"


def test_history_of_an_undecided_gate_is_empty(client, gate_run):
    run = gate_run()

    response = client.get(f"/api/v1/runs/{run['run_id']}/nodes/{run['gate']}/gate-decisions", params={"limit": "1"})

    assert response.status_code == 200, response.json()
    assert (response.json()["items"], response.json()["latest"]) == ([], None)
    assert gate_row(client, run)["status"] == "open"


@pytest.mark.parametrize("params, field, reason", [
    ({"limit": "0"}, "limit", "not_in_range:1,200"),
    ({"limit": "201"}, "limit", "not_in_range:1,200"),
    ({"limit": "²"}, "limit", "not_in_range:1,200"),
    ({"cursor": "not-a-cursor"}, "cursor", "invalid_cursor"),
])
def test_history_page_outside_its_range_is_refused(client, gate_run, params, field, reason):
    run = gate_run()

    response = client.get(f"/api/v1/runs/{run['run_id']}/nodes/{run['gate']}/gate-decisions", params=params)

    assert errors_of(response) == [{"field": field, "reason": reason}]


def test_history_of_a_card_that_is_no_gate_is_not_found(client, gate_run):
    run = gate_run()

    response = client.get(f"/api/v1/runs/{run['run_id']}/nodes/{run['root']}/gate-decisions")

    assert response.status_code == 404, response.json()
    assert response.json()["error"]["code"] == "gate_node_not_found"


def test_decision_routes_of_a_flow_refuse_a_user_without_a_role(outsider_client, client, gate_run):
    run = gate_run()
    decision = confirmed(client, run)
    did = decision["decision_id"]

    history = outsider_client.get(f"/api/v1/runs/{run['run_id']}/nodes/{run['gate']}/gate-decisions")
    cancel = outsider_client.post(f"/api/v1/runs/{run['run_id']}/nodes/{run['gate']}/gate-cancel", json=CANCEL)
    retry = outsider_client.post(f"/api/v1/runs/{run['run_id']}/nodes/{run['gate']}/gate-decisions/{did}/retry", json=RECOVERY)
    abandon = outsider_client.post(f"/api/v1/runs/{run['run_id']}/nodes/{run['gate']}/gate-decisions/{did}/cancel", json=RECOVERY)
    resolve = outsider_client.post(f"/api/v1/runs/{run['run_id']}/nodes/{run['gate']}/gate-decisions/{did}/resolve", json=RESOLVE)

    assert [r.status_code for r in (history, cancel, retry, abandon, resolve)] == [403] * 5
    assert decisions.get(did)["status"] == "succeeded"


def test_decision_routes_refuse_an_anonymous_caller(anonymous_client):
    history = anonymous_client.get("/api/v1/runs/run-x/nodes/gate-1/gate-decisions")
    cancel = anonymous_client.post("/api/v1/runs/run-x/nodes/gate-1/gate-cancel", json=CANCEL)
    retry = anonymous_client.post("/api/v1/runs/run-x/nodes/gate-1/gate-decisions/d1/retry", json=RECOVERY)
    abandon = anonymous_client.post("/api/v1/runs/run-x/nodes/gate-1/gate-decisions/d1/cancel", json=RECOVERY)
    resolve = anonymous_client.post("/api/v1/runs/run-x/nodes/gate-1/gate-decisions/d1/resolve", json=RESOLVE)

    for response in (history, cancel, retry, abandon, resolve):
        assert response.status_code == 401
        assert response.json() == {"detail": "Not authenticated"}


def test_cancel_before_a_decision_records_it_and_stops_the_run(client, gate_run):
    run = gate_run()
    body = cancel_body(client, run)

    response = client.post(f"/api/v1/runs/{run['run_id']}/nodes/{run['gate']}/gate-cancel", json=body)

    assert response.status_code == 200, response.json()
    decision = response.json()["decision"]
    assert decision["status"] == "canceled"
    assert decisions.get(decision["decision_id"])["status"] == "canceled"
    assert current(client, run)["status"] in ("stopping", "idle")
    replay = client.post(f"/api/v1/runs/{run['run_id']}/nodes/{run['gate']}/gate-cancel", json=body)
    assert replay.status_code == 200, replay.json()
    assert replay.json()["decision"]["decision_id"] == decision["decision_id"]
    other = client.post(f"/api/v1/runs/{run['run_id']}/nodes/{run['gate']}/gate-cancel",
                        json={**body, "expected_settings_version": body["expected_settings_version"] + 1})
    assert other.status_code == 409 and other.json()["error"]["code"] == "gate_request_conflict"


def test_cancel_from_a_stale_screen_is_refused_and_writes_nothing(client, gate_run):
    run = gate_run()
    body = {**cancel_body(client, run), "expected_attempt_id": "attempt-old"}

    response = client.post(f"/api/v1/runs/{run['run_id']}/nodes/{run['gate']}/gate-cancel", json=body)

    assert response.status_code == 409, response.json()
    assert response.json()["error"]["code"] == "gate_context_changed"
    assert decisions.decisions_of_run(run["flow_id"], run["run_id"]) == []
    assert gate_row(client, run)["status"] == "open"


def test_cancel_of_a_card_that_is_no_gate_is_refused(client, gate_run):
    run = gate_run()

    response = client.post(f"/api/v1/runs/{run['run_id']}/nodes/{run['root']}/gate-cancel",
                           json=cancel_body(client, run))

    assert response.status_code == 409, response.json()
    assert response.json()["error"]["code"] == "node_not_gate"


@pytest.mark.parametrize("body, expected", [
    ({"request_id": "c1"}, [{"field": "expected_attempt_id", "reason": "required"},
                            {"field": "expected_settings_version", "reason": "required"}]),
    ({**CANCEL, "expected_settings_version": -1}, [{"field": "expected_settings_version", "reason": "not_a_version"}]),
    ([1], [{"field": "body", "reason": "not_an_object"}, {"field": "request_id", "reason": "required"},
           {"field": "expected_attempt_id", "reason": "required"},
           {"field": "expected_settings_version", "reason": "required"}]),
])
def test_cancel_request_fields_are_checked(client, gate_run, body, expected):
    run = gate_run()

    response = client.post(f"/api/v1/runs/{run['run_id']}/nodes/{run['gate']}/gate-cancel", json=body)

    assert errors_of(response) == expected


def test_recovery_of_a_decision_the_run_and_gate_do_not_hold_is_not_found(client, gate_run):
    run = gate_run()
    did = confirmed(client, run)["decision_id"]

    retry = client.post(f"/api/v1/runs/{run['run_id']}/nodes/{run['gate']}/gate-decisions/gd-missing/retry", json=RECOVERY)
    abandon = client.post(f"/api/v1/runs/{run['run_id']}/nodes/{run['gate']}/gate-decisions/gd-missing/cancel", json=RECOVERY)
    resolve = client.post(f"/api/v1/runs/{run['run_id']}/nodes/{run['gate']}/gate-decisions/gd-missing/resolve", json=RESOLVE)
    other_node = client.post(f"/api/v1/runs/{run['run_id']}/nodes/{run['root']}/gate-decisions/{did}/retry", json=RECOVERY)

    for response in (retry, abandon, resolve, other_node):
        assert response.status_code == 404, response.json()
        assert response.json()["error"]["code"] == "gate_decision_not_found"


def test_recovery_of_a_finished_decision_is_refused(client, gate_run):
    run = gate_run()
    did = confirmed(client, run)["decision_id"]
    version = decisions.get(did)["decision_version"]

    retry = client.post(f"/api/v1/runs/{run['run_id']}/nodes/{run['gate']}/gate-decisions/{did}/retry",
                        json={**RECOVERY, "expected_decision_version": version})
    abandon = client.post(f"/api/v1/runs/{run['run_id']}/nodes/{run['gate']}/gate-decisions/{did}/cancel",
                          json={**RECOVERY, "request_id": "req-2", "expected_decision_version": version})

    assert retry.status_code == 409 and retry.json()["error"]["code"] == "gate_decision_not_retryable"
    assert abandon.status_code == 409 and abandon.json()["error"]["code"] == "gate_decision_not_cancelable"
    assert decisions.get(did)["status"] == "succeeded"


@pytest.mark.parametrize("body, field, reason", [
    ({}, "request_id", "required"),
    ({"request_id": " r ", "expected_decision_version": 1}, "request_id", "invalid_format"),
    ({"request_id": "r", "expected_decision_version": -1}, "expected_decision_version", "not_a_version"),
])
def test_retry_request_fields_are_checked(client, gate_run, body, field, reason):
    run = gate_run()

    response = client.post(f"/api/v1/runs/{run['run_id']}/nodes/{run['gate']}/gate-decisions/gd-1/retry", json=body)

    assert {"field": field, "reason": reason} in errors_of(response)


@pytest.mark.parametrize("change, field, reason", [
    ({"resolution": "undo"}, "resolution", "not_in:effects_confirmed,abandon"),
    ({"reason": None}, "reason", "required"),
    ({"evidence_version": None}, "evidence_version", "required"),
    ({"evidence_refs": ["not a ref"]}, "evidence_refs", "invalid_format"),
])
def test_resolve_request_fields_are_checked(client, gate_run, change, field, reason):
    run = gate_run()

    response = client.post(f"/api/v1/runs/{run['run_id']}/nodes/{run['gate']}/gate-decisions/gd-1/resolve",
                           json={**RESOLVE, **change})

    assert errors_of(response) == [{"field": field, "reason": reason}]


def test_cancel_of_a_decision_needs_an_object_body(client, gate_run):
    run = gate_run()

    response = client.post(f"/api/v1/runs/{run['run_id']}/nodes/{run['gate']}/gate-decisions/gd-1/cancel", json=[1])

    assert errors_of(response) == [{"field": "body", "reason": "not_an_object"}]


def test_remote_sync_needs_a_target_branch(client, flow):
    response = client.post(f"/api/v1/groups/{flow['group_id']}/git/remote-sync", json={})

    assert errors_of(response) == [{"field": "target_branch", "reason": "required"}]


def test_remote_sync_without_git_is_refused(client, flow):
    response = client.post(f"/api/v1/groups/{flow['group_id']}/git/remote-sync", json={"target_branch": "main"})

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "invalid_state"


def test_remote_sync_refusals(anonymous_client, outsider_client, client, flow):
    anonymous = anonymous_client.post(f"/api/v1/groups/{flow['group_id']}/git/remote-sync", json={"target_branch": "main"})
    outsider = outsider_client.post(f"/api/v1/groups/{flow['group_id']}/git/remote-sync", json={"target_branch": "main"})
    unknown_flow = client.post("/api/v1/groups/none.0001/git/remote-sync", json={"target_branch": "main"})

    assert anonymous.status_code == 401
    assert outsider.status_code == 403
    assert unknown_flow.status_code == 404 and unknown_flow.json() == {"detail": "Resource not found"}
