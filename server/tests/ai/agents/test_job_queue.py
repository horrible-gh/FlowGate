"""Queueing and claiming remote CLI jobs: validation, idempotence, targeting, ownership and capacity."""
import pytest

from flowgate.ai.agents.jobs import AgentJobService
from flowgate.ai.agents.registry import AgentError
from testkit.seed import ai_agents as agent_seed


def refused(call, *args, **kwargs):
    with pytest.raises(AgentError) as raised:
        call(*args, **kwargs)
    return raised.value.status, raised.value.code


@pytest.mark.parametrize("fields", [
    {"command_line": ""},
    {"command_line": "   "},
    {"command_line": "echo a\necho b"},
    {"command_line": "echo a\rb"},
    {"command_line": 5},
    {"cwd": ""},
    {"cwd": None},
    {"stdin_text": None},
    {"timeout_seconds": -1},
    {"timeout_seconds": "30"},
    {"timeout_seconds": True},
    {"job_id": "j" * 97},
    {"auth_header": "Authorization: Bearer a\nX-Other: b"},
    {"auth_header": "Authorization: Bearer a b"},
    {"auth_header": "Authorization: Bearer "},
    {"auth_header": "Cookie: a"},
    {"auth_header": "Authorization: Bearer " + "a" * 5000},
    {"auth_header": 7},
])
def test_a_job_with_an_invalid_field_is_refused(agent, fields):
    assert refused(agent_seed.enqueue, agent["agent_id"], **fields) == (422, "validation_failed")


def test_queueing_the_same_attempt_again_answers_the_stored_one(agent):
    first = agent_seed.enqueue(agent["agent_id"], job_id="job_same", attempt_id="att_1")

    again = agent_seed.enqueue(agent["agent_id"], job_id="job_same", attempt_id="att_1")

    assert (first["created"], again["created"], again["status"]) == (True, False, "NEW")


def test_queueing_the_same_attempt_with_another_payload_conflicts(agent):
    agent_seed.enqueue(agent["agent_id"], job_id="job_same", attempt_id="att_1", command_line="echo one")

    result = refused(agent_seed.enqueue, agent["agent_id"], job_id="job_same", attempt_id="att_1",
                     command_line="echo two")

    assert result == (409, "attempt_payload_conflict")


def test_a_new_attempt_waits_for_the_active_one_and_is_allowed_after_it_ended(agent):
    agent_seed.enqueue(agent["agent_id"], job_id="job_retry", attempt_id="att_1")

    while_active = refused(agent_seed.enqueue, agent["agent_id"], job_id="job_retry", attempt_id="att_2")
    job = agent_seed.claim(agent["credential"])
    agent_seed.report(agent["credential"], job, "REJECTED", end_reason="invalid_cwd")
    second = agent_seed.enqueue(agent["agent_id"], job_id="job_retry", attempt_id="att_2")

    assert while_active == (409, "job_attempt_active")
    assert second["created"] is True


def test_zero_timeout_is_an_unlimited_job_and_differs_from_a_finite_one_with_the_same_ids(agent):
    agent_seed.enqueue(agent["agent_id"], job_id="job_t", attempt_id="att_1", timeout_seconds=0)

    other = refused(agent_seed.enqueue, agent["agent_id"], job_id="job_t", attempt_id="att_1", timeout_seconds=1)
    job = agent_seed.claim(agent["credential"])

    assert other == (409, "attempt_payload_conflict")
    assert job["timeout_seconds"] == 0


def test_auth_header_is_delivered_once_and_scrubbed(agent):
    header = "Authorization: Bearer test-worker-token"
    queued = agent_seed.enqueue(agent["agent_id"], run_id="run_header", auth_header=header)

    job = agent_seed.claim(agent["credential"])

    assert job["auth_header"] == header and job["job_id"] == queued["job_id"]
    assert agent_seed.job_input(job["job_id"], job["attempt_id"]) == {"stdin_text": "", "auth_header": None}
    assert agent_seed.claim(agent["credential"]) is None


def test_a_job_without_auth_header_keeps_the_old_wire_shape(agent):
    agent_seed.enqueue(agent["agent_id"], run_id="run_no_header")

    assert "auth_header" not in agent_seed.claim(agent["credential"])


