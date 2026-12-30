"""Run-less remote CLI prompt: one prompt on a remote CLI connection's Agent, outside any AI run.

AI evaluation and the provider probe send such a prompt through ``remote_prompt.complete_prompt`` (or
``connection_test.execute_prompt`` for a resolved connection). A pull Agent thread answers the Job through the
public queue calls, so the whole path runs: probe run, Job, claim, report, retrieval and classification.
"""
import dataclasses
import json

import pytest

from flowgate.ai.agents.jobs import AgentJobService
from flowgate.ai.invoke.engine import runtime as rt
from flowgate.ai.invoke.engine.providers import api as provider_api, remote as provider_remote, remote_prompt
from flowgate.ai.providers import connection_test as ct
from flowgate.interaction.chat.session import title_remote
from testkit import seed
from testkit.fakes.ai_providers import completes, ends, refuses
from testkit.seed import ai_providers as provider_seed
from testkit.seed.ai_providers import add_agent, remote_cli_provider, remote_cli_run

BIG = json.dumps({"verdict": "pass", "notes": "x" * 10000})
STDOUT = "log line\n\n" + BIG + "\n"
MINE = "/api/v1/me/ai-providers"
PUBLIC = "93.184.216.34"


@pytest.fixture
def owner(store):
    return seed.users.create_user()


@pytest.fixture
def other_user(store):
    return seed.users.create_user()


def mine(owner, agent, **fields):
    """The owner's remote CLI connection on ``agent`` (a personal connection runs only for its owner)."""
    return remote_cli_provider(agent["agent_id"], kind="custom", cli_command="tool -p", owner_scope="user",
                               owner_user_id=owner["user_id"], **fields)


def watching(behaviour, seen):
    """``behaviour`` that first records the live probe run its Job belongs to."""
    def watch(agent, job):
        run_id = AgentJobService().get_ai_job(job["job_id"], job["attempt_id"])["ai_run_id"]
        seen.append((run_id, dict(rt.get_run_record(run_id) or {})))
        behaviour(agent, job)
    return watch


def truncated(agent, job):
    """The Agent kept only part of stdout and says so."""
    agent.begin(job)
    agent.report(job, stdout=BIG, stdout_truncated=True)


def ask(pull, owner, behaviour, *, requester=None, handle=None):
    """Send one prompt on the owner's remote CLI; returns the outcome, the runs the Agent saw and the Agent."""
    agent, seen = add_agent(owner=owner["user_id"]), []
    worker = pull(agent, watching(behaviour, seen))
    outcome = remote_prompt.complete_prompt(mine(owner, agent), "p", timeout=30, handle=handle,
                                            owner_user_id=owner["user_id"] if requester is None else requester)
    return outcome, seen, worker


@pytest.mark.parametrize("behaviour, kind, detail, text", [
    (completes(STDOUT), rt.PROBE_OK, "", BIG),
    (truncated, rt.PROBE_EXECUTION_FAILED, "stdout_truncated", ""),
    (ends("FAILED", 2, 1.0), rt.PROBE_EXECUTION_FAILED, provider_remote.FAST_FAIL, ""),
    (ends("FAILED", 1, 60.0), rt.PROBE_EXECUTION_FAILED, "", ""),
    (refuses("FAILED", {"end_reason": "failed_before_start", "diagnostics": "mkdir /opt/x: permission denied"}),
     rt.PROBE_LAUNCH_FAILED, provider_remote.NOT_STARTED, ""),
    (ends("TIMED_OUT", None, 60.0), rt.PROBE_TIMEOUT, "", ""),
], ids=["answered", "stdout_truncated", "fast_fail", "slow_fail", "not_started", "timed_out"])
def test_each_agent_result_is_classified_and_the_probe_run_is_gone_afterwards(pull, owner, behaviour, kind, detail,
                                                                               text):
    outcome, seen, worker = ask(pull, owner, behaviour)

    assert (outcome.kind, outcome.detail, outcome.text) == (kind, detail, text)
    assert len(worker.received) == 1
    run_id, run = seen[0]
    assert run["issued_to"] == owner["user_id"] and run["title_only"] is True
    assert rt.get_run_record(run_id) is None


def test_a_live_connection_probe_stays_out_of_the_owners_active_runs(api_client, pull, owner):
    client = api_client(owner)
    responses = []

    def check_during_probe(agent, job):
        agent.begin(job)
        try:
            responses.append(client.get("/api/v1/ai-invoke/active-all"))
        finally:
            agent.report(job, stdout="ok")

    outcome, seen, _ = ask(pull, owner, check_during_probe)

    assert outcome.kind == rt.PROBE_OK
    (_, probe), = seen
    assert probe["title_only"] is True and probe["issued_to"] == owner["user_id"]
    response, = responses
    assert response.status_code == 200, response.text
    assert response.json()["runs"] == []


