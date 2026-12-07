"""Fixtures of the flow/workflow tests: a project of the admin, a Flow in it, an outsider and a read-only viewer."""
import pytest

from testkit import seed
from testkit.fakes.flow_workflow import race_after_work_base_read, race_before_cas  # noqa: F401  (fixtures)
from testkit.fakes.flow_workflow_locks import ai_runs, work_base_row_lock  # noqa: F401  (fixtures)
from testkit.seed import flow_workflow


@pytest.fixture
def project(admin_user):
    return seed.projects.create_project(admin_user)


@pytest.fixture
def flow(project, storage_root):
    """A new Flow of ``project``."""
    return seed.flows.create_flow(project)


@pytest.fixture
def outsider(store):
    """A signed-in worker with no role on the project."""
    return seed.users.create_user()


@pytest.fixture
def viewer(project):
    """A user who may read the project but not manage its Flows."""
    return seed.users.create_user(project_roles=[{"project_id": project["project_id"], "role_id": "role_viewer"}])


@pytest.fixture
def checkout(project, storage_root, git_remote):
    """The base checkout of ``project`` after Git is enabled for it (branches: main, feature/v0.2.0; remote-only)."""
    return flow_workflow.connect_git(project, git_remote("feature-branch"))


@pytest.fixture
def git_flow(project, checkout):
    """A new Flow of the Git project; it pins ``main`` as its work base and has no worktree yet."""
    return seed.flows.create_flow(project)



@pytest.fixture
def root(flow, admin_user):
    """The root requirement (R) of ``flow``: a draft whose workflow is not decided yet."""
    return seed.documents.create_document(flow, admin_user, type_code="R", title="Root requirement")


@pytest.fixture
def decided(client, root):
    """``root`` after its workflow was decided with one instruction step T (and its report step TR)."""
    response = flow_workflow.decide(client, root, ("T",))
    assert response.status_code == 201, response.text
    return root


@pytest.fixture
def unknown_doc_id(flow):
    """A document id of ``flow`` that was never made."""
    return f"{flow['group_id']}.9999-R"
