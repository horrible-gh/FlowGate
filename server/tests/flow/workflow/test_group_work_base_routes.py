"""Work base routes: ``GET``/``PATCH /api/v1/groups/{group_id}/work-base`` (user JWT; ``document.read`` reads,
``project.group.manage`` changes). The work base can change only while the Flow has no Git work."""
import pytest

from flowgate.infra.git.base import group_work
from testkit.fakes import infra_db
from testkit.fakes.flow_workflow_work_base import work_base_clock_stands_still  # noqa: F401  (fixture)
from testkit.seed import flow_workflow


def callers(api_client, outsider, viewer):
    return {"anonymous": api_client(), "outsider": api_client(outsider), "viewer": api_client(viewer)}


def work_base_path(flow):
    return f"/api/v1/groups/{flow['group_id']}/work-base"


# ── view ──

def test_view_tells_who_may_edit_it(api_client, client, viewer, flow):
    as_admin = client.get(work_base_path(flow))
    as_viewer = api_client(viewer).get(work_base_path(flow))

    assert as_admin.status_code == 200, as_admin.text
    assert as_viewer.status_code == 200, as_viewer.text
    assert (as_admin.json()["can_edit"], as_viewer.json()["can_edit"]) == (True, False)


def test_view_of_a_flow_of_a_project_without_git_cannot_be_edited(client, flow):
    view = client.get(work_base_path(flow)).json()

    assert view["git_enabled"] is False and view["work_base_editable"] is False
    assert view["reason"] == "git_disabled"


def test_view_of_a_new_flow_of_a_git_project_is_editable(client, git_flow):
    view = client.get(work_base_path(git_flow)).json()

    assert view["git_enabled"] is True and view["work_base_ref"] == "main"
    assert (view["work_base_locked"], view["lock_evidence"]) == (False, [])
    assert (view["work_base_editable"], view["reason"]) == (True, None)


def test_view_of_a_flow_whose_group_branch_exists_is_locked(client, git_flow, checkout):
    flow_workflow.start_group_branch(git_flow, checkout)

    view = client.get(work_base_path(git_flow)).json()

    assert (view["work_base_locked"], view["lock_evidence"]) == (True, ["group_branch_exists"])
    assert (view["work_base_editable"], view["reason"]) == (False, "history_locked")


def test_view_of_an_unknown_group_is_404(client, git_flow):
    response = client.get(f"/api/v1/groups/{git_flow['group_id']}9/work-base")

    assert response.status_code == 404, response.text


@pytest.mark.parametrize("who,status", [("anonymous", 401), ("outsider", 403)])
def test_view_refuses_who_may_not_read(api_client, outsider, flow, who, status):
    caller = api_client() if who == "anonymous" else api_client(outsider)

    assert caller.get(work_base_path(flow)).status_code == status


# ── change ──

def test_change_moves_a_flow_without_git_work_to_another_branch(client, git_flow):
    changed = client.patch(f"/api/v1/groups/{git_flow['group_id']}/work-base",
                           json={"work_base_ref": "feature/v0.2.0", "expected_work_base_ref": "main"})
    viewed = client.get(work_base_path(git_flow)).json()

    assert changed.status_code == 200, changed.text
    body = changed.json()
    assert body["group_id"] == git_flow["group_id"] and body["project_id"] == git_flow["project_id"]
    assert (body["work_base_ref"], body["effective_work_base_ref"]) == ("feature/v0.2.0", "feature/v0.2.0")
    assert (body["work_base_locked"], body["work_base_editable"], body["reason"]) == (False, True, None)
    assert body["updated_at"]
    assert viewed["work_base_ref"] == "feature/v0.2.0"


def test_change_from_a_work_base_that_moved_is_group_work_base_changed(client, git_flow):
    response = client.patch(work_base_path(git_flow),
                            json={"work_base_ref": "feature/v0.2.0", "expected_work_base_ref": "develop"})

    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "group_work_base_changed"
    assert client.get(work_base_path(git_flow)).json()["work_base_ref"] == "main"


def test_saving_the_stored_base_twice_in_one_moment_is_no_change_conflict_under_mysql_rules(
        store, git_flow, work_base_clock_stands_still):
    with infra_db.mysql_rules(store) as sent:
        saved = [group_work.change_group_work_base_ref(git_flow["group_id"], "main", expected="main") for _ in range(2)]

    assert [answer["work_base_ref"] for answer in saved] == ["main", "main"]
    assert saved[0]["updated_at"] == saved[1]["updated_at"]
    # Only the second save changed nothing, so only it was followed by the locking read of the group.
    after_save = [sent[at + 1] for at, text in enumerate(sent) if text.replace("`", "").startswith("UPDATE groups ")]
    assert [text.endswith("FOR UPDATE") for text in after_save] == [False, True]


