"""Remote CLI routing: a remote connection runs only as a Job on its target Agent.

A pull Agent is a thread that claims, starts and reports Jobs through the public queue calls. The
attempt is run through ``remote.execute``, the boundary a run's CLI executor hands remote connections to.
"""
import threading

import pytest

from flowgate.ai.agents.jobs import AgentJobService
from flowgate.ai.agents.registry import AgentService
from flowgate.ai.invoke.engine.providers import remote as provider_remote, remote_supervisor
from testkit import seed
from testkit.fakes.ai_providers import completes, ends, refuses
from testkit.seed import ai_agents as agent_seed
from testkit.seed import ai_providers as provider_seed
from testkit.seed.ai_providers import add_agent
from testkit.seed.ai_providers import remote_cli_provider as remote, remote_cli_run as make_run

TOKEN = provider_seed.REMOTE_CLI_TOKEN
COMMAND = provider_seed.REMOTE_CLI_COMMAND
TOKEN_SCRATCH = provider_seed.REMOTE_CLI_TOKEN_SCRATCH
UNAVAILABLE = provider_remote.UNAVAILABLE


@pytest.fixture
def owner(store):
    return seed.users.create_user()


def execute(target, prompt="p", run=None, **provider):
    run = run if run is not None else make_run()
    return provider_remote.execute(remote(target, **provider), prompt, run), run


def job_meta(run):
    info = run["remote_job"]
    return AgentJobService().get_ai_job(info["job_id"], info["attempt_id"])


def test_remote_cli_runs_only_on_its_target_agent_and_the_result_is_the_ai_result(pull):
    target, other = add_agent(), add_agent()
    bystander, worker = pull(other, completes()), pull(target, completes("line one\n\nfinal answer"))

    (status, detail), run = execute(target["agent_id"], f"Work. Authorization: Bearer {TOKEN} in {TOKEN_SCRATCH}/note")

    assert (status, detail) == ("started_ok", None)
    assert bystander.received == [] and len(worker.received) == 1
    job = worker.received[0]
    assert job["cwd"] == f"/tmp/flowgate/{job['job_id']}" and run["remote_job"]["workdir"] == job["cwd"]
    assert TOKEN not in job["stdin_text"] and TOKEN_SCRATCH not in job["stdin_text"]
    assert provider_remote.AUTH_HEADER_LINE in job["stdin_text"]
    assert job["auth_header"] == f"Authorization: Bearer {TOKEN}"
    assert job["command_line"] == COMMAND
    assert run["last_message"] == "line one\n\nfinal answer" and run["exit_code"] == 0 and not run["timed_out"]
    assert run["stdout_tail"].endswith("final answer")
    info = run["remote_job"]
    assert info["target_agent_id"] == info["claimed_agent_id"] == target["agent_id"]
    meta = job_meta(run)
    assert (meta["status"], meta["lease_owner_agent_id"], meta["ai_run_id"]) == ("DONE", target["agent_id"], run["run_id"])
    assert meta["retrieval_state"] == "collected" and meta["scrubbed_at"] and meta["terminal_cause"] == "agent_report"
    assert run["remote_job_active"] is False
    assert agent_seed.job_input(job["job_id"], job["attempt_id"])["auth_header"] is None


def test_detach_token_replaces_header_and_bare_token():
    run = make_run()
    prompt = f"POST /inbox\nAuthorization: Bearer {TOKEN}\nor ?t={TOKEN}"

    detached, header = provider_remote._detach_token(prompt, run)

    assert header == f"Authorization: Bearer {TOKEN}" and TOKEN not in detached
    assert provider_remote.AUTH_HEADER_LINE in detached and provider_remote.AUTH_TOKEN_REF in detached
    assert provider_remote._detach_token("no secret here", run) == ("no secret here", None)
    assert provider_remote._detach_token(prompt, make_run(raw_token=None)) == (prompt, None)


@pytest.mark.parametrize("label, code, reason", [
    ("unassigned", provider_remote.UNASSIGNED, "no_target_agent"),
    ("unknown", UNAVAILABLE, "agent_not_found"),
    ("other_owner", UNAVAILABLE, "agent_not_found"),
    ("disabled", UNAVAILABLE, "agent_disabled"),
    ("revoked", UNAVAILABLE, "agent_revoked"),
    ("unregistered", UNAVAILABLE, "agent_revoked"),
    ("no_cli", UNAVAILABLE, "ai_cli_capability_missing"),
])
def test_unusable_target_fails_clearly_without_a_job(owner, label, code, reason):
    targets = {"unassigned": lambda: None, "unknown": lambda: "agt_missing",
               "other_owner": lambda: add_agent(owner=owner["user_id"])["agent_id"],
               "disabled": lambda: add_agent()["agent_id"], "revoked": lambda: add_agent()["agent_id"],
               "unregistered": lambda: add_agent(register=False)["agent_id"],
               "no_cli": lambda: add_agent(ai_cli=False)["agent_id"]}
    target = targets[label]()
    if label == "disabled":
        AgentService().patch(target, {"enabled": False})
    if label == "revoked":
        AgentService().revoke(target)

    (status, detail), run = execute(target, f"Authorization: Bearer {TOKEN}")

    assert status == "spawn_failed" and detail == f"{code}: {reason}"
    assert run["remote_final_failure"]["code"] == code and run["remote_job"]["job_id"] is None
    assert not remote_supervisor.run_has_unsettled_job(run["run_id"])
    assert TOKEN not in detail and COMMAND not in detail


