"""A confirm card inside a subflow only passes or rejects: its stored Git settings are never used and none can be
turned on there, and its decision does not count as one of the Flow (completion, automatic archive, end cleanup)."""
import json

import pytest

from flowgate.delivery.gate.decisions import repository as decisions
from flowgate.delivery.gate.decisions.publish import auto_archive, cleanup
from flowgate.infra.db.connection import get_store
from testkit import git
from testkit.seed import delivery_gate, documents, flow_graph, flow_graph_work


def patch(client, flow, node_key, field, value):
    return client.patch(f"/api/v1/flows/{flow['group_id']}/nodes/{node_key}/settings",
                        json={"field": field, "value": value})


def set_card(client, flow, node_key, **values):
    for field, value in values.items():
        response = patch(client, flow, node_key, field, value)
        assert response.status_code == 200, response.json()


def move(client, flow, cards, subflow):
    version = flow_graph.canvas_request(flow)["draft_version"]
    response = client.post(f"/api/v1/flows/{flow['group_id']}/graph/draft/move",
                           json={"draft_version": version, "cards": cards, "subflow": subflow})
    assert response.status_code == 200, response.json()


def confirm(client, work, alias):
    return client.post(f"/api/v1/runs/{work.run_id}/nodes/{work.keys[alias]}/gate-decision",
                       json={"decision": "confirm", "request_id": f"confirm-{alias}"})


def archive_state(client, flow):
    return client.get(f"/api/v1/flows/{flow['group_id']}/archive").json()


def drawn(flow, admin_user, main, inside):
    """The requirement written and the Flow drawn, not confirmed yet."""
    documents.create_document(flow, admin_user, type_code="R", title="Requirement")
    return flow_graph.drawn(flow, admin_user, main, inside)


def begin(flow, admin_user, keys):
    flow_graph.confirm_stored(flow, admin_user)
    work = flow_graph_work.Work(flow, admin_user, keys)
    work.start()
    return work


def test_a_gate_moved_inside_with_merge_settings_passes_without_touching_git(client, flow, project, admin_user,
                                                                             git_remote):
    delivery_gate.connect_git(project, git_remote("main"))
    folder = delivery_gate.worktree_path(flow, delivery_gate.open_worktree(flow))
    keys = drawn(flow, admin_user, ["r g s b"], ["start x end"])
    set_card(client, flow, keys["g"], auto_approve=False, merge_mode="merge", keep_branch=True)
    move(client, flow, [keys["g"]], keys["s"])
    work = begin(flow, admin_user, keys)
    (folder / "left.txt").write_text("not committed\n", encoding="utf-8")
    before = git.run(["rev-parse", "HEAD", "main"], folder)

    response = confirm(client, work, "g")

    assert response.status_code == 200, response.json()
    assert work.states()["g"] == "done"
    assert git.run(["rev-parse", "HEAD", "main"], folder) == before
    assert git.run(["status", "--porcelain"], folder).split() == ["??", "left.txt"]
    (decision,) = decisions.decisions_of_group(flow["group_id"])
    assert decision["status"] == decisions.SUCCEEDED and decision["job_id"] is None
    assert decision["settings"]["shown"]["merge_mode"] == "merge"
    assert decision["settings"]["effective"]["git_apply"] is False


@pytest.mark.parametrize("field, value", [("merge_mode", "merge"), ("merge_mode", "commit"), ("push", True),
                                          ("keep_branch", True), ("merge_target", "origin"),
                                          ("merge_target_branch", "main")])
def test_a_git_setting_cannot_be_turned_on_inside(client, flow, admin_user, field, value):
    keys = flow_graph.drawn(flow, admin_user, ["r s b"], ["start g end"])

    response = patch(client, flow, keys["g"], field, value)

    assert response.status_code == 409, response.json()
    error = response.json()["error"]
    assert (error["code"], error["params"]["field"]) == ("subflow_gate_git_not_allowed", field)


def test_a_git_setting_can_be_turned_off_inside_and_comes_back_outside(client, flow, admin_user):
    keys = flow_graph.drawn(flow, admin_user, ["r g2 s b"], ["start g end"])

    inside, outside = (patch(client, flow, keys[alias], "merge_mode", "hold") for alias in ("g", "g2"))
    move(client, flow, [keys["g"]], None)
    allowed = patch(client, flow, keys["g"], "merge_mode", "commit")

    assert inside.status_code == outside.status_code == allowed.status_code == 200
    assert inside.json()["git_apply_allowed"] is False
    assert "git_apply_allowed" not in outside.json() and "git_apply_allowed" not in allowed.json()


@pytest.mark.parametrize("main, inside, counted", [(["r s b"], ["start g end"], False),
                                                   (["r s g2 b"], ["start x end"], True)],
                         ids=["only inside", "on the main canvas"])
def test_only_a_gate_of_the_main_canvas_completes_the_flow(client, flow, admin_user, main, inside, counted):
    keys = drawn(flow, admin_user, main, inside)
    gate = "g2" if counted else "g"
    set_card(client, flow, keys[gate], auto_approve=False, merge_mode="hold")
    work = begin(flow, admin_user, keys)
    if counted:
        work.finish("x")
    assert confirm(client, work, gate).status_code == 200
    get_store()._execute("UPDATE gate_decisions SET settings_json = ?", [json.dumps({"effective": {"archive": True}})])
    work.finish("b")

    assert work.idle_reason() == "completed"
    assert archive_state(client, flow)["completed"] is counted
    assert (auto_archive.archiving_actor(flow["group_id"], work.run_id) is not None) is counted
    assert (cleanup.blocker(flow["group_id"], work.run_id) != "no_gate_decision") is counted
