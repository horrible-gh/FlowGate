"""Shared setup of the AI role tests: a project with a Flow, system AIs, users and the Flow guard."""
import pytest

from testkit import seed
from testkit.fakes.ai_roles import (  # noqa: F401  (fixtures)
    account_save_fails, busy_account, first_setup_off, roles_off, roles_unreadable, running_cards, store_write_fails)


@pytest.fixture
def project(admin_user):
    return seed.projects.create_project(admin_user)


@pytest.fixture
def flow(project):
    return seed.flows.create_flow(project)


@pytest.fixture
def provider(store):
    """An enabled system AI every account may pick."""
    return seed.providers.register_provider(name="Role AI one")


@pytest.fixture
def other_provider(provider):
    return seed.providers.register_provider(name="Role AI two")


@pytest.fixture
def worker(project):
    """A project member who may write the Flow."""
    return seed.users.create_user(project_roles=[{"project_id": project["project_id"], "role_id": "role_worker"}])


@pytest.fixture
def viewer(project):
    """A project viewer: reads the Flow, may not write it."""
    return seed.users.create_user(project_roles=[{"project_id": project["project_id"], "role_id": "role_viewer"}])


@pytest.fixture
def guarded():
    """``guarded(flow, fn)`` runs ``fn`` inside the Flow guard transaction the role writes require."""
    from flowgate.flow.graph.canvas.flow_guard import with_flow_guard

    def run(flow, fn):
        return with_flow_guard(flow["group_id"], fn)

    return run