def test_an_offline_agent_is_a_launch_failure_without_a_job(pull, owner, agent_silence):
    agent = add_agent(owner=owner["user_id"])
    worker = pull(agent, completes())
    agent_silence.advance(3600)

    outcome = remote_prompt.complete_prompt(mine(owner, agent), "p", owner_user_id=owner["user_id"], timeout=30)

    assert (outcome.kind, outcome.detail) == (rt.PROBE_LAUNCH_FAILED, provider_remote.OFFLINE)
    assert worker.received == []


def test_a_handle_cancelled_before_the_job_ends_the_prompt_as_cancelled_without_a_job(pull, owner):
    handle = rt.ProbeHandle()
    handle.cancel()

    outcome, seen, worker = ask(pull, owner, completes(), handle=handle)

    assert outcome.kind == rt.PROBE_CANCELLED and worker.received == [] and seen == []


def test_the_prompt_runs_for_the_requester_it_was_issued_to(pull, owner, other_user):
    outcome, _seen, worker = ask(pull, owner, completes(), requester=other_user["user_id"])

    assert (outcome.kind, outcome.detail) == (rt.PROBE_LAUNCH_FAILED, provider_remote.UNAVAILABLE)
    assert worker.received == []


@pytest.mark.parametrize("title_only", [True, False])
def test_only_a_run_less_prompt_keeps_the_whole_last_message(pull, title_only):
    agent = add_agent()
    pull(agent, completes(STDOUT))
    run = remote_cli_run(title_only=True) if title_only else remote_cli_run()

    status, _detail = provider_remote.execute(remote_cli_provider(agent["agent_id"], kind="custom"), "p", run)

    assert status == "started_ok"
    if title_only:
        assert json.loads(run["last_message_full"])["notes"] == "x" * 10000
    else:
        assert "last_message_full" not in run


@pytest.mark.parametrize("stdout, options, answer", [
    ("title line\n\nstatus line\n", {"title_output": True}, "title line\n\nstatus line"),
    ("", {"title_output": True}, ""),
    ("title line\n\nstatus line\n", {}, "status line"),
], ids=["title", "title-empty", "other-prompt"])
def test_only_a_title_request_reads_the_whole_output_of_the_agent(pull, owner, stdout, options, answer):
    agent = add_agent(owner=owner["user_id"])
    pull(agent, completes(stdout))

    assert title_remote.complete(None, mine(owner, agent), "p", owner["user_id"], 30, **options) == (answer, None)


@pytest.mark.parametrize("options, answer", [
    ({"title_output": True}, "subject\n\nbody\n\nstatus line"),
    ({}, "status line"),
], ids=["marked-answer", "other-prompt"])
def test_only_a_request_for_the_whole_output_gets_it_from_a_remote_cli_subject(pull, owner, options, answer):
    agent = add_agent(owner=owner["user_id"])
    pull(agent, completes("subject\n\nbody\n\nstatus line\n"))

    outcome = ct.execute_prompt(remote_subject(owner, agent), "p", rt.ProbeHandle(), 30, **options)

    assert (outcome.kind, outcome.text) == (rt.PROBE_OK, answer)


def test_the_agents_truncation_flag_reaches_the_run(pull):
    agent = add_agent()
    pull(agent, truncated)
    run = remote_cli_run(title_only=True)

    status, _detail = provider_remote.execute(remote_cli_provider(agent["agent_id"], kind="custom"), "p", run)

    assert status == "started_ok" and run["stdout_truncated"] is True


def test_a_timed_out_prompt_carries_the_times_of_its_agent_job(pull, owner):
    agent, seen = add_agent(owner=owner["user_id"]), []
    worker = pull(agent, watching(ends("TIMED_OUT", None, 60.0), seen))

    outcome = remote_prompt.complete_prompt(mine(owner, agent), "p", owner_user_id=owner["user_id"], timeout=3600)

    job = worker.received[0]
    meta = AgentJobService().get_ai_job(job["job_id"], job["attempt_id"])
    _run_id, run = seen[0]
    assert (run["timeout_sec"], run["chat_timeout_sec"]) == (3600, 3600)
    assert outcome.kind == rt.PROBE_TIMEOUT and meta["claimed_at"] and meta["started_at"]
    assert outcome.agent_job == {"claimed_at": meta["claimed_at"], "started_at": meta["started_at"]}
    assert remote_prompt.agent_job_times(None) is None and remote_prompt.agent_job_times({"job_id": "j"}) is None


# ── connection subjects: the requester's own AI ───────────────────────────────────────────────

