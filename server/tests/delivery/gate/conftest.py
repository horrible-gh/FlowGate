"""Fixtures of the delivery/gate tests: a project, a Flow, a user without a role, a connected repository and a
provisioned Git-integrated Flow (``slot``)."""
import pytest

from testkit import seed
from testkit.fakes.delivery_gate import (  # noqa: F401 -- fixtures served to this folder
    commit_answer, gate_notices, merge_session_rows, merge_workspace_steps, scope_record,
)
from testkit.fakes.flow_graph import short_flow_guard_wait  # noqa: F401 -- served to this folder
from testkit.seed import delivery_gate, infra_git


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
def remote(git_remote):
    return git_remote("main")


@pytest.fixture
def slot(store, git_remote):
    """``infra_git.Slot`` of a Git-integrated project whose Flow has its worktree (git missing: skipped)."""
    return infra_git.provision(infra_git.integrated_slot(git_remote("main")))


@pytest.fixture
def connected(project, remote, storage_root):
    """``project`` with an enabled Git config and a cloned base checkout."""
    delivery_gate.connect_git(project, remote)
    return project


@pytest.fixture
def worktree_flow(connected, flow):
    """``flow`` of the connected project with its branch and worktree created."""
    state = delivery_gate.open_worktree(flow)
    return {**flow, "branch": state["branch"], "path": delivery_gate.worktree_path(flow, state)}


@pytest.fixture
def member(project):
    """A developer on ``project`` who is not a system administrator."""
    return seed.users.create_user(project_roles=[{"project_id": project["project_id"], "role_id": "role_worker"}])


@pytest.fixture
def member_client(api_client, member):
    return api_client(member)


@pytest.fixture
def gate_run(client, admin_user, flow):
    """Factory: ``gate_run(**settings)`` starts ``flow`` on ``R -> gate`` with the gate's settings (manual confirm,
    ``merge_mode="hold"`` unless given) and returns ``{"flow_id", "run_id", "gate", "root", "root_doc"}``.
    The run waits idle at the open gate."""
    def start(**settings):
        keys = delivery_gate.gate_flow(flow, admin_user)
        for field, value in {"auto_approve": False, "merge_mode": "hold", **settings}.items():
            saved = client.patch(f"/api/v1/flows/{flow['group_id']}/nodes/{keys['gate']}/settings",
                                 json={"field": field, "value": value})
            assert saved.status_code == 200, saved.json()
        started = client.post(f"/api/v1/flows/{flow['group_id']}/runs", json={"revision_no": None})
        assert started.status_code == 201, started.json()
        return {**keys, "flow_id": flow["group_id"], "run_id": started.json()["run"]["run_id"]}

    return start


@pytest.fixture
def worker(store):
    """This process runs gate jobs: ``delivery_gate.run_job(job_id)`` claims and runs one."""
    return delivery_gate.job_worker()
