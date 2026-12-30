"""Lines of cards with files in a project connected to a bare repository, and their rewind."""
import pytest

from testkit.seed import flow_graph_rewind as rewinds, flow_graph_work


@pytest.fixture
def folder(project, flow, git_remote):
    """The Flow's worktree in a project connected to a bare repository."""
    return rewinds.connected(project, flow, git_remote("main"))


@pytest.fixture
def begin(flow, admin_user, folder):
    def go(main, inside=(), **cards):
        work = flow_graph_work.begin(flow, admin_user, main, inside)
        for alias, files in cards.items():
            work.finish(alias, files)
        return work

    return go


@pytest.fixture
def rewind(client):
    def go(work, alias) -> dict:
        answer = rewinds.told(rewinds.ask(client, work, alias))
        assert answer["operation_status"] == "completed"
        return answer

    return go