def test_change_of_a_flow_whose_group_branch_exists_is_group_work_base_locked(client, git_flow, checkout):
    flow_workflow.start_group_branch(git_flow, checkout)

    response = client.patch(work_base_path(git_flow),
                            json={"work_base_ref": "feature/v0.2.0", "expected_work_base_ref": "main"})

    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "group_work_base_locked"
    assert response.json()["detail"]["details"] == {"lock_evidence": ["group_branch_exists"]}
    assert client.get(work_base_path(git_flow)).json()["work_base_ref"] == "main"


def test_change_while_a_provision_job_is_active_is_group_work_base_busy_and_keeps_the_base(client, git_flow):
    flow_workflow.provision_job(git_flow)

    response = client.patch(f"/api/v1/groups/{git_flow['group_id']}/work-base",
                            json={"work_base_ref": "feature/v0.2.0", "expected_work_base_ref": "main"})
    viewed = client.get(work_base_path(git_flow)).json()

    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "group_work_base_busy"
    assert (viewed["work_base_ref"], viewed["reason"], viewed["work_base_editable"]) == ("main", "provision_busy", False)


def test_provision_job_registered_after_the_read_refuses_the_change_at_the_row_lock(
        client, git_flow, race_after_work_base_read):
    race_after_work_base_read(lambda: flow_workflow.provision_job(git_flow))

    response = client.patch(f"/api/v1/groups/{git_flow['group_id']}/work-base",
                            json={"work_base_ref": "feature/v0.2.0", "expected_work_base_ref": "main"})

    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "group_work_base_busy"
    assert client.get(work_base_path(git_flow)).json()["work_base_ref"] == "main"


def test_competing_change_between_the_read_and_the_row_lock_is_group_work_base_changed_and_wins(
        client, git_flow, race_after_work_base_read):
    race_after_work_base_read(lambda: flow_workflow.set_work_base(git_flow, "feature/v0.2.0"))

    response = client.patch(f"/api/v1/groups/{git_flow['group_id']}/work-base",
                            json={"work_base_ref": "main", "expected_work_base_ref": "main"})

    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "group_work_base_changed"
    assert client.get(work_base_path(git_flow)).json()["work_base_ref"] == "feature/v0.2.0"


def test_change_in_a_project_without_git_is_group_work_base_git_disabled(client, flow):
    response = client.patch(work_base_path(flow), json={"work_base_ref": "main", "expected_work_base_ref": None})

    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "group_work_base_git_disabled"


def test_change_to_a_branch_the_repository_lacks_is_404(client, git_flow):
    response = client.patch(work_base_path(git_flow), json={"work_base_ref": "nowhere", "expected_work_base_ref": "main"})

    assert response.status_code == 404, response.text
    assert response.json()["detail"]["code"] == "group_work_base_not_found"
    assert response.json()["detail"]["details"] == {"work_base_ref": "nowhere"}


def test_change_to_a_remote_only_branch_is_refused(client, git_flow):
    response = client.patch(work_base_path(git_flow),
                            json={"work_base_ref": "remote-only", "expected_work_base_ref": "main"})

    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "group_work_base_remote_only"


@pytest.mark.parametrize("body,code,field", [
    ({}, "group_work_base_invalid", "work_base_ref"),
    ({"work_base_ref": "  "}, "group_work_base_invalid", "work_base_ref"),
    ({"work_base_ref": "main"}, "group_work_base_expected_required", "expected_work_base_ref"),
    ({"work_base_ref": "main", "expected_work_base_ref": 5}, "group_work_base_invalid", "expected_work_base_ref"),
], ids=["no-ref", "blank-ref", "no-expected", "expected-not-text"])
def test_change_names_the_field_it_refuses(client, flow, body, code, field):
    response = client.patch(work_base_path(flow), json=body)

    assert response.status_code == 422, response.text
    assert response.json()["detail"]["code"] == code
    assert response.json()["detail"]["details"] == {"field": field}


def test_change_refuses_a_body_that_is_not_an_object(client, flow):
    response = client.patch(work_base_path(flow), json=["main"])

    assert response.status_code == 422, response.text
    assert response.json()["detail"]["details"] == {"field": "body"}


@pytest.mark.parametrize("who,status", [("anonymous", 401), ("outsider", 403), ("viewer", 403)])
def test_change_refuses_who_may_not_manage_flows(api_client, client, outsider, viewer, git_flow, who, status):
    caller = callers(api_client, outsider, viewer)[who]

    response = caller.patch(work_base_path(git_flow),
                            json={"work_base_ref": "feature/v0.2.0", "expected_work_base_ref": "main"})

    assert response.status_code == status
    assert client.get(work_base_path(git_flow)).json()["work_base_ref"] == "main"

