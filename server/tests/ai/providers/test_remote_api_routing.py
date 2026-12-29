"""Remote API routing: each model call of a remote API connection runs as one Job on its Agent.

A pull Agent is a thread that claims, starts and reports Jobs through the public queue calls. It plays
``curl -q -K -``: it reads the config the server put in the Job's input and answers with a body and the
HTTP status marker, so no socket is opened.
"""
import json
import threading
import uuid
from types import SimpleNamespace

import pytest

from flowgate.ai.agents import jobs as agent_jobs
from flowgate.ai.agents.jobs import AgentJobService
from flowgate.ai.agents.registry import AgentService
from flowgate.ai.invoke.engine import runtime as rt
from flowgate.ai.invoke.engine.providers import api as provider_api, remote as provider_remote, remote_api
from flowgate.ai.providers import connection_test as ct
from flowgate.infra.db import dialect
from testkit import seed
from testkit.fakes.ai_providers import answers_http, ok_chat, rejects
from testkit.fakes.ai_watchdog import flaky_queue, row_refused  # noqa: F401 -- fixture
from testkit.seed import ai_providers as provider_seed
from testkit.seed.ai_providers import add_agent, heartbeat
from testkit.seed.ai_providers import remote_api_provider as provider_on, remote_api_run as make_run

KEY = "sk-test-remote-api-secret"
BASE = "https://api.example.test/v1"
TEST_PROVIDER = "/api/v1/system/ai-settings/test-provider"


@pytest.fixture
def owner(store):
    return seed.users.create_user()


def transport(target, requester=None, **kw):
    return remote_api.AgentTransport(target_agent_id=target, requester=requester,
                                     ai_run_id="run_" + uuid.uuid4().hex[:10], **kw)


def probe(post, kind="openai", base=BASE):
    return provider_api.probe_api_completion(kind=kind, base_url=base, model="glm", credential=KEY, prompt="hi",
                                             timeout=10, handle=rt.ProbeHandle(), post=post)


def test_model_call_runs_on_the_agent_and_leaves_no_secret_behind(pull):
    agent, seen = add_agent(), []
    worker = pull(agent, ok_chat("from the agent"))

    outcome = probe(transport(agent["agent_id"], on_job=lambda info: seen.append(dict(info))))

    assert (outcome.kind, outcome.text) == (rt.PROBE_OK, "from the agent")
    job = worker.received[0]
    assert job["command_line"] == "curl -q -K -" and KEY not in job["command_line"]
    assert f"Bearer {KEY}" in job["stdin_text"] and f'url = "{BASE}/chat/completions"' in job["stdin_text"]
    assert job["cwd"].startswith("/tmp/flowgate/job_")
    meta = AgentJobService().get_ai_job(seen[-1]["job_id"], seen[-1]["attempt_id"])
    assert (meta["status"], meta["lease_owner_agent_id"]) == ("DONE", agent["agent_id"])
    assert meta["retrieval_state"] == "collected" and meta["scrubbed_at"] and meta["terminal_cause"] == "agent_report"


def test_a_request_with_images_reaches_the_agent_with_its_body_behind_the_config(pull):
    agent, body = add_agent(), {"messages": [{"role": "user", "content": "x" * 200_000}]}
    worker, post = pull(agent, ok_chat()), transport(agent["agent_id"])
    post.images = SimpleNamespace(used=True)

    post(BASE + "/chat/completions", {"Authorization": f"Bearer {KEY}"}, body, 10)

    job = worker.received[0]
    assert job["command_line"] == "curl -q -K -"
    assert json.loads(job["stdin_text"].partition('data-binary = "@-"\n')[2]) == body


class BodyImages:
    """Images that are the messages of ``body``; the first one is the oldest."""
    used = True

    def __init__(self, body):
        self.body, self.notes = body, []

    def drop_oldest(self):
        self.body["messages"].pop(0)
        return True

    def note_size_unverified(self):
        self.notes.append("unverified")


