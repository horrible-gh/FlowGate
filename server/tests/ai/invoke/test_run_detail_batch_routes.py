"""GET /ai-invoke/runs/details: many runs in one request, each item as the run's own route answers it."""
import logging

import pytest

from testkit import seed
from testkit.seed import ai_invoke as invoke_seed

START = "/api/v1/ai-invoke/start"
LOGGER = "flowgate.ai.invoke.routes"
UNKNOWN = "run-does-not-exist"


@pytest.fixture
def run_id(client, body, provider, provider_process, finished):
    """A run of ``document`` that has finished."""
    started = client.post(START, json=body())
    assert started.status_code == 200, started.json()
    finished(started.json()["run_id"])
    return started.json()["run_id"]


def warnings(caplog):
    return [record.getMessage() for record in caplog.records
            if record.name == LOGGER and record.levelno >= logging.WARNING]


def as_items(asked, singles):
    return [{"run_id": run_id, "status": single.status_code, "body": single.json()}
            for run_id, single in zip(asked, singles, strict=True)]


def test_items_keep_the_asked_order_and_equal_the_single_route(client, run_id):
    asked = ["run-missing-first", run_id, UNKNOWN]

    response = client.get("/api/v1/ai-invoke/runs/details", params={"run_id": asked})
    singles = [client.get(f"/api/v1/ai-invoke/{value}") for value in asked]

    assert response.status_code == 200
    assert [single.status_code for single in singles] == [404, 200, 404]
    assert response.json() == {"ok": True, "items": as_items(asked, singles)}


def test_a_run_of_another_project_is_refused_alone_and_logged_without_its_content(
        api_client, admin_user, run_id, document, provider, caplog):
    own_project = seed.projects.create_project(admin_user)
    caller = seed.users.create_user(
        project_roles=[{"project_id": own_project["project_id"], "role_id": "role_worker"}])
    own_document = seed.documents.create_document(seed.flows.create_flow(own_project), caller)
    asked = [run_id, invoke_seed.finished_run(own_document, caller)["run_id"], UNKNOWN]
    caller_client = api_client(caller)
    singles = [caller_client.get(f"/api/v1/ai-invoke/{value}") for value in asked]
    caplog.set_level(logging.WARNING, logger=LOGGER)
    caplog.clear()

    response = caller_client.get("/api/v1/ai-invoke/runs/details", params={"run_id": asked})

    assert response.status_code == 200
    items = response.json()["items"]
    assert [item["status"] for item in items] == [403, 200, 404]
    assert items == as_items(asked, singles)
    for content in (document["doc_id"], document["group_id"], document["title"], provider["name"]):
        assert content not in str(items[0]["body"])
    assert warnings(caplog) == [f"ai-invoke run details refused or failed: {run_id!r}=403, {UNKNOWN!r}=404"]


def test_one_to_twenty_ids_are_answered_and_readable_runs_leave_no_warning(client, document, admin_user, caplog):
    stored = invoke_seed.finished_run(document, admin_user)["run_id"]
    caplog.set_level(logging.WARNING, logger=LOGGER)

    none = client.get("/api/v1/ai-invoke/runs/details")
    most = client.get("/api/v1/ai-invoke/runs/details", params={"run_id": [stored] * 20})
    too_many = client.get("/api/v1/ai-invoke/runs/details", params={"run_id": [stored] * 21})

    assert none.status_code == 422 and too_many.status_code == 422
    assert most.status_code == 200
    assert [item["status"] for item in most.json()["items"]] == [200] * 20
    assert warnings(caplog) == []


def test_a_caller_who_is_not_signed_in_is_refused(api_client):
    response = api_client().get("/api/v1/ai-invoke/runs/details", params={"run_id": [UNKNOWN]})

    assert response.status_code == 401
