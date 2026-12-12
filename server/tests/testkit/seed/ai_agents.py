"""Agents, their credentials and remote CLI jobs, built through the Agent registry and job services.

An Agent is a ``dict`` with ``agent_id``, ``credential`` (its ``agc_`` bearer) and ``owner`` (None for a
system Agent). Jobs are the dicts the claim hands to an Agent, so they carry their ``lease_token``.
The Agent services need ``FLOWGATE_AGENT_PEPPER`` in the environment (``ai/agents/conftest.py`` sets it).
"""
from __future__ import annotations

import uuid

TERMINAL_EXIT_CODES = {"DONE": 0, "FAILED": 1}


def create(*, owner: str | None = None, **fields) -> dict:
    """An Agent row as the registry shows it: a system Agent, or a personal one of user ``owner``."""
    from flowgate.ai.agents.registry import AgentService

    return AgentService(owner_user_id=owner).create({"name": "Agent " + uuid.uuid4().hex[:8], **fields})


def issue(agent_id: str) -> str:
    """A fresh enrollment token of the Agent."""
    from flowgate.ai.agents.registry import AgentService

    return AgentService().issue(agent_id)["enrollment_token"]


def enroll(agent_id: str) -> str:
    """The Agent enrolls with a fresh token; returns its credential."""
    from flowgate.ai.agents.registry import AgentService

    return AgentService().enroll({"enrollment_token": issue(agent_id), "protocol_version": 1})["agent_credential"]


def report_in(agent_id: str, credential: str, *, ai_cli: bool = True, ai_api: bool = False,
              storage: bool = False, protocol_version: int = 1) -> dict:
    """One heartbeat of the Agent; returns the server's answer."""
    from flowgate.ai.agents.registry import AgentService

    return AgentService().heartbeat(credential, {
        "agent_id": agent_id, "protocol_version": protocol_version, "agent_version": "test", "os": "linux",
        "architecture": "x86_64", "reported_capabilities": {"ai_cli": ai_cli, "ai_api": ai_api, "storage": storage}})


def registered(*, owner: str | None = None, ai_cli: bool = True, **fields) -> dict:
    """An enrolled Agent that has reported in (online) with the capability ``ai_cli``."""
    agent = create(owner=owner, **fields)
    credential = enroll(agent["agent_id"])
    report_in(agent["agent_id"], credential, ai_cli=ai_cli)
    return {"agent_id": agent["agent_id"], "credential": credential, "owner": owner}


def used_by_connection() -> dict:
    """An Agent that an AI connection runs on: the registry refuses to delete it."""
    from flowgate.ai.agents.registry import AgentService
    from testkit.seed import ai_providers

    provider = ai_providers.register_remote_cli()
    return next(row for row in AgentService().list() if row["name"] == f"agent for {provider['name']}")


def enqueue(agent_id: str | None = None, *, owner: str | None = None, project_id: str | None = None,
            run_id: str | None = None, **fields) -> dict:
    """Queue a remote CLI job (for ``agent_id``, or any Agent of the scope); ``run_id`` makes it an AI-run job.

    ``owner`` is the requesting user, which must be the owner of a personal ``agent_id``. Returns
    ``job_id``, ``attempt_id``, ``status`` and ``created``.
    """
    from flowgate.ai.agents.jobs import AgentJobService, retrieval_owner_for

    body = {"command_line": "echo ok", "stdin_text": "in", "cwd": "work", "timeout_seconds": 30, **fields}
    if run_id is not None:
        body.update(ai_run_id=run_id, retrieval_owner=retrieval_owner_for(run_id))
    return AgentJobService().enqueue_remote_cli(
        target_agent_id=agent_id, requested_by_user_id=owner, project_id=project_id, **body)


def claim(credential: str) -> dict | None:
    """The job the Agent's claim hands over, or None when nothing is queued for it."""
    from flowgate.ai.agents.jobs import AgentJobService

    handed = AgentJobService().claim(credential)
    return handed["job"] if handed else None


def job_input(job_id: str, attempt_id: str) -> dict:
    """Stored input fields, for verifying that a claimed job no longer retains its credential."""
    from flowgate.ai.agents.jobs import AgentJobService

    return AgentJobService().s._fetch_one(
        "SELECT stdin_text, auth_header FROM agent_jobs WHERE job_id=? AND attempt_id=?",
        [job_id, attempt_id])


def start(credential: str, job: dict) -> dict:
    from flowgate.ai.agents.jobs import AgentJobService

    return AgentJobService().started(credential, job["job_id"], job["attempt_id"], job["lease_token"])


def claimed(agent: dict, *, start_it: bool = False, **fields) -> dict:
    """Queue a job for ``agent``, claim it (and start it with ``start_it``); returns the claimed job."""
    queued = enqueue(agent["agent_id"], owner=agent.get("owner"), **fields)
    job = claim(agent["credential"])
    if not job or job["job_id"] != queued["job_id"]:
        raise AssertionError(f"claim did not hand over {queued['job_id']}: {job}")
    if start_it:
        start(agent["credential"], job)
    return job


def terminal(status: str = "DONE", **fields) -> dict:
    """The terminal report an Agent sends for ``status`` (without the lease token)."""
    body = {"status": status, "exit_code": TERMINAL_EXIT_CODES.get(status), "stdout": "", "stderr": "",
            "stdout_truncated": False, "stderr_truncated": False, "diagnostics": None, "end_reason": None,
            "duration_seconds": 1.0, "reported_at": "2026-01-01T00:00:01Z"}
    body.update(fields)
    return body


def report(credential: str, job: dict, status: str = "DONE", **fields) -> dict:
    """The Agent reports ``job`` as ``status`` through the job service."""
    from flowgate.ai.agents.jobs import AgentJobService

    return AgentJobService().report(credential, job["job_id"], job["attempt_id"], job["lease_token"],
                                    terminal(status, **fields))


def status_of(job: dict) -> str:
    """The job's status, read through a cancel request (which does not change a finished job)."""
    from flowgate.ai.agents.jobs import AgentJobService

    return AgentJobService().request_cancel(job["job_id"], job["attempt_id"])["status"]
