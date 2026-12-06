"""Work base refusals the other work base tests do not reach: a base checkout that is gone, an archived or disposed Flow,
a branch that is another Flow's worktree, a save that fails, and a ref that is not a branch name. Routes:
``GET``/``PATCH /api/v1/groups/{group_id}/work-base``."""
from flowgate.delivery.gate.merge import review
from flowgate.workspace.project.repository import groups
from testkit import seed
from testkit.fakes.flow_workflow_work_base import failing_work_base_save  # noqa: F401  (fixture)
from testkit.seed import flow_workflow


def work_base_path(flow):
    return f"/api/v1/groups/{flow['group_id']}/work-base"


def change_to(client, flow, ref):
    return client.patch(work_base_path(flow), json={"work_base_ref": ref, "expected_work_base_ref": "main"})


# ── view ──

def test_view_of_a_flow_whose_base_checkout_is_gone_says_checkout_unavailable(client, git_flow, checkout):
    flow_workflow.remove_checkout(checkout)

    view = client.get(work_base_path(git_flow)).json()

    assert (view["git_enabled"], view["reason"], view["work_base_editable"]) == (True, "checkout_unavailable", False)
    assert view["work_base_ref"] == "main"


def test_view_of_a_disposed_flow_says_disposed_and_is_not_editable(client, git_flow):
    flow_workflow.dispose(git_flow)

    view = client.get(work_base_path(git_flow)).json()

    assert (view["reason"], view["work_base_editable"]) == ("disposed", False)


# ── change ──

def test_change_of_an_archived_flow_is_flow_archived_and_keeps_the_base(client, git_flow, admin_user):
    groups.set_archive(git_flow["group_id"], True, admin_user["user_id"])

    response = change_to(client, git_flow, "feature/v0.2.0")

    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "flow_archived"
    assert client.get(work_base_path(git_flow)).json()["work_base_ref"] == "main"


def test_change_of_a_flow_whose_base_checkout_is_gone_is_checkout_unavailable_and_keeps_the_base(client, git_flow, checkout):
    flow_workflow.remove_checkout(checkout)

    response = change_to(client, git_flow, "feature/v0.2.0")

    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "group_work_base_checkout_unavailable"
    assert client.get(work_base_path(git_flow)).json()["work_base_ref"] == "main"


def test_change_to_the_worktree_branch_of_another_flow_is_group_work_base_internal(client, project, git_flow, checkout):
    other = seed.flows.create_flow(project)
    flow_workflow.start_worktree(project, other, checkout)
    branch = review.worktree_branch_name(other["project_id"], other.get("module") or "none", other["group_id"])

    response = change_to(client, git_flow, branch)

    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "group_work_base_internal"
    assert response.json()["detail"]["details"] == {"connected_group_id": other["group_id"]}
    assert client.get(work_base_path(git_flow)).json()["work_base_ref"] == "main"


def test_change_whose_save_fails_is_group_work_base_update_failed_and_keeps_the_base(client, git_flow, failing_work_base_save):
    response = change_to(client, git_flow, "feature/v0.2.0")

    assert response.status_code == 500, response.text
    assert response.json()["detail"]["code"] == "group_work_base_update_failed"
    assert client.get(work_base_path(git_flow)).json()["work_base_ref"] == "main"


def test_change_to_the_head_ref_is_group_work_base_invalid(client, git_flow):
    response = change_to(client, git_flow, "HEAD")

    assert response.status_code == 422, response.text
    assert response.json()["detail"]["code"] == "group_work_base_invalid"
    assert client.get(work_base_path(git_flow)).json()["work_base_ref"] == "main"
