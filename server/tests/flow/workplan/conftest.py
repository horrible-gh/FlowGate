"""Fixtures of the flow/workplan tests: a Flow with a work plan."""
import pytest

from testkit import seed
from testkit.fakes.flow_workplan_providers import effective_providers  # noqa: F401  (fixture)
from testkit.seed import flow_workplan


@pytest.fixture
def project(admin_user):
    return seed.projects.create_project(admin_user)


@pytest.fixture
def flow(project, storage_root):
    """A new Flow; its plan files are kept in this test's storage."""
    return seed.flows.create_flow(project)


@pytest.fixture
def plan(flow, admin_user):
    """A work plan of ``flow`` with N x1 and T x2, nothing assigned."""
    return flow_workplan.create_plan(flow, admin_user)
