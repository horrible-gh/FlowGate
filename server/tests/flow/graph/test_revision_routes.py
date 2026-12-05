"""``POST /flows/{flow_id}/graph/revisions``: confirm the draft as the next revision (the first one assigns the Flow to
Graph and binds its root document); the checks refuse in a fixed order and write nothing."""
import pytest

from flowgate.workspace.document.workflow import process
from flowgate.workspace.project.repository import groups
from testkit.seed import flow_graph


def revisions_path(flow):
    return f"/api/v1/flows/{flow['group_id']}/graph/revisions"


def line_draft(flow, user):
    return flow_graph.save_draft(flow, user, [flow_graph.root("r"), flow_graph.card("a")], [("r", "a")])


def graph_body(client, flow):
    return client.get(f"/api/v1/flows/{flow['group_id']}/graph").json()


def test_first_confirmation_creates_revision_one_and_binds_the_root(client, flow, admin_user):
    draft = line_draft(flow, admin_user)

    response = client.post(revisions_path(flow), json={"draft_version": draft["draft_version"],
                                                       "base_revision_no": None})

    assert response.status_code == 201, response.json()
    body = response.json()
    assert body["revision_no"] == 1 and body["confirmed_by"] == admin_user["user_id"]
    assert body["ownership"]["state"] == "graph"
    assert body["root_binding"]["status"] == "bound"
    assert body["root_binding"]["node_key"] == draft["keys"]["r"]
    after = graph_body(client, flow)
    assert after["draft"] is None and after["latest_revision"]["revision_no"] == 1


def test_next_confirmation_names_the_base_revision_and_inherits_the_binding(client, flow, admin_user):
    first = flow_graph.linear(flow, admin_user, 1)
    keys = first["keys"]
    draft = flow_graph.save_draft(flow, admin_user, [
        flow_graph.kept(flow_graph.root("r"), keys["r"]), flow_graph.kept(flow_graph.card("a"), keys["a"]),
        flow_graph.card("b")], [(keys["r"], keys["a"]), (keys["a"], "b")])

    response = client.post(revisions_path(flow), json={"draft_version": draft["draft_version"],
                                                       "base_revision_no": first["revision_no"]})

    assert response.status_code == 201, response.json()
    assert response.json()["revision_no"] == first["revision_no"] + 1
    assert response.json()["root_binding"]["status"] == "inherited"


def test_confirmation_on_an_outdated_base_revision_is_a_conflict(client, flow, admin_user):
    first = flow_graph.linear(flow, admin_user, 1)
    keys = first["keys"]
    draft = flow_graph.save_draft(flow, admin_user, [flow_graph.kept(flow_graph.root("r"), keys["r"])])

    response = client.post(revisions_path(flow), json={"draft_version": draft["draft_version"],
                                                       "base_revision_no": None})

    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "revision_conflict"
    assert error["params"]["latest_revision_no"] == first["revision_no"]
    assert graph_body(client, flow)["draft"]["draft_version"] == draft["draft_version"]


def test_confirmation_without_a_draft_is_not_found(client, flow):
    response = client.post(revisions_path(flow), json={"draft_version": 1})

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "draft_not_found"


def test_confirmation_of_another_draft_version_is_a_conflict(client, flow, admin_user):
    draft = line_draft(flow, admin_user)

    response = client.post(revisions_path(flow), json={"draft_version": draft["draft_version"] + 1})

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "draft_version_conflict"
    assert graph_body(client, flow)["ownership"]["state"] == "unassigned"


def test_confirmation_of_an_invalid_draft_lists_its_issues_and_keeps_the_flow_unassigned(client, flow, admin_user):
    draft = flow_graph.save_draft(flow, admin_user, [])

    response = client.post(revisions_path(flow), json={"draft_version": draft["draft_version"]})

    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "graph_validation_failed"
    assert "empty_graph" in [issue["code"] for issue in error["params"]["issues"]]
    after = graph_body(client, flow)
    assert after["ownership"]["state"] == "unassigned" and after["latest_revision"] is None


@pytest.mark.parametrize("body, field", [
    ({}, "draft_version"),
    ({"draft_version": 0}, "draft_version"),
    ({"draft_version": 1, "base_revision_no": 0}, "base_revision_no"),
    ({"draft_version": 1, "base_revision_no": "1"}, "base_revision_no"),
    ([1], "body"),
])
def test_confirmation_with_an_invalid_body_is_refused(client, flow, body, field):
    response = client.post(revisions_path(flow), json=body)

    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "invalid_request"
    assert field in [item["field"] for item in error["params"]["errors"]]


def test_confirmation_is_refused_without_credentials_or_write_permission(api_client, client, flow, outsider,
                                                                         admin_user):
    draft = line_draft(flow, admin_user)
    body = {"draft_version": draft["draft_version"]}

    assert api_client().post(revisions_path(flow), json=body).status_code == 401
    assert api_client(outsider).post(revisions_path(flow), json=body).status_code == 403
    assert graph_body(client, flow)["latest_revision"] is None


def test_confirmation_on_a_missing_flow_is_not_found(client, flow):
    response = client.post(f"/api/v1/flows/{flow['group_id']}x/graph/revisions", json={"draft_version": 1})

    assert response.status_code == 404


@pytest.mark.parametrize("change, code", [
    (lambda flow, user: groups.set_archive(flow["group_id"], True, user["user_id"]), "flow_archived"),
    (lambda flow, user: process.dispose_group(flow["group_id"], "other", "Dropped"), "flow_disposed"),
])
def test_confirmation_on_an_archived_or_disposed_flow_is_refused(client, flow, admin_user, change, code):
    draft = line_draft(flow, admin_user)
    change(flow, admin_user)

    response = client.post(revisions_path(flow), json={"draft_version": draft["draft_version"]})

    assert response.status_code == 409
    assert response.json()["error"]["code"] == code
