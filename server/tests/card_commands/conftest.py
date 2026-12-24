"""Fixtures of the card_commands tests: a Flow with a command card, callers of each kind, a worktree to run in."""
import pytest

from testkit import seed, wait
from testkit.fakes.card_commands import lost_process_owner, no_command_tables  # noqa: F401 -- fixtures
from testkit.fakes.command_queue import command_controller  # noqa: F401 -- fixture
from testkit.fakes.infra_process import command_start  # noqa: F401 -- fixture
from testkit.fakes.card_commands_worktree import git_goes_missing  # noqa: F401 -- fixture
from testkit.seed import card_commands, delivery_gate


@pytest.fixture
def project(admin_user):
    return seed.projects.create_project(admin_user)


@pytest.fixture
def flow(project):
    return seed.flows.create_flow(project)


@pytest.fixture
def flow_id(flow):
    return flow["group_id"]


@pytest.fixture
def card(flow, admin_user):
    """Node key of a command (``exec``) card of ``flow``."""
    return card_commands.command_card(flow, admin_user)


@pytest.fixture
def plain(project, admin_user):
    """``(flow_id, node_key)`` of a card that is not a command card (on a Flow of its own)."""
    other = seed.flows.create_flow(project)
    return other["group_id"], card_commands.plain_card(other, admin_user)


@pytest.fixture
def viewer_client(api_client, project):
    """A user who may read the project but not change it."""
    viewer = seed.users.create_user(project_roles=[{"project_id": project["project_id"], "role_id": "role_viewer"}])
    return api_client(viewer)


@pytest.fixture
def outsider_client(api_client, store):
    """A user without any role on the project."""
    return api_client(seed.users.create_user())


@pytest.fixture
def anonymous_client(api_client):
    return api_client()


@pytest.fixture
def worker_client(api_client, flow, admin_user):
    """An AI worker: the edit token of a document of the Flow is the bearer."""
    document = seed.documents.create_document(flow, admin_user)
    return api_client(token=seed.tokens.issue_worker_token(document, admin_user)["raw_token"])


@pytest.fixture
def put_commands(client, flow_id, card):
    """``put_commands([...])`` -> the answer of registering these command items on the card."""
    def put(items: list, **body):
        return client.put(f"/api/v1/flows/{flow_id}/nodes/{card}/commands", json={"commands": items, **body})

    return put


@pytest.fixture
def worktree(project, flow, storage_root, git_remote):
    """Folder of ``flow``'s worktree of a project connected to a real repository: where card commands run."""
    delivery_gate.connect_git(project, git_remote("main"))
    state = delivery_gate.open_worktree(flow)
    return delivery_gate.worktree_path(flow, state)


@pytest.fixture
def finished_run(client, flow_id):
    """``finished_run(card)`` -> the newest run of the card once it is no longer running (the run goes on in a
    thread of the server, so the history is read until it ends)."""
    def read(node_key: str) -> dict:
        def newest():
            response = client.get(f"/api/v1/flows/{flow_id}/nodes/{node_key}/command-runs")
            assert response.status_code == 200, response.text
            runs = response.json()["runs"]
            return runs[0] if runs and runs[0]["status"] != "running" else None

        return wait.until(newest, timeout=90, message="the command run did not end")

    return read
