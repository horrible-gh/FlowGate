"""Source-card order test setup."""
import pytest

from testkit.seed import flow_graph_pull, flow_graph_rewind as rewinds, flow_graph_work, flow_source_line


@pytest.fixture
def begin(client, project, flow, admin_user, git_remote):
    """``begin(main, inside, mode=, a=files)``: the run of the drawing with the named cards finished."""
    def go(main, inside=(), mode=None, **done):
        remote = git_remote("main")
        folder = rewinds.connected(project, flow, remote)
        work = flow_graph_work.begin(flow, admin_user, [main], inside, mode=mode)
        for field, value in (("auto_approve", False), ("merge_mode", "hold")) if "g" in work.keys else ():
            saved = client.patch(f"/api/v1/flows/{flow['group_id']}/nodes/{work.keys['g']}/settings",
                                 json={"field": field, "value": value})
            assert saved.status_code == 200, saved.text
        for alias, files in done.items():
            work.finish(alias, files)
        return flow_source_line.Line(work, flow_graph_pull.Pulls(client, flow, folder, remote))

    return go
