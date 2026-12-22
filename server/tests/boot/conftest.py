"""Shared setup of the boot tests: a project with members of each kind, and the boot stand-ins.

Nothing here starts a server process; requests go through the assembled app (``client`` / ``api_client``).
"""
import pytest

from testkit import seed
from testkit.fakes.boot import (  # noqa: F401  (fixtures)
    client_dist, empty_client_dist, held_run_folder_cleanup, held_scratch_sweep, missing_client_dist, report_queue,
    startup_env_file)


@pytest.fixture
def project(admin_user):
    return seed.projects.create_project(admin_user)


@pytest.fixture
def developer(project):
    """A project member who may change documents and sources."""
    return seed.users.create_user(project_roles=[{"project_id": project["project_id"], "role_id": "role_worker"}])


@pytest.fixture
def viewer(project):
    """A project viewer: reads, may not change anything."""
    return seed.users.create_user(project_roles=[{"project_id": project["project_id"], "role_id": "role_viewer"}])


@pytest.fixture
def outsider(store):
    """A signed-up user with no role in the project."""
    return seed.users.create_user()


@pytest.fixture
def report_body(project):
    """``report_body(**fields)``: a valid tree read failure report about ``project``; ``fields`` replace the defaults."""
    from testkit.seed import boot as boot_seed

    def make(**fields):
        return boot_seed.tree_read_failure(**{"project_id": project["project_id"], **fields})
    return make
