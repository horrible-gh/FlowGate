"""Shared setup of the AI provider tests: a project, connections to test and the users around them.

Connection tests run on ``connection_transport`` (no CLI process, no API request); tests of a provider in
use start real runs on ``provider_process``. ``provider`` is a local CLI connection, ``api_provider`` a
connection with a key, ``remote_provider`` one that runs on an Agent.
"""
import pytest

from testkit import seed, wait
from testkit.fakes.ai_invoke import provider_process  # noqa: F401  (fixture)
from testkit.fakes.ai_providers import (  # noqa: F401  (fixtures)
    agent_job_clock, agent_silence, connection_transport, endpoint_lookup, pull, worker_start)
from testkit.seed import ai_providers as provider_seed

TESTS = "/api/v1/projects/{}/ai-connection-tests"


@pytest.fixture(autouse=True)
def agent_pepper(monkeypatch, store):
    """The Agent credential pepper the Agent registry needs to enroll an Agent."""
    monkeypatch.setenv("FLOWGATE_AGENT_PEPPER", "test-only-pepper")


@pytest.fixture
def project(admin_user, storage_root):
    return seed.projects.create_project(admin_user)


@pytest.fixture
def other_project(admin_user, project):
    return seed.projects.create_project(admin_user)


@pytest.fixture
def provider(project):
    """An enabled local CLI connection every project reaches."""
    return seed.providers.register_provider(name="Probe CLI", kind="custom")


@pytest.fixture
def second_provider(provider):
    return seed.providers.register_provider(name="Probe CLI two", kind="custom")


@pytest.fixture
def api_provider(project):
    return provider_seed.register_api_provider(name="Probe API")


@pytest.fixture
def remote_provider(project):
    return provider_seed.register_remote_cli(name="Probe remote CLI")


@pytest.fixture
def viewer(project):
    """A project viewer: reads the project's settings, may not change them."""
    return seed.users.create_user(project_roles=[{"project_id": project["project_id"], "role_id": "role_viewer"}])


@pytest.fixture
def outsider(store):
    """A signed-up user with no role in the project."""
    return seed.users.create_user()


@pytest.fixture
def base(project):
    """The collection path of the project's connection tests."""
    return TESTS.format(project["project_id"])


@pytest.fixture
def settled(client, base):
    """``settled(test_id)``: wait until the test is over and return its detail."""
    def wait_for(test_id, timeout=10):
        def read():
            body = client.get(f"{base}/{test_id}").json()
            return body if body.get("lifecycle") in ("completed", "failed", "cancelled") else None
        return wait.until(read, timeout=timeout, message=f"connection test {test_id} did not end")
    return wait_for


@pytest.fixture
def running(client, base):
    """``running(test_id)``: wait until the worker has taken the test and return its detail."""
    def wait_for(test_id, timeout=10):
        def read():
            body = client.get(f"{base}/{test_id}").json()
            return body if body.get("lifecycle") != "pending" else None
        return wait.until(read, timeout=timeout, message=f"connection test {test_id} did not start")
    return wait_for


@pytest.fixture
def start(client, base):
    """``start(provider)``: request a connection test and return the 202 body."""
    def request(chosen):
        response = client.post(base, json={"provider_id": chosen["id"]})
        assert response.status_code == 202, response.json()
        return response.json()
    return request


@pytest.fixture
def flow(project):
    return seed.flows.create_flow(project)


@pytest.fixture
def document(flow, admin_user):
    return seed.documents.create_document(flow, admin_user, type_code="N", title="Billing plan", status="open")
