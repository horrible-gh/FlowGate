"""A Flow that pulls its upstream branch, and the rewind of its cards."""
import pytest

from testkit.seed import flow_graph_pull, flow_graph_rewind as rewinds


@pytest.fixture
def pulls(client, project, flow, git_remote):
    remote = git_remote("main")
    return flow_graph_pull.Pulls(client, flow, rewinds.connected(project, flow, remote), remote)


@pytest.fixture
def begin(flow, admin_user):
    def go(main, **marked):
        return flow_graph_pull.begin(flow, admin_user, main, **marked)

    return go


@pytest.fixture
def rewind(client):
    def go(work, alias) -> dict:
        answer = rewinds.told(rewinds.ask(client, work, alias))
        assert answer["operation_status"] == "completed"
        return answer

    return go