def subject(**fields):
    values = dict(project_id=ct.EVALUATION_SCOPE, provider_id="aip_r", scope="user", name="R", exec_type="api",
                  kind="openai", cli_command=None, api_base_url="https://api.example/v1", api_model="m",
                  credential="k", fingerprint="", version=1, owner_user_id="usr_owner")
    return ct.ConnectionSubject(**{**values, **fields})


def remote_subject(owner, agent):
    return subject(exec_type="cli", kind="custom", exec_location="remote", target_agent_id=agent["agent_id"],
                   credential=None, owner_user_id=owner["user_id"], provider=mine(owner, agent))


def test_a_remote_cli_subject_runs_on_its_agent_for_its_owner(pull, owner):
    agent = add_agent(owner=owner["user_id"])
    worker = pull(agent, completes("c"))

    outcome = ct.execute_prompt(remote_subject(owner, agent), "p", rt.ProbeHandle(), 30)

    assert (outcome.kind, outcome.text) == (rt.PROBE_OK, "c") and len(worker.received) == 1


def test_a_remote_cli_subject_hands_its_cancel_handle_to_the_prompt(pull, owner):
    agent = add_agent(owner=owner["user_id"])
    worker = pull(agent, completes("c"))
    handle = rt.ProbeHandle()
    handle.cancel()

    outcome = ct.execute_prompt(remote_subject(owner, agent), "p", handle, 30)

    assert outcome.kind == rt.PROBE_CANCELLED and worker.received == []


@pytest.mark.parametrize("scope, owner_id, public", [("user", "usr_owner", True), ("system", None, False)])
def test_only_a_personal_api_subject_is_limited_to_public_addresses(connection_transport, scope, owner_id, public):
    outcome = ct.execute_prompt(subject(scope=scope, owner_user_id=owner_id), "p", rt.ProbeHandle(), 30)

    call = connection_transport.calls[-1]
    assert outcome.text == "pong" and call["transport"] == "api" and call["credential"] == "k"
    assert call["post"] is (provider_api.public_http_post if public else None)


@pytest.fixture
def own_ai(api_client, owner, endpoint_lookup):
    """The owner's saved personal API (key ``k-owner``) and remote CLI connections: ``(api, remote_cli)``."""
    endpoint_lookup.resolves("api.example.test", PUBLIC)
    agent = add_agent(owner=owner["user_id"])
    rows = [{"name": "My API", "exec_type": "api", "exec_location": "local", "kind": "openai", "api_model": "m",
             "api_base_url": "https://api.example.test/v1/", "api_key": "k-owner"},
            {"name": "My remote CLI", "exec_type": "cli", "exec_location": "remote", "kind": "custom",
             "enabled": True, "cli_command": "tool -p", "target_agent_id": agent["agent_id"]}]
    response = api_client(owner).put(MINE, json={"providers": rows})
    assert response.status_code == 200, response.json()
    saved = {row["name"]: row for row in response.json()["providers"]}
    return saved["My API"], saved["My remote CLI"], agent


def resolve(provider_id, user, **options):
    return ct.resolve_subject(ct.EVALUATION_SCOPE, provider_id, fingerprint=False,
                              requester_user_id=user["user_id"], **options)


def test_the_requesters_own_api_resolves_with_the_owners_key(own_ai, owner):
    api, _cli, _agent = own_ai

    found = resolve(api["id"], owner)

    assert (found.scope, found.credential, found.owner_user_id, found.exec_location) == (
        "user", "k-owner", owner["user_id"], "local")
    assert found.api_base_url == "https://api.example.test/v1"


def test_another_users_own_ai_is_not_found(own_ai, other_user):
    api, cli, _agent = own_ai

    for provider in (api, cli):
        with pytest.raises(ct.ConnectionTestError) as raised:
            resolve(provider["id"], other_user, allow_remote_cli=True)
        assert raised.value.code == "provider_not_found"


def test_a_system_connection_is_never_taken_for_the_requesters_own(own_ai, owner):
    system = provider_seed.register_api_provider(name="System API", api_key="sk-system")

    found = resolve(system["id"], owner)

    assert (found.scope, found.owner_user_id, found.credential) == ("system", None, "sk-system")


def test_my_remote_cli_resolves_only_when_it_may_run_on_its_agent(own_ai, owner, other_user):
    _api, cli, agent = own_ai

    with pytest.raises(ct.ConnectionTestError) as raised:
        resolve(cli["id"], owner)
    found = resolve(cli["id"], owner, allow_remote_cli=True)

    assert raised.value.code == "remote_cli_unsupported"
    assert (found.exec_location, found.target_agent_id, found.owner_user_id, found.provider["id"]) == (
        "remote", agent["agent_id"], owner["user_id"], cli["id"])
    assert ct.still_effective(found)
    assert not ct.still_effective(dataclasses.replace(found, owner_user_id=other_user["user_id"]))
