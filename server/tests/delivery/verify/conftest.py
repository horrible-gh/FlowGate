"""Fixtures of the delivery/verify tests: a project, a Flow, callers with and without a role and TS documents."""
import pytest

from testkit import seed
from testkit.fakes.command_queue import command_controller  # noqa: F401 -- fixture
from testkit.fakes.flow_card_scenario import dialect_reads, scenario_race  # noqa: F401 -- fixtures
from testkit.seed import delivery_gate, delivery_verify


@pytest.fixture
def project(admin_user):
    return seed.projects.create_project(admin_user)


@pytest.fixture
def flow(project):
    return seed.flows.create_flow(project)


@pytest.fixture
def outsider(store):
    return seed.users.create_user()


@pytest.fixture
def outsider_client(api_client, outsider):
    return api_client(outsider)


@pytest.fixture
def anonymous_client(api_client):
    return api_client()


@pytest.fixture
def member(project):
    """A developer on ``project`` who is not a system administrator."""
    return seed.users.create_user(project_roles=[{"project_id": project["project_id"], "role_id": "role_worker"}])


@pytest.fixture
def source_mirror(project, storage_root):
    """The project's source folder that a legacy run and the asset routes read."""
    return delivery_verify.source_mirror(project)


@pytest.fixture
def legacy_ts(flow, admin_user, storage_root):
    """An approved TS in the executable (contract 1) form."""
    return delivery_verify.create_ts(flow, admin_user, delivery_verify.LEGACY_BODY)


@pytest.fixture
def spec_ts(flow, admin_user, storage_root):
    """An approved TS in the specification (contract 2) form with one manual case, TC-001."""
    return delivery_verify.create_ts(flow, admin_user, delivery_verify.SPEC_BODY)


@pytest.fixture
def asset_ts(flow, admin_user, source_mirror):
    """An approved specification TS that lists the fixture file ``tests/data/sample.json``; the file holds ``{}``."""
    delivery_verify.write_source(source_mirror, "tests/data/sample.json", "{}\n")
    return delivery_verify.create_ts(flow, admin_user, delivery_verify.SPEC_ASSET_BODY)


@pytest.fixture
def worktree_flow(project, flow, git_remote, storage_root):
    """``flow`` of a project connected to a real repository, with its branch and worktree created."""
    delivery_gate.connect_git(project, git_remote("main"))
    delivery_gate.open_worktree(flow)
    return flow


@pytest.fixture
def auto_ts(worktree_flow, admin_user):
    """An approved specification TS with a manual case TC-001 and an automated case TC-002, on a managed worktree."""
    return delivery_verify.create_ts(worktree_flow, admin_user, delivery_verify.SPEC_AUTO_BODY)


@pytest.fixture
def auto_root(worktree_flow):
    """The folder of ``worktree_flow``'s managed worktree: where the automated case's test file lives."""
    state = delivery_gate.open_worktree(worktree_flow)
    return delivery_gate.worktree_path(worktree_flow, state)


@pytest.fixture
def worker_token(member, spec_ts):
    """Factory: a worker bearer of ``member`` bound to a document, ``worker_token(doc, scope)``."""
    def issue(doc=None, scope="edit"):
        return seed.tokens.issue_worker_token(doc or spec_ts, member, action_scope=scope)["raw_token"]

    return issue


@pytest.fixture
def error_of():
    """Read the error code of a refusal, whichever envelope the server used."""
    def read(response):
        body = response.json()
        detail = body.get("detail", body) if isinstance(body, dict) else body
        error = detail.get("error", detail) if isinstance(detail, dict) else detail
        return error.get("code") if isinstance(error, dict) else error

    return read
