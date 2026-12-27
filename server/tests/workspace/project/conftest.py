"""Fixtures shared by the workspace/project tests."""
import pytest

from testkit import seed
from testkit.fakes.workspace_project import (  # noqa: F401  (registers the fixtures)
    busy_module_rename,
    corrupted_storage_copy,
    failing_ai_overview_section,
    failing_group_event,
    numbering_job_watch,
    two_processes,
)


@pytest.fixture
def project(admin_user):
    return seed.projects.create_project(admin_user)


@pytest.fixture
def flow(project):
    return seed.flows.create_flow(project)


@pytest.fixture
def outsider(store):
    """A signed-in worker with no role on any project."""
    return seed.users.create_user()
