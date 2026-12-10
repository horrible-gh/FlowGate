"""The target's time limit chosen at start (30, 60 or 120 minutes; omitted is 30) and the timing an evaluation keeps
when its target runs out of time: the Agent Job times only for a target that runs on an Agent."""
import pytest

from testkit.fakes.ai_evaluation import echo_checks, judge_task
from testkit.seed import ai_evaluation as evaluation_seed
from testkit.seed import ai_providers as provider_seed

EVALUATIONS = "/api/v1/ai-evaluations"
BATCH = "/api/v1/ai-evaluations/batch"
PREPARE_TIMEOUT_SECONDS = 600
AGENT_JOB = {"claimed_at": "2026-12-08T10:00:01.000000Z", "started_at": "2026-12-08T10:00:03.000000Z"}
CHECKS = echo_checks("Ran 1 test in 0.0s\n\nOK\n")


@pytest.fixture(autouse=True)
def agent_pepper(monkeypatch, store):
    """The Agent credential pepper the Agent registry needs to enroll an Agent."""
    monkeypatch.setenv("FLOWGATE_AGENT_PEPPER", "test-only-pepper")


def start(client, target, judge, **fields):
    return client.post(EVALUATIONS, json={"target_provider_id": target["id"], "judge_provider_id": judge["id"],
                                          **fields})


def error_code(response):
    return response.json()["error"]["code"]


@pytest.mark.parametrize("fields, seconds", [
    ({}, 1800), ({"target_limit_min": 30}, 1800), ({"target_limit_min": 60}, 3600), ({"target_limit_min": 120}, 7200),
], ids=["omitted", "30", "60", "120"])
def test_start_keeps_the_chosen_target_limit(client, evaluation_run, target, judge, fields, seconds):
    response = start(client, target, judge, **fields)
    evaluation_run.join()

    assert response.status_code == 202 and response.json()["target_limit_sec"] == seconds
    assert client.get(f"{EVALUATIONS}/{response.json()['evaluation_id']}").json()["target_limit_sec"] == seconds


@pytest.mark.parametrize("value", [None, 0, 45, 90, True, "60", 60.0, -30])
def test_start_with_a_target_limit_outside_the_choices_is_refused(client, evaluation_run, target, judge, value):
    response = start(client, target, judge, target_limit_min=value)

    assert response.status_code == 422 and error_code(response) == "invalid_request"


@pytest.mark.parametrize("value", [None, "x"])
def test_batch_with_a_target_limit_outside_the_choices_is_refused(client, evaluation_run, target, judge, value):
    response = client.post(BATCH, json={"target_provider_ids": [target["id"]], "judge_provider_id": judge["id"],
                                        "target_limit_min": value})

    assert response.status_code == 422 and error_code(response) == "invalid_request"


def test_batch_on_a_set_hands_the_target_limit_to_every_target(client, evaluation_run, target, judge):
    other = provider_seed.register_api_provider(name="Second target")
    kata = evaluation_seed.create_set("Limit kata")

    response = client.post(BATCH, json={"target_provider_ids": [target["id"], other["id"]],
                                        "judge_provider_id": judge["id"], "evaluation_set_id": kata["set_id"],
                                        "target_limit_min": 120})
    evaluation_run.join()

    assert response.status_code == 202 and response.json()["failed"] == []
    assert [item["target_limit_sec"] for item in response.json()["started"]] == [7200, 7200]


def timed_out(client, evaluation_run, target, judge, failure="timeout", **fields):
    """An evaluation whose target ends with ``failure``; returns its settled detail."""
    evaluation_run.transport.answers(judge_task(checks=CHECKS)).fails(failure, agent_job=AGENT_JOB)
    response = start(client, target, judge, **fields)
    assert response.status_code == 202, response.json()
    evaluation_run.join()
    return client.get(f"{EVALUATIONS}/{response.json()['evaluation_id']}").json()


def test_target_on_an_agent_that_runs_out_of_time_records_its_limit_and_the_agent_job_times(
        client, evaluation_run, judge):
    remote = provider_seed.register_remote_api(provider_seed.add_agent())

    body = timed_out(client, evaluation_run, remote, judge, target_limit_min=60)

    prepare, target_call = evaluation_run.transport.calls
    assert prepare["timeout"] == PREPARE_TIMEOUT_SECONDS
    assert 3595 < target_call["timeout"] <= 3600
    assert (body["lifecycle"], body["reason_code"], body["failure_stage"]) == ("failed", "timeout", "running")
    assert body["diagnostic_summary"] is None and body["target_limit_sec"] == 3600
    timing = body["target_timing"]
    assert isinstance(timing["elapsed_sec"], int) and timing["elapsed_sec"] >= 0
    assert {key: value for key, value in timing.items() if key != "elapsed_sec"} == {
        "limit_sec": 3600, "agent_received_at": AGENT_JOB["claimed_at"], "agent_started_at": AGENT_JOB["started_at"]}


def test_target_on_this_server_has_no_agent_times_and_other_failures_no_timing(client, evaluation_run, judge):
    local = provider_seed.register_api_provider(name="Local target")

    body = timed_out(client, evaluation_run, local, judge)
    other = timed_out(client, evaluation_run, local, judge, failure="transport_failed")

    assert 1795 < evaluation_run.transport.calls[1]["timeout"] <= 1800
    assert body["target_timing"]["limit_sec"] == 1800
    assert body["target_timing"]["agent_received_at"] is None and body["target_timing"]["agent_started_at"] is None
    assert (other["reason_code"], other["target_timing"]) == ("transport_failed", None)


def test_evaluation_stored_without_a_limit_reads_as_thirty_minutes_without_timing(client, target, judge):
    evaluation = evaluation_seed.create_evaluation(target, judge, stage="failed")

    body = client.get(f"{EVALUATIONS}/{evaluation['evaluation_id']}").json()

    assert (body["target_limit_sec"], body["target_timing"]) == (1800, None)