def test_an_unknown_target_agent_is_not_found(agent):
    assert refused(agent_seed.enqueue, "agt_missing") == (404, "agent_not_found")


def test_a_job_is_claimed_by_its_target_only_and_an_untargeted_one_by_any_system_agent(agent):
    other = agent_seed.registered()
    targeted = agent_seed.enqueue(other["agent_id"])

    missed = agent_seed.claim(agent["credential"])
    taken = agent_seed.claim(other["credential"])

    assert missed is None and taken["job_id"] == targeted["job_id"]
    anyone = agent_seed.enqueue(None)
    assert agent_seed.claim(agent["credential"])["job_id"] == anyone["job_id"]


def test_jobs_are_handed_over_oldest_first_and_each_only_once(agent, agent_job_clock):
    first = agent_seed.enqueue(agent["agent_id"])
    agent_job_clock.advance(5)
    second = agent_seed.enqueue(agent["agent_id"])

    handed = [agent_seed.claim(agent["credential"]) for _ in range(3)]

    assert [job["job_id"] for job in handed[:2]] == [first["job_id"], second["job_id"]]
    assert handed[2] is None


def test_an_agent_holds_no_more_jobs_than_its_limit_and_gets_the_next_when_one_finishes():
    limited = agent_seed.registered(max_concurrent_jobs=1)
    agent_seed.enqueue(limited["agent_id"])
    agent_seed.enqueue(limited["agent_id"])

    held = agent_seed.claim(limited["credential"])
    blocked = agent_seed.claim(limited["credential"])
    agent_seed.start(limited["credential"], held)
    agent_seed.report(limited["credential"], held, "DONE")
    next_job = agent_seed.claim(limited["credential"])

    assert blocked is None
    assert next_job["job_id"] != held["job_id"]


def test_raising_the_limit_releases_the_queue(client):
    limited = agent_seed.registered(max_concurrent_jobs=1)
    agent_seed.enqueue(limited["agent_id"])
    agent_seed.enqueue(limited["agent_id"])
    agent_seed.claim(limited["credential"])
    blocked = agent_seed.claim(limited["credential"])

    client.patch(f"/api/v1/system/agents/{limited['agent_id']}", json={"max_concurrent_jobs": 2})

    assert blocked is None and agent_seed.claim(limited["credential"]) is not None


def test_an_agent_that_reported_no_ai_cli_cannot_claim(agent):
    without_cli = agent_seed.registered(ai_cli=False)

    assert refused(AgentJobService().claim, without_cli["credential"]) == (403, "capability_required")


def test_a_personal_agent_takes_only_its_owners_jobs_and_a_system_agent_never_takes_them(agent, personal, worker):
    mine = agent_seed.enqueue(personal["agent_id"], owner=worker["user_id"])
    system_job = agent_seed.enqueue(agent["agent_id"])

    personal_taken = agent_seed.claim(personal["credential"])
    system_taken = agent_seed.claim(agent["credential"])

    assert personal_taken["job_id"] == mine["job_id"]
    assert system_taken["job_id"] == system_job["job_id"]
    assert agent_seed.claim(personal["credential"]) is None


def test_a_job_cannot_target_an_agent_of_someone_else(agent, personal, other_user, worker):
    assert refused(agent_seed.enqueue, personal["agent_id"], owner=other_user["user_id"]) == (403, "agent_job_forbidden")
    assert refused(agent_seed.enqueue, agent["agent_id"], owner=worker["user_id"]) == (403, "agent_job_forbidden")
    assert refused(agent_seed.enqueue, personal["agent_id"]) == (403, "agent_job_forbidden")


def test_a_job_of_an_unknown_requester_is_refused(personal):
    assert refused(agent_seed.enqueue, personal["agent_id"], owner="usr_missing") == (403, "agent_job_forbidden")


def test_a_personal_job_of_a_project_the_owner_cannot_read_is_refused(personal, worker, project):
    assert refused(agent_seed.enqueue, personal["agent_id"], owner=worker["user_id"],
                   project_id=project["project_id"]) == (403, "agent_job_forbidden")
