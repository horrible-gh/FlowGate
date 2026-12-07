"""Shared setup of the Agent tests: the server secret, users, registered Agents and the clocks of the services.

``agent_client`` sends an Agent's credential as its bearer (what an Agent process does); ``worker_client``
is a signed-in user without system permissions; ``client`` (from testkit) is a system administrator.
"""
import pytest

from testkit import seed
from testkit.fakes.ai_providers import agent_job_clock, agent_silence  # noqa: F401  (fixtures)
from testkit.seed import ai_agents as agent_seed


@pytest.fixture(autouse=True)
def agent_pepper(monkeypatch, store):
    """The secret the Agent registry hashes credentials with."""
    monkeypatch.setenv("FLOWGATE_AGENT_PEPPER", "test-only-pepper")


@pytest.fixture
def pass_time(agent_job_clock, agent_silence):
    """``pass_time(seconds)``: the job queue and the Agent registry both see ``seconds`` more."""
    def advance(seconds):
        agent_job_clock.advance(seconds)
        agent_silence.advance(seconds)
    return advance


@pytest.fixture
def worker(store):
    """A signed-up user with the worker role: no system permission."""
    return seed.users.create_user()


@pytest.fixture
def other_user(store):
    return seed.users.create_user()


@pytest.fixture
def worker_client(api_client, worker):
    return api_client(worker)


@pytest.fixture
def anonymous_client(api_client):
    return api_client()


@pytest.fixture
def agent(store):
    """An enrolled, online system Agent that reported ``ai_cli``."""
    return agent_seed.registered()


@pytest.fixture
def agent_client(api_client, agent):
    return api_client(token=agent["credential"])


@pytest.fixture
def personal(worker):
    """An enrolled, online personal Agent of ``worker``."""
    return agent_seed.registered(owner=worker["user_id"])


@pytest.fixture
def personal_agent_client(api_client, personal):
    return api_client(token=personal["credential"])


@pytest.fixture
def enroll_body():
    def make(token, **fields):
        return {"enrollment_token": token, "protocol_version": 1, "agent_version": "1.4.2", "os": "linux",
                "architecture": "amd64", **fields}
    return make


@pytest.fixture
def heartbeat_body():
    def make(agent_id, **fields):
        return {"agent_id": agent_id, "protocol_version": 1, "agent_version": "1.4.2", "os": "linux",
                "architecture": "amd64",
                "reported_capabilities": {"ai_cli": True, "ai_api": False, "storage": False}, **fields}
    return make


@pytest.fixture
def project(admin_user):
    """A project in which ``worker`` and ``other_user`` have no role."""
    return seed.projects.create_project(admin_user)
