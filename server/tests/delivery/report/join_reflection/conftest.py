"""A run whose lines join on a real repository, and the reflection of its cards."""
import pytest

from testkit.seed import flow_graph_work


@pytest.fixture
def begin(flow, admin_user, worktree_root):
    def go(main, inside=()):
        return flow_graph_work.begin(flow, admin_user, main, inside)

    return go


@pytest.fixture
def told(client, flow):
    """The reflection of a card as the window reads it."""
    def read(work, alias):
        response = client.get(f"/api/v1/flows/{flow['group_id']}/nodes/{work.keys[alias]}/reflections")
        assert response.status_code == 200, response.json()
        return response.json()

    return read
