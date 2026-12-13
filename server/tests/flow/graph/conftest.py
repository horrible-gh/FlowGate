"""Fixtures of the flow/graph tests: a Flow in a project of the admin, an outsider, the AI node starter fake."""
import pytest

from testkit import seed
from testkit.fakes.flow_graph import (  # noqa: F401  (fixtures)
    ai_starts, run_stop_handler, undecided_policy, unwired_execution_hooks,
    keep_saved_draft, queued_draft_adoptions, draft_adoption_releases,
)


@pytest.fixture
def project(admin_user):
    return seed.projects.create_project(admin_user)


@pytest.fixture
def flow(project, storage_root, ai_starts):  # noqa: F811
    """A new Flow; its card documents go to this test's storage and AI cards reach ``ai_starts`` only."""
    return seed.flows.create_flow(project)


@pytest.fixture
def outsider(store):
    """A signed-in worker with no role on the project."""
    return seed.users.create_user()


@pytest.fixture
def held_ai(ai_executor):
    """Every AI start of the test stays running (its run stays live) until the test ends."""
    ai_executor.hold()
    yield ai_executor
    ai_executor.release()
