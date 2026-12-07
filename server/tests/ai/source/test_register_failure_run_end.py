"""A run that ends after refused registrations: its binding failures are stored once each, with their axes."""
import pytest

from flowgate.ai.invoke import service as ai_invoke_service
from flowgate.ai.source import register_binding as binding
from flowgate.workspace.document.repository import register_context_failures as failures
from testkit import seed, wait
from testkit.fakes.ai_invoke import provider_process  # noqa: F401  (fixture)


@pytest.fixture
def ended_run(client, api_client, admin_user, storage_root, provider_process):
    """A run whose worker sends two review requests its own token may not make, then ends normally.

    The first names the run's document, the second another document of the Flow. Returns the run id, the token
    the worker used and the two refusals it got, once the run is over and its failures are stored.
    """
    project = seed.projects.create_project(admin_user)
    flow = seed.flows.create_flow(project)
    document = seed.documents.create_document(flow, admin_user, type_code="N", title="Billing plan", status="open")
    other = seed.documents.create_document(flow, admin_user, type_code="N", title="Other plan", status="open")
    seed.providers.register_provider(name="Probe CLI", kind="custom")
    seen = {"refusals": []}

    def work(run):
        seen.update(token_id=run["token_id"], raw_token=run["raw_token"])
        caller = api_client(token=run["raw_token"])
        for doc_id in (document["doc_id"], other["doc_id"]):
            seen["refusals"].append(caller.post("/api/v1/inbox", json={
                "action": "review", "project": project["project_id"], "doc_id": doc_id, "verdict": "pass",
                "findings": [], "dry_run": True}))

    provider_process.exits(0, work=work)
    response = client.post("/api/v1/ai-invoke/start", json={
        "project": project["project_id"], "module": flow.get("module") or "none",
        "group": flow["group_id"].rsplit(".", 1)[1], "doc_ref": document["doc_id"],
        "action_scope": "new", "mode": "single"})
    assert response.status_code == 200, response.json()
    seen["run_id"] = response.json()["run_id"]
    wait.until(lambda: failures.count_for_run(seen["run_id"]) >= 2, timeout=20,
               message="the failures of the run were not stored")
    wait.until(lambda: not ai_invoke_service.is_run_live(seen["run_id"]), timeout=20, message="the run did not end")
    return seen


def test_each_refused_registration_of_an_ended_run_is_stored_once_with_its_axes_and_the_hash_of_its_token(ended_run):
    details = [refusal.json()["error"]["details"] for refusal in ended_run["refusals"]]

    rows = failures.list_by_run(ended_run["run_id"])

    assert [refusal.status_code for refusal in ended_run["refusals"]] == [403, 403]
    assert [(row["correlation_id"], row["boundary"], row["axes_all_mismatches"]) for row in rows] == [
        (item["correlation_id"], "inbox", item["axes"]) for item in details]
    assert [row["axis_first_mismatch"] for row in rows] == [item["axis"] for item in details]
    assert {(row["status"], row["code"], row["reason"]) for row in rows} == {(403, "forbidden", "context_binding_mismatch")}
    assert {row["token_id_hash"] for row in rows} == {binding.token_id_hash(ended_run["token_id"])}
    assert ended_run["token_id"] not in str(rows) and ended_run["raw_token"] not in str(rows)
    assert failures.count_for_run(ended_run["run_id"]) == 2
