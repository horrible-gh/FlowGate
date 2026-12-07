"""How a run ends: the transition table of a single run over the provider process's ending.

running -> finished, with the end reason and outcome the process ending decides; startup failures
fall through to the next provider; a run that produced nothing is retried on the same provider;
cancel moves a live run to cancelling and then finished, and leaves a finished run alone.
"""
import pytest

from flowgate.ai.invoke import service as ai_invoke_service
from testkit import seed, wait
from testkit.seed import ai_invoke as invoke_seed

START = "/api/v1/ai-invoke/start"


def script(process, ending, flow, owner):
    """Queue one process ending by name; ``*_with_result`` endings register a document first."""
    def result(run):
        invoke_seed.register_result(flow, owner, run)
    steps = {
        "exit_0_with_result": lambda: process.exits(0, work=result),
        "exit_0": lambda: process.exits(0),
        "exit_3_late": lambda: process.exits(3),
        "exit_3_late_with_result": lambda: process.exits(3, work=result),
        "timeout": lambda: process.times_out(),
        "timeout_with_result": lambda: process.times_out(work=result),
        "spawn_failed": lambda: process.fails_to_start("command not found"),
        "exit_1_fast": lambda: process.exits(1, fast=True),
    }
    steps[ending]()


@pytest.mark.parametrize("ending, end_reason, outcome, exit_code, succeeded", [
    ("exit_0_with_result", "exited", "complete", 0, True),
    ("exit_0", "exited", "none", 0, False),
    ("exit_3_late", "exited", "none", 3, False),
    ("exit_3_late_with_result", "exited", "complete", 3, True),
    ("timeout", "timeout", "none", None, False),
    ("timeout_with_result", "timeout", "complete", None, False),
    ("spawn_failed", "all_providers_failed", "none", None, False),
    ("exit_1_fast", "all_providers_failed", "none", 1, False),
])
def test_process_ending_decides_how_the_run_ends(client, body, flow, admin_user, provider, provider_process,
                                                 finished, ending, end_reason, outcome, exit_code, succeeded):
    script(provider_process, ending, flow, admin_user)

    started = client.post(START, json=body())
    assert started.status_code == 200, started.json()
    detail = finished(started.json()["run_id"])

    response = client.get(f"/api/v1/ai-invoke/{started.json()['run_id']}")
    assert response.status_code == 200
    shown = response.json()
    assert shown["status"] == "finished"
    assert (shown["end_reason"], shown["outcome"], shown["exit_code"]) == (end_reason, outcome, exit_code)
    assert shown["succeeded"] is succeeded
    assert detail["end_reason"] == end_reason
    assert len(provider_process.calls) == 1


@pytest.mark.parametrize("kind", ["no_progress", "absolute_cap", None])
def test_timeout_keeps_the_kind_of_stop(client, body, provider, provider_process, finished, kind):
    provider_process.times_out(kind)

    started = client.post(START, json=body())
    assert started.status_code == 200, started.json()
    detail = finished(started.json()["run_id"])

    assert detail["end_reason"] == "timeout" and detail["timeout_kind"] == kind
    assert (detail["timeout_diagnosis"] is None) == (kind is None)


def test_startup_failure_falls_through_to_the_next_provider(client, body, flow, admin_user, provider,
                                                            provider_process, finished):
    second = seed.providers.register_provider(name="Second AI")
    provider_process.fails_to_start("command not found")
    provider_process.exits(0, work=lambda run: invoke_seed.register_result(flow, admin_user, run))

    started = client.post(START, json=body())
    assert started.status_code == 200, started.json()
    detail = finished(started.json()["run_id"])

    assert provider_process.provider_ids == [provider["id"], second["id"]]
    assert detail["outcome"] == "complete" and detail["provider_id"] == second["id"]
    assert [(entry["provider_id"], entry["reason"]) for entry in detail["fallback_history"]] == [
        (provider["id"], "spawn_failed")]


def test_every_provider_failing_to_start_ends_the_run(client, body, provider, provider_process, finished):
    seed.providers.register_provider(name="Second AI")
    provider_process.fails_to_start().exits(1, fast=True)

    started = client.post(START, json=body())
    assert started.status_code == 200, started.json()
    detail = finished(started.json()["run_id"])

    assert detail["end_reason"] == "all_providers_failed" and detail["provider_id"] is None
    assert [entry["reason"] for entry in detail["fallback_history"]] == ["spawn_failed", "fast_fail"]