def unreadable_limit(_statement):
    raise OSError("connection lost")


def unverified_request(agent):
    """``(transport, body)``: two images above the assumed limit together; the database does not tell its own."""
    body = {"messages": ["a" * 9_000_000, "b" * 9_000_000]}
    post = transport(agent["agent_id"],
                     limit_store=SimpleNamespace(dialect=dialect.MYSQL, _fetch_one=unreadable_limit))
    post.images = BodyImages(body)
    return post, body


def test_a_request_of_unverified_size_is_cut_to_the_assumed_limit_before_it_is_stored(pull):
    agent = add_agent()
    worker, (post, body) = pull(agent, ok_chat()), unverified_request(agent)

    post(BASE, {}, body, 10)

    sent = json.loads(worker.received[0]["stdin_text"].partition('data-binary = "@-"\n')[2])
    assert sent == {"messages": ["b" * 9_000_000]} and post.images.notes == ["unverified"]


def test_a_request_of_unverified_size_that_is_not_stored_says_so(flaky_queue):
    post, body = unverified_request(add_agent())
    flaky_queue(enqueue_remote_cli=[row_refused("content")])

    with pytest.raises(remote_api.RemoteApiError) as raised:
        post(BASE, {}, body, 10)

    assert str(raised.value) == "remote_job_refused: enqueue_failed: request_size_unverified"


def test_windows_agent_gets_curl_exe(pull):
    agent = add_agent(os_name="Windows")
    worker = pull(agent, ok_chat())

    transport(agent["agent_id"])(BASE + "/chat/completions", {"Authorization": "Bearer x"}, {"m": 1}, 10)

    assert worker.received[0]["command_line"] == "curl.exe -q -K -"


def test_anthropic_call_goes_to_messages_with_the_key_header(pull):
    agent = add_agent()
    answer = json.dumps({"content": [{"type": "text", "text": "claude via agent"}]})
    worker = pull(agent, answers_http(200, answer))

    outcome = probe(transport(agent["agent_id"]), kind="claude", base="https://api.anthropic.com")

    assert (outcome.kind, outcome.text) == (rt.PROBE_OK, "claude via agent")
    config = worker.received[0]["stdin_text"]
    assert 'url = "https://api.anthropic.com/v1/messages"' in config and f'header = "x-api-key: {KEY}"' in config


@pytest.mark.parametrize("behaviour, kind", [
    (answers_http(401, '{"error":"invalid key"}'), rt.PROBE_AUTH_FAILED),
    (answers_http(429, "{}"), rt.PROBE_RATE_LIMITED),
    (answers_http(404, "<html>nope</html>"), rt.PROBE_ENDPOINT_NOT_FOUND),
    (answers_http(None, curl_exit=6), rt.PROBE_TRANSPORT_FAILED),
])
def test_answer_of_the_agent_keeps_the_connection_test_cause(pull, behaviour, kind):
    agent = add_agent()
    pull(agent, behaviour)

    assert probe(transport(agent["agent_id"])).kind == kind


@pytest.mark.parametrize("label, code, reason", [
    ("unassigned", provider_remote.UNASSIGNED, "no_target_agent"),
    ("unknown", provider_remote.UNAVAILABLE, "agent_not_found"),
    ("other_owner", provider_remote.UNAVAILABLE, "agent_not_found"),
    ("no_api", provider_remote.UNAVAILABLE, remote_api.CAPABILITY_MISSING),
    ("disabled", provider_remote.UNAVAILABLE, "agent_disabled"),
    ("unregistered", provider_remote.UNAVAILABLE, "agent_revoked"),
])
def test_unusable_agent_fails_before_any_job(owner, label, code, reason):
    targets = {"unassigned": lambda: None, "unknown": lambda: "agt_missing",
               "other_owner": lambda: add_agent(owner=owner["user_id"])["agent_id"],
               "no_api": lambda: add_agent(ai_api=False)["agent_id"],
               "disabled": lambda: add_agent()["agent_id"], "unregistered": lambda: add_agent(register=False)["agent_id"]}
    target, seen = targets[label](), []
    if label == "disabled":
        AgentService().patch(target, {"enabled": False})

    with pytest.raises(remote_api.RemoteApiError) as raised:
        transport(target, on_job=seen.append)(BASE, {}, {}, 10)

    assert (raised.value.code, raised.value.reason) == (code, reason) and seen == []
    outcome = probe(transport(target))
    assert outcome.kind == rt.PROBE_LAUNCH_FAILED and outcome.detail.startswith(code)


