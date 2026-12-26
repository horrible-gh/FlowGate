"""Routes of a finished run that only the database still holds, as after a server restart."""
import pytest

from flowgate.ai.invoke import service as ai_invoke_service
from testkit import ai_lifecycle, seed
from testkit.fakes import infra_db
from testkit.seed import ai_invoke as invoke_seed

START = "/api/v1/ai-invoke/start"
UNKNOWN = "run-does-not-exist"


def project_worker(project):
    return seed.users.create_user(project_roles=[{"project_id": project["project_id"], "role_id": "role_worker"}])


@pytest.fixture
def starter(project):
    """The project member who starts the run; not an administrator."""
    return project_worker(project)


@pytest.fixture
def stored_run(api_client, starter, body, provider, provider_process, finished):
    """The id of ``starter``'s finished run with a monitor card, gone from the server's memory."""
    started = api_client(starter).post(START, json=body())
    assert started.status_code == 200, started.json()
    run_id = started.json()["run_id"]
    invoke_seed.finished_review_loop(finished(run_id))
    ai_lifecycle.drain()
    ai_lifecycle.reset()
    assert ai_invoke_service.get_run_record(run_id) is None
    return run_id


def test_detail_follows_the_callers_permission_alone_and_in_a_batch(api_client, stored_run, viewer, outsider):
    asked = [stored_run, UNKNOWN]
    for person, statuses in ((viewer, [200, 404]), (outsider, [403, 404])):
        client = api_client(person)
        singles = [client.get(f"/api/v1/ai-invoke/{run_id}") for run_id in asked]
        batch = client.get("/api/v1/ai-invoke/runs/details", params={"run_id": asked})

        assert [single.status_code for single in singles] == statuses
        assert batch.status_code == 200
        assert batch.json()["items"] == [
            {"run_id": run_id, "status": single.status_code, "body": single.json()}
            for run_id, single in zip(asked, singles, strict=True)]
        if person is viewer:
            detail = singles[0].json()
            assert detail["run_id"] == stored_run and detail["status"] == "finished" and detail["persisted"] is True


def test_only_the_starter_removes_the_card(api_client, project, stored_run, starter):
    starter_client = api_client(starter)

    def cards():
        return [run["run_id"] for run in starter_client.get("/api/v1/ai-invoke/active-all").json()["runs"]]

    refused = api_client(project_worker(project)).delete(f"/api/v1/ai-invoke/runs/{stored_run}/card")
    listed = cards()
    removed = starter_client.delete(f"/api/v1/ai-invoke/runs/{stored_run}/card")

    assert refused.status_code == 403 and refused.json()["code"] == "run_card_forbidden"
    assert listed == [stored_run]
    assert removed.status_code == 200 and removed.json()["dismissed"] is True
    assert cards() == []


def test_pause_and_cancel_do_not_find_the_run_whoever_asks(api_client, stored_run, starter, viewer, outsider):
    for person in (starter, viewer, outsider):
        client = api_client(person)
        for action in ("pause", "cancel"):
            response = client.post(f"/api/v1/ai-invoke/{stored_run}/{action}")

            assert response.status_code == 404
            assert response.json() == {"detail": "Resource not found"}


def test_a_failed_lookup_leaves_the_next_one_working(client, store, document, admin_user):
    stored_run = invoke_seed.finished_run(document, admin_user)["run_id"]
    lookups = infra_db.lose_transaction(store, "FROM ai_invoke_runs WHERE ai_invoke_runs.run_id", times=1)

    failed = client.get(f"/api/v1/ai-invoke/{stored_run}")
    read = client.get(f"/api/v1/ai-invoke/{stored_run}")

    assert lookups.lost == 1 and failed.status_code in (500, 503)
    assert read.status_code == 200 and read.json()["run_id"] == stored_run
