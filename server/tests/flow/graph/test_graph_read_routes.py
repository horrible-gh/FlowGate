"""``GET /flows/{flow_id}/graph`` (draft, latest revision, ownership, policy states) and
``GET /flows/{flow_id}/graph/revisions/{revision_no}`` (one confirmed revision with its root binding)."""
import pytest

from testkit.seed import flow_graph


def graph_path(flow):
    return f"/api/v1/flows/{flow['group_id']}/graph"


def test_graph_of_a_new_flow_has_no_draft_and_no_revision(client, flow):
    response = client.get(graph_path(flow))

    assert response.status_code == 200, response.json()
    body = response.json()
    assert body["flow_id"] == flow["group_id"]
    assert body["draft"] is None and body["latest_revision"] is None
    assert body["ownership"]["state"] == "unassigned"
    assert "policies" in body


def test_graph_shows_the_saved_draft_with_its_cards(client, flow, admin_user):
    draft = flow_graph.save_draft(flow, admin_user, [flow_graph.root("r"), flow_graph.card("a")], [("r", "a")])

    body = client.get(graph_path(flow)).json()

    assert body["draft"]["draft_version"] == draft["draft_version"]
    assert {node["node_key"] for node in body["draft"]["nodes"]} == set(draft["keys"].values())
    assert [(edge["source"], edge["target"]) for edge in body["draft"]["edges"]] == [
        (draft["keys"]["r"], draft["keys"]["a"])]
    assert body["latest_revision"] is None


def test_graph_after_a_confirmation_shows_the_latest_revision(client, flow, admin_user):
    graph = flow_graph.linear(flow, admin_user, 2)

    body = client.get(graph_path(flow)).json()

    assert body["ownership"]["state"] == "graph"
    assert body["ownership"]["graph_revision_no"] == graph["revision_no"]
    assert body["draft"] is None
    latest = body["latest_revision"]
    assert latest["revision_no"] == graph["revision_no"]
    assert {node["node_key"] for node in latest["nodes"]} == set(graph["keys"].values())
    assert all(node["hold"] is False and "title_state" in node for node in latest["nodes"])


def test_graph_read_is_refused_without_credentials_or_read_permission(api_client, flow, outsider):
    assert api_client().get(graph_path(flow)).status_code == 401
    assert api_client(outsider).get(graph_path(flow)).status_code == 403


def test_graph_of_a_missing_flow_is_not_found(client, flow):
    response = client.get(f"/api/v1/flows/{flow['group_id']}x/graph")

    assert response.status_code == 404


def test_graph_read_with_a_malformed_canvas_client_id_is_refused(client, flow):
    response = client.get(graph_path(flow), headers={"x-canvas-client-id": "bad id!"})

    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "invalid_request"
    assert error["params"]["errors"] == [{"field": "header.x-canvas-client-id", "reason": "invalid_format"}]


def test_revision_read_returns_the_confirmed_cards_and_root_binding(client, flow, admin_user):
    graph = flow_graph.linear(flow, admin_user, 1)

    response = client.get(f"/api/v1/flows/{flow['group_id']}/graph/revisions/{graph['revision_no']}")

    assert response.status_code == 200, response.json()
    revision = response.json()["revision"]
    assert revision["revision_no"] == graph["revision_no"]
    assert {node["node_key"] for node in revision["nodes"]} == set(graph["keys"].values())
    binding = revision["root_binding"]
    assert binding["node_key"] == graph["keys"]["r"]
    assert binding["doc_id"] == graph["root_binding"]["doc_id"]


def test_an_earlier_revision_stays_readable_after_the_next_confirmation(client, flow, admin_user):
    first = flow_graph.linear(flow, admin_user, 1)
    keys = first["keys"]
    second = flow_graph.confirm(flow, admin_user, [
        flow_graph.kept(flow_graph.root("r"), keys["r"]), flow_graph.kept(flow_graph.card("a"), keys["a"]),
        flow_graph.card("b")], [(keys["r"], keys["a"]), (keys["a"], "b")])

    old = client.get(f"{graph_path(flow)}/revisions/{first['revision_no']}").json()["revision"]
    new = client.get(f"{graph_path(flow)}/revisions/{second['revision_no']}").json()["revision"]

    assert second["revision_no"] == first["revision_no"] + 1
    assert len(old["nodes"]) == 2 and len(new["nodes"]) == 3


@pytest.mark.parametrize("revision_no", ["0", "abc", "-1", "1.5"])
def test_revision_read_with_a_number_that_is_not_positive_is_refused(client, flow, revision_no):
    response = client.get(f"{graph_path(flow)}/revisions/{revision_no}")

    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "invalid_request"
    assert error["params"]["errors"] == [{"field": "revision_no", "reason": "not_positive_integer"}]


def test_revision_read_of_a_revision_that_does_not_exist_is_not_found(client, flow, admin_user):
    graph = flow_graph.linear(flow, admin_user, 1)

    response = client.get(f"{graph_path(flow)}/revisions/{graph['revision_no'] + 1}")

    assert response.status_code == 404
    error = response.json()["error"]
    assert error["code"] == "revision_not_found"
    assert error["params"]["revision_no"] == graph["revision_no"] + 1


def test_revision_read_is_refused_without_credentials_or_read_permission(api_client, flow, outsider, admin_user):
    graph = flow_graph.linear(flow, admin_user, 1)
    path = f"{graph_path(flow)}/revisions/{graph['revision_no']}"

    assert api_client().get(path).status_code == 401
    assert api_client(outsider).get(path).status_code == 403