def test_cancel_while_the_job_is_queued_cancels_it():
    agent, seen, cancel = add_agent(), [], threading.Event()

    def queued(info):
        seen.append(dict(info))
        cancel.set()

    with pytest.raises(rt.ProbeCancelled):
        transport(agent["agent_id"], cancelled=cancel.is_set, on_job=queued)(BASE, {}, {}, 10)

    meta = AgentJobService().get_ai_job(seen[0]["job_id"], seen[0]["attempt_id"])
    assert meta["status"] == "CANCELLED" and meta["lease_owner_agent_id"] is None


def test_precheck_refuses_an_agent_without_ai_api_as_a_remote_final_failure():
    usable, no_api = add_agent(), add_agent(ai_api=False)
    run = make_run()

    assert remote_api.precheck(provider_on(usable["agent_id"]), run) is None
    refused = remote_api.precheck(provider_on(no_api["agent_id"]), run)

    assert refused == ("spawn_failed", f"{provider_remote.UNAVAILABLE}: {remote_api.CAPABILITY_MISSING}")
    final = run["remote_final_failure"]
    assert final["code"] == provider_remote.UNAVAILABLE and final["target_agent_id"] == no_api["agent_id"]


def test_personal_remote_api_runs_only_for_its_owner(owner):
    agent = add_agent(owner=owner["user_id"])
    provider = provider_on(agent["agent_id"], owner_scope="user", owner_user_id=owner["user_id"])

    assert remote_api.precheck(provider, make_run(issued_to=owner["user_id"])) is None
    refused = remote_api.precheck(provider, make_run(issued_to="usr_someone_else"))

    assert refused == ("spawn_failed", f"{provider_remote.UNAVAILABLE}: requester_not_owner")


def test_run_transport_records_its_job_and_stops_after_a_cancel(pull):
    agent, run = add_agent(), make_run()
    pull(agent, ok_chat())
    post = remote_api.run_transport(provider_on(agent["agent_id"]), run)

    post(BASE + "/chat/completions", {"Authorization": "Bearer x"}, {"m": 1}, 10)

    assert run["remote_job"]["status"] == "DONE" and run["remote_job"]["claimed_agent_id"] == agent["agent_id"]
    assert run["remote_api_jobs"] == 1 and "remote_final_failure" not in run
    run["cancel_event"].set()
    with pytest.raises(rt.ProbeCancelled):
        post(BASE, {}, {}, 10)


def test_run_transport_failure_marks_the_chain_stop():
    agent, run = add_agent(), make_run()
    AgentService().patch(agent["agent_id"], {"enabled": False})
    post = remote_api.run_transport(provider_on(agent["agent_id"]), run)

    with pytest.raises(remote_api.RemoteApiError):
        post(BASE, {}, {}, 10)

    assert (run["remote_final_failure"]["code"], run["remote_final_failure"]["reason"]) == (
        provider_remote.UNAVAILABLE, "agent_disabled")


def test_connection_test_of_a_remote_api_connection_is_answered_through_its_agent(client, api_provider, pull):
    agent = add_agent()
    pull(agent, ok_chat())
    provider = provider_seed.update_provider(api_provider["id"], exec_location="remote", target_agent_id=agent["agent_id"])

    body = client.post(TEST_PROVIDER, json={"exec_type": "api", "provider_id": provider["id"]}).json()

    assert (body["status"], body["launched"], body["exec_location"]) == ("ok", True, "remote")
    assert body["message"] == "The API answered through its Agent."


