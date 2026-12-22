"""Deleting a branch that Flows use as their work base: every Flow protects it until it is discarded or deleted."""
import pytest

from testkit import seed
from testkit.seed import delivery_gate, flow_workflow

BRANCH = "topic/base"


@pytest.fixture
def based_flow(client, connected):
    """Factory: a new Flow of the connected project whose work base is the local branch ``BRANCH``."""
    created = client.post(f"/api/v1/projects/{connected['project_id']}/git/branches",
                          json={"name": BRANCH, "source_branch": "main"})
    assert created.status_code == 200, created.text

    def make():
        flow = seed.flows.create_flow(connected)
        flow_workflow.set_work_base(flow, BRANCH)
        return flow

    return make


def put_in_state(flow, owner, state):
    from flowgate.workspace.project.repository import groups

    if state == "archived":
        groups.set_archive(flow["group_id"], True, "seed")
    elif state == "final_approved":
        delivery_gate.root_document(flow, owner, review_status="wf_done")
    elif state == "closed":
        flow_workflow.set_group_status(flow, "closed")


def delete_branch(client, project):
    return client.delete(f"/api/v1/projects/{project['project_id']}/git/branches/{BRANCH}")


@pytest.mark.parametrize("state", ["in_progress", "archived", "final_approved"])
def test_branch_used_only_by_a_discarded_flow_is_deleted(client, admin_user, connected, based_flow, state):
    flow = based_flow()
    put_in_state(flow, admin_user, state)
    flow_workflow.dispose(flow)

    response = delete_branch(client, connected)

    assert response.status_code == 200, response.text
    assert response.json()["deleted"] is True


@pytest.mark.parametrize("state", ["in_progress", "archived", "final_approved", "closed"])
def test_branch_used_by_a_flow_that_is_not_discarded_is_kept(client, admin_user, connected, based_flow, state):
    flow = based_flow()
    put_in_state(flow, admin_user, state)

    response = delete_branch(client, connected)

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "branch_is_group_work_base"
    assert flow["group_id"] in response.text


def test_refusal_names_only_the_flows_that_are_not_discarded(client, connected, based_flow):
    discarded, active = based_flow(), based_flow()
    flow_workflow.dispose(discarded)

    response = delete_branch(client, connected)

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "branch_is_group_work_base"
    assert response.json()["error"]["details"]["connected_group_ids"] == [active["group_id"]]