def test_pinned_provider_has_no_fallback(client, body, provider, provider_process, finished):
    seed.providers.register_provider(name="Second AI")
    provider_process.fails_to_start()

    started = client.post(START, json=body(provider_id=provider["id"]))
    assert started.status_code == 200, started.json()
    detail = finished(started.json()["run_id"])

    assert provider_process.provider_ids == [provider["id"]]
    assert detail["end_reason"] == "all_providers_failed"


@pytest.mark.parametrize("restarts, attempts", [(None, 2), (0, 1), (2, 3)])
def test_edit_run_that_produced_nothing_is_retried_on_the_same_provider(client, body, provider, provider_process,
                                                                        finished, restarts, attempts):
    seed.providers.register_provider(name="Second AI")
    fields = {"action_scope": "edit"}
    if restarts is not None:
        fields["continuation_restart_max_attempts"] = restarts

    started = client.post(START, json=body(**fields))
    assert started.status_code == 200, started.json()
    detail = finished(started.json()["run_id"])

    assert provider_process.provider_ids == [provider["id"]] * attempts
    assert detail["outcome"] == "none" and detail["end_reason"] == "exited"


def test_edit_retry_stops_once_the_document_is_revised(client, body, document, provider, provider_process, finished):
    provider_process.exits(0).exits(0, work=lambda run: invoke_seed.revise_document(document))

    started = client.post(START, json=body(action_scope="edit", continuation_restart_max_attempts=2))
    assert started.status_code == 200, started.json()
    detail = finished(started.json()["run_id"])

    assert len(provider_process.calls) == 2
    assert detail["outcome"] == "complete"


def test_new_run_that_produced_nothing_is_not_retried(client, body, provider, provider_process, finished):
    started = client.post(START, json=body(continuation_restart_max_attempts=2))
    assert started.status_code == 200, started.json()
    finished(started.json()["run_id"])

    assert len(provider_process.calls) == 1


def test_cancel_moves_a_live_run_to_cancelling_and_then_finished(client, body, provider, provider_process, finished):
    provider_process.runs_until_cancelled()
    started = client.post(START, json=body())
    assert started.status_code == 200, started.json()
    run_id = started.json()["run_id"]
    wait.until(lambda: provider_process.calls, timeout=10)

    response = client.post(f"/api/v1/ai-invoke/{run_id}/cancel")

    assert response.status_code == 200
    assert response.json() == {"ok": True, "run_id": run_id, "status": "cancelling"}
    detail = finished(run_id)
    assert detail["status"] == "finished" and detail["end_reason"] == "cancelled"
    assert detail["succeeded"] is False


def test_cancel_of_a_finished_run_changes_nothing(client, body, provider, provider_process, finished):
    started = client.post(START, json=body())
    run_id = started.json()["run_id"]
    before = finished(run_id)

    response = client.post(f"/api/v1/ai-invoke/{run_id}/cancel")

    assert response.status_code == 200 and response.json()["status"] == "finished"
    after = ai_invoke_service.get_run_detail(run_id)
    assert after["end_reason"] == before["end_reason"] == "exited"


def test_finished_run_releases_the_flow_for_the_next_run(client, body, provider, provider_process, finished):
    first = client.post(START, json=body())
    finished(first.json()["run_id"])

    second = client.post(START, json=body())

    assert second.status_code == 200, second.json()
    assert second.json()["run_id"] != first.json()["run_id"]
    finished(second.json()["run_id"])
    assert len(provider_process.calls) == 2


def test_finished_run_is_kept_as_a_stored_record(client, body, flow, provider, provider_process, finished):
    started = client.post(START, json=body())
    run_id = started.json()["run_id"]
    finished(run_id)

    response = client.get(f"/api/v1/ai-invoke/runs?group_id={flow['group_id']}")

    assert response.status_code == 200
    stored = {item["run_id"]: item for item in response.json()["items"]}
    assert run_id in stored and stored[run_id]["status"] == "finished"