@pytest.mark.parametrize("base, reason", [
    ("http://127.0.0.1:8092/flowgate/api/v1", "api_base_loopback"),
    ("http://localhost/x", "api_base_loopback"),
    ("http://[::1]/x", "api_base_loopback"),
    ("", "api_base_missing"),
])
def test_loopback_api_base_is_refused_before_any_job(base, reason):
    (status, detail), run = execute(add_agent()["agent_id"], run=make_run(api_base_url=base))

    assert (status, detail) == ("spawn_failed", f"{provider_remote.API_BASE}: {reason}")
    assert run["remote_job"]["job_id"] is None


def test_agent_without_a_remote_workdir_fails_before_any_job():
    (status, detail), run = execute(add_agent(workdir=None)["agent_id"])

    assert (status, detail) == ("spawn_failed", "remote_agent_workdir_unset: remote_workdir_not_set")
    final = run["remote_final_failure"]
    assert (final["code"], final["cause"]) == ("remote_agent_workdir_unset", "workdir_unset")
    assert run["remote_job"]["job_id"] is None


def test_cancel_before_the_job_exists_ends_the_attempt_without_one():
    run = make_run()
    run["cancel_event"].set()

    (status, detail), run = execute(add_agent()["agent_id"], run=run)

    assert (status, detail) == ("spawn_failed", "remote_cancelled_before_start: cancelled_before_job")
    assert run["remote_job"]["job_id"] is None


def test_cancel_before_a_claim_wins_and_the_job_is_never_delivered():
    agent, run = add_agent(), make_run()
    timer = threading.Timer(0.3, run["cancel_event"].set)
    timer.start()

    (status, detail), run = execute(agent["agent_id"], run=run)
    timer.join()

    assert (status, detail) == ("spawn_failed", "remote_cancelled_before_start: cancelled_before_claim")
    assert job_meta(run)["status"] == "CANCELLED"
    assert AgentJobService().claim(agent["credential"]) is None


def test_run_past_its_ceiling_before_a_claim_ends_as_a_timeout_and_cancels_the_job():
    agent = add_agent()

    (status, detail), run = execute(agent["agent_id"], run=make_run(chat_timeout_policy=True, chat_timeout_sec=0))

    assert (status, detail) == ("spawn_failed", "remote_agent_no_response: timeout_before_claim")
    assert run["timed_out"] is True and run["watchdog_kill"]["kind"] == "absolute_cap"
    assert job_meta(run)["status"] == "CANCELLED"
    assert AgentJobService().claim(agent["credential"]) is None


@pytest.mark.parametrize("status, exit_code, duration, outcome, seen_exit, timed_out", [
    ("DONE", 0, 60.0, ("started_ok", None), 0, False),
    ("FAILED", 2, 60.0, ("started_ok", None), 2, False),
    ("FAILED", 2, 1.0, ("fast_fail", "boom"), 2, False),
    ("TIMED_OUT", None, 60.0, ("started_ok", None), None, True),
])
def test_agent_end_states_are_classified_like_a_local_process(pull, status, exit_code, duration, outcome, seen_exit,
                                                              timed_out):
    agent = add_agent()
    pull(agent, ends(status, exit_code, duration))

    result, run = execute(agent["agent_id"])

    assert result == outcome and run["exit_code"] == seen_exit and bool(run["timed_out"]) is timed_out
    if outcome[0] == "fast_fail":
        # It already ran on the target Agent: the same work must not be handed to another place.
        assert run["remote_final_failure"]["code"] == provider_remote.FAST_FAIL
        assert run["remote_final_failure"]["claimed_agent_id"] == agent["agent_id"]


def test_agent_rejection_is_a_final_failure_that_names_the_workdir(pull):
    agent = add_agent()
    pull(agent, refuses("REJECTED", {"end_reason": "cwd_outside_workspace"}))

    (status, detail), run = execute(agent["agent_id"])

    workdir = f"/tmp/flowgate/{run['remote_job']['job_id']}"
    assert (status, detail) == ("spawn_failed", f"remote_agent_rejected: path_invalid: cwd_outside_workspace (workdir: {workdir})")
    failure = run["remote_final_failure"]
    assert failure["claimed_agent_id"] == agent["agent_id"]
    assert (failure["cause"], failure["message"], failure["workdir"]) == ("path_invalid", "cwd_outside_workspace", workdir)


