"""Fixtures shared by the workspace/terminal tests."""
import pytest

from testkit import seed
from testkit.fakes.workspace_terminal import reopen_store, terminal  # noqa: F401  (registers the fixtures)


@pytest.fixture
def project(admin_user):
    return seed.projects.create_project(admin_user)


@pytest.fixture
def flow(project):
    return seed.flows.create_flow(project)


@pytest.fixture
def new_flow(project):
    """Factory: one more Flow of the same project."""
    return lambda: seed.flows.create_flow(project)


@pytest.fixture
def base_checkout(flow):
    """The project's base source checkout as a plain folder: the start folder of a Flow without a worktree."""
    from flowgate.infra.storage import paths
    from flowgate.workspace.project.repository import projects

    root = paths.src_root(projects.get_by_id(flow["project_id"])["project_name"], "main")
    root.mkdir(parents=True, exist_ok=True)
    return root


@pytest.fixture
def actor(admin_user):
    """The administrator as the manager sees them."""
    return {"user_id": admin_user["user_id"], "is_admin": True}


@pytest.fixture
def second_admin(project):
    return {"user_id": seed.users.create_admin()["user_id"], "is_admin": True}


@pytest.fixture
def member_actor():
    return {"user_id": "plain-member", "is_admin": False}


@pytest.fixture
def member(project):
    """A signed-in user who works in the project but is not an administrator."""
    return seed.users.create_user(project_roles=[{"project_id": project["project_id"], "role_id": "role_developer"}])


@pytest.fixture
def member_client(api_client, member):
    return api_client(member)


@pytest.fixture
def outsider_client(api_client):
    """A signed-in user with no role in the project."""
    return api_client(seed.users.create_user())


@pytest.fixture
def anonymous_client(api_client):
    return api_client()


@pytest.fixture
def open_session(client, flow, base_checkout):
    """Ask for a terminal through the route: ``open_session(flow_id=..., cols=..., rows=..., client_id=...)``.
    ``status`` is 201 for a new shell and 200 for the one that lives."""

    def create(*, flow_id=None, who=None, cols=100, rows=30, status=201, **fields):
        response = (who or client).post("/api/v1/terminal/sessions",
                                        json={"flow_id": flow_id or flow["group_id"], "cols": cols, "rows": rows,
                                              **fields})
        assert response.status_code == status, response.text
        return response.json()

    return create