@pytest.mark.parametrize("trouble, reason", [
    ("disabled", "remote_agent_unavailable"),
    ("no_api", "ai_api_capability_missing"),
    ("rejected", "remote_agent_rejected"),
])
def test_connection_test_words_the_failure_of_the_agent_leg(client, api_provider, pull, trouble, reason):
    agent = add_agent()
    provider = provider_seed.update_provider(api_provider["id"], exec_location="remote", target_agent_id=agent["agent_id"])
    if trouble == "disabled":
        AgentService().patch(agent["agent_id"], {"enabled": False})
    elif trouble == "no_api":
        heartbeat(agent, ai_api=False)
    else:
        pull(agent, rejects("cwd_outside_workspace"))

    body = client.post(TEST_PROVIDER, json={"exec_type": "api", "provider_id": provider["id"]}).json()

    assert (body["status"], body["reason"], body["launched"]) == ("api_failed", reason, False)


def test_job_nobody_claims_ends_as_no_claim(agent_job_clock):
    agent = add_agent()

    def nobody_claims(info):
        agent_job_clock.advance(agent_jobs.AI_CLAIM_WAIT_SECONDS + 5)

    with pytest.raises(remote_api.RemoteApiError) as raised:
        transport(agent["agent_id"], on_job=nobody_claims)(BASE, {}, {}, 10)

    assert (raised.value.code, raised.value.reason) == (provider_remote.NO_CLAIM, "not_claimed")


# ── run-less prompts of a remote API connection (connection test, AI evaluation) ──────────────────

def remote_api_subject(agent):
    return ct.ConnectionSubject(project_id=ct.EVALUATION_SCOPE, provider_id="aip_remote_api", scope="system",
                                name="Remote API", exec_type="api", kind="openai", cli_command=None,
                                api_base_url=BASE, api_model="glm", credential=KEY, fingerprint="", version=1,
                                exec_location="remote", target_agent_id=agent["agent_id"], owner_user_id=None)


def test_a_long_limit_reaches_the_agent_curl_unshortened(pull):
    """An evaluation target limit of 60 minutes travels the path AI evaluation uses (execute_prompt, the probe
    transport, the real queue) to the Agent's curl; no curl timer (max-time, connect-timeout) is shorter."""
    agent = add_agent()
    worker = pull(agent, ok_chat("long call"))

    outcome = ct.execute_prompt(remote_api_subject(agent), "hi", rt.ProbeHandle(), 3600)

    assert (outcome.kind, outcome.text) == (rt.PROBE_OK, "long call")
    job = worker.received[0]
    lines = job["stdin_text"].splitlines()
    assert "max-time = 3600" in lines and "connect-timeout = 3600" in lines
    timers = [int(line.split("=")[1]) for line in lines if line.split(" = ")[0] in ("max-time", "connect-timeout")]
    assert min(timers) == 3600
    assert job["timeout_seconds"] == 3600 + remote_api.AGENT_MARGIN_SEC


def test_a_timed_out_prompt_carries_the_times_of_its_agent_job(pull):
    agent = add_agent()
    worker = pull(agent, answers_http(None, curl_exit=28))

    timed = ct.execute_prompt(remote_api_subject(agent), "p", rt.ProbeHandle(), 3600)

    job = worker.received[-1]
    meta = AgentJobService().get_ai_job(job["job_id"], job["attempt_id"])
    assert timed.kind == rt.PROBE_TIMEOUT and meta["claimed_at"] and meta["started_at"]
    assert timed.agent_job == {"claimed_at": meta["claimed_at"], "started_at": meta["started_at"]}
    worker.behaviour = ok_chat("hi")
    answered = ct.execute_prompt(remote_api_subject(agent), "p", rt.ProbeHandle(), 3600)
    assert (answered.kind, answered.text, answered.agent_job) == (rt.PROBE_OK, "hi", None)