@pytest.mark.parametrize("fields, cause", [
    ({"end_reason": "workdir_create_failed", "diagnostics": "mkdir /tmp/flowgate/x: permission denied"},
     "permission_denied"),
    ({"diagnostics": "could not create working directory: disk full"}, "workdir_create_failed"),
    ({"diagnostics": "cwd escapes the workspace through a symlink"}, "path_invalid"),
    ({"end_reason": "rejected", "diagnostics": "unsupported protocol option"}, "agent_rejected"),
    ({"end_reason": "rejected"}, "agent_rejected"),
])
def test_rejection_cause_is_classified_from_the_agent_words(pull, fields, cause):
    agent = add_agent()
    pull(agent, refuses("REJECTED", fields))

    (status, detail), run = execute(agent["agent_id"])

    assert status == "spawn_failed" and run["remote_final_failure"]["cause"] == cause
    assert detail.startswith(f"remote_agent_rejected: {cause}: ")


def test_cause_in_the_diagnostics_alone_reaches_the_failure(pull):
    agent = add_agent()
    pull(agent, refuses("REJECTED", lambda job: {"diagnostics": f'workspace: "{job["cwd"]}" is invalid: does not exist'}))

    (status, detail), run = execute(agent["agent_id"])

    final = run["remote_final_failure"]
    workdir = run["remote_job"]["workdir"]
    assert final["code"] == "remote_agent_rejected" and final["cause"] == "workdir_missing"
    assert final["message"] == f'workspace: "{workdir}" is invalid: does not exist' and final["workdir"] == workdir
    assert detail == f"remote_agent_rejected: workdir_missing: {final['message']}"


def test_failure_text_keeps_the_path_and_drops_secrets(pull):
    agent = add_agent()
    text = (f"cannot create directory /tmp/flowgate/run: Authorization: Bearer {TOKEN} "
            "token=abcdef123456 key agc_secretvalue1234")
    pull(agent, refuses("REJECTED", {"diagnostics": text}))

    (status, detail), run = execute(agent["agent_id"])

    message = run["remote_final_failure"]["message"]
    assert "/tmp/flowgate/run" in message and run["remote_final_failure"]["cause"] == "workdir_create_failed"
    for secret in (TOKEN, "abcdef123456", "agc_secretvalue1234"):
        assert secret not in message and secret not in detail


def test_failure_before_the_cli_started_reports_the_agent_cause(pull):
    agent = add_agent()
    pull(agent, refuses("FAILED", {"end_reason": "failed_before_start",
                                   "diagnostics": "mkdir: cannot create directory '/opt/x': Permission denied"}))

    (status, detail), run = execute(agent["agent_id"])

    assert status == "spawn_failed" and detail.startswith("remote_agent_failed_before_start: permission_denied: ")
    assert "/opt/x" in run["remote_final_failure"]["message"]


def test_personal_connection_refuses_a_run_requested_by_another_user(owner):
    agent = add_agent(owner=owner["user_id"])

    result, run = execute(agent["agent_id"], run=make_run(issued_to="usr_someone_else"),
                          owner_scope="user", owner_user_id=owner["user_id"])

    assert result == ("spawn_failed", f"{UNAVAILABLE}: requester_not_owner")
    assert run["remote_final_failure"]["code"] == UNAVAILABLE and run["remote_job"]["job_id"] is None


def test_card_run_is_refused_when_the_owner_may_not_work_in_the_project(owner, admin_user):
    project = seed.projects.create_project(admin_user)
    run = make_run(project_id=project["project_id"], issued_to="usr_starter", graph_exec_id="gx_card",
                   invocation_origin={"origin_kind": "card_assigned"})

    result, run = execute(add_agent(owner=owner["user_id"])["agent_id"], run=run,
                          owner_scope="user", owner_user_id=owner["user_id"])

    assert result == ("spawn_failed", f"{UNAVAILABLE}: owner_no_project_access")
    assert run["remote_job"]["job_id"] is None


def test_personal_connection_runs_on_its_owners_agent_for_its_owner(pull, owner):
    agent = add_agent(owner=owner["user_id"])
    pull(agent, completes())

    result, run = execute(agent["agent_id"], run=make_run(issued_to=owner["user_id"]),
                          owner_scope="user", owner_user_id=owner["user_id"])

    assert result == ("started_ok", None)
    assert run["remote_job"]["claimed_agent_id"] == agent["agent_id"] and job_meta(run)["status"] == "DONE"


@pytest.mark.parametrize("text, expected", [
    ("claude: command not found", "agent_failed"),
    ("permission denied", "permission_denied"),
    ("mkdir /x: cannot create directory", "workdir_create_failed"),
    ("workdir is missing", "workdir_missing"),
    ("path outside the workspace", "path_invalid"),
])
def test_agent_failure_words_are_classified_to_a_cause(text, expected):
    assert provider_remote.classify_agent_failure(text, "agent_failed") == expected


@pytest.mark.parametrize("template, expected", [
    ("/srv/agent/work", "/srv/agent/work"),
    ("/tmp/flowgate/${AGENT_JOB_ID}", "/tmp/flowgate/job_x"),
    ("C:\\fg\\${AGENT_JOB_ID}\\w", "C:\\fg\\job_x\\w"),
])
def test_job_workdir_takes_the_agents_setting_with_the_job_id_substituted(template, expected):
    assert provider_remote.job_workdir(template, "job_x") == expected
