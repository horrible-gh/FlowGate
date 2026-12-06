"""POST /projects/{id}/ai-connection-tests/{test_id}/cancel: stopping a test and the races around it."""
import pytest

from testkit.seed import ai_providers as provider_seed

PROJECT = "/api/v1/projects/{}/ai-connection-tests"


def test_cancel_stops_a_running_test_and_frees_the_provider(client, base, project, provider, connection_transport,
                                                           start, running, settled):
    connection_transport.holds()
    started = start(provider)
    connection_transport.wait_entered()
    running(started["test_id"])

    response = client.post(f"/api/v1/projects/{project['project_id']}/ai-connection-tests/{started['test_id']}/cancel")

    assert response.status_code == 200
    assert response.json() == {"test_id": started["test_id"], "lifecycle": "cancelled", "result": None}
    done = settled(started["test_id"])
    assert (done["lifecycle"], done["result"], done["reason_code"]) == ("cancelled", None, "cancelled_by_user")
    assert done["finished_at"]
    assert connection_transport.calls[0]["handle"].cancelled is True
    assert client.post(base, json={"provider_id": provider["id"]}).status_code == 202


def test_cancel_of_a_pending_test_ends_it_without_a_worker(client, base, project, provider):
    row = provider_seed.connection_test_row(project, provider, lifecycle="pending")

    response = client.post(f"{base}/{row['evaluation_id']}/cancel")

    assert response.status_code == 200 and response.json()["lifecycle"] == "cancelled"
    body = client.get(f"{base}/{row['evaluation_id']}").json()
    assert (body["lifecycle"], body["reason_code"], body["started_at"]) == ("cancelled", "cancelled_by_user", None)


def test_cancel_of_an_unknown_test_is_not_found(client, base):
    response = client.post(f"{base}/aiev_nosuchtest/cancel")

    assert response.status_code == 404
    assert response.json() == {"error": {"code": "connection_test_not_found",
                                         "message": "Connection test not found."}}


def test_cancel_of_a_test_of_another_project_is_not_found(client, other_project, project, provider):
    row = provider_seed.connection_test_row(project, provider, lifecycle="running")

    response = client.post(f"{PROJECT.format(other_project['project_id'])}/{row['evaluation_id']}/cancel")

    assert response.status_code == 404 and response.json()["error"]["code"] == "connection_test_not_found"
    assert client.get(f"{PROJECT.format(project['project_id'])}/{row['evaluation_id']}").json()["lifecycle"] == "running"


@pytest.mark.parametrize("lifecycle, fields", [
    ("completed", {"verdict": "suitable"}),
    ("failed", {"reason_code": "timeout"}),
    ("cancelled", {"reason_code": "cancelled_by_user"}),
])
def test_cancel_of_a_test_that_already_ended_is_refused_and_changes_nothing(client, base, project, provider,
                                                                            lifecycle, fields):
    row = provider_seed.connection_test_row(project, provider, lifecycle=lifecycle, **fields)

    response = client.post(f"{base}/{row['evaluation_id']}/cancel")

    assert response.status_code == 409
    assert response.json() == {"error": {"code": "connection_test_not_cancellable",
                                         "message": "Connection test not cancellable."}}
    body = client.get(f"{base}/{row['evaluation_id']}").json()
    assert (body["lifecycle"], body["reason_code"]) == (lifecycle, fields.get("reason_code"))


def test_cancel_without_a_session_is_refused(api_client, base, project, provider):
    row = provider_seed.connection_test_row(project, provider, lifecycle="running")

    response = api_client().post(f"{base}/{row['evaluation_id']}/cancel")

    assert response.status_code == 401


@pytest.mark.parametrize("member", ["viewer", "outsider"])
def test_cancel_by_a_user_without_edit_permission_is_refused(api_client, client, base, project, provider, request,
                                                             member):
    row = provider_seed.connection_test_row(project, provider, lifecycle="running")

    response = api_client(request.getfixturevalue(member)).post(f"{base}/{row['evaluation_id']}/cancel")

    assert response.status_code == 403 and response.json() == {"detail": "Forbidden"}
    assert client.get(f"{base}/{row['evaluation_id']}").json()["lifecycle"] == "running"


def test_cancel_in_an_unknown_project_is_not_found(client):
    response = client.post(f"{PROJECT.format('noproject')}/aiev_x/cancel")

    assert response.status_code == 404 and response.json() == {"detail": "Resource not found"}


@pytest.mark.parametrize("late_outcome", ["answers", "timeout", "transport_failed"])
def test_cancel_wins_over_an_outcome_that_arrives_after_it(client, base, provider, connection_transport, start,
                                                           running, late_outcome):
    connection_transport.holds(ignore_cancel=True, then="ok" if late_outcome == "answers" else late_outcome)
    started = start(provider)
    connection_transport.wait_entered()
    running(started["test_id"])
    assert client.post(f"{base}/{started['test_id']}/cancel").status_code == 200
    assert client.get(f"{base}/{started['test_id']}").json()["lifecycle"] == "cancelled"

    # The transport now hands its late outcome to the worker; finish() returns once the worker has ended.
    connection_transport.finish()

    assert connection_transport.outcomes == ["ok" if late_outcome == "answers" else late_outcome]
    done = client.get(f"{base}/{started['test_id']}").json()
    assert (done["lifecycle"], done["result"], done["reason_code"]) == ("cancelled", None, "cancelled_by_user")
    assert done["finished_at"]


@pytest.mark.parametrize("outcome", ["answers", "timeout"])
def test_an_outcome_that_arrived_first_wins_over_a_late_cancel(client, base, provider, connection_transport, start,
                                                               settled, outcome):
    if outcome == "answers":
        connection_transport.answers()
    else:
        connection_transport.fails("timeout")
    started = start(provider)
    finished = settled(started["test_id"])

    response = client.post(f"{base}/{started['test_id']}/cancel")

    assert response.status_code == 409 and response.json()["error"]["code"] == "connection_test_not_cancellable"
    assert client.get(f"{base}/{started['test_id']}").json()["lifecycle"] == finished["lifecycle"]
    assert finished["lifecycle"] == ("completed" if outcome == "answers" else "failed")


def test_a_cancelled_outcome_of_the_transport_ends_the_test_as_cancelled(provider, connection_transport, start,
                                                                         settled):
    connection_transport.fails("cancelled")

    done = settled(start(provider)["test_id"])

    assert (done["lifecycle"], done["result"], done["reason_code"]) == ("cancelled", None, "cancelled_by_user")
