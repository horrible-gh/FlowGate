"""``GET /flows/{flow_id}/canvas`` (the drawn Flow: definition view, cards, run band, positions) and
``PUT /flows/{flow_id}/canvas/layout`` (Flow-wide card positions and the person's own viewport)."""
import pytest

from flowgate.flow.graph.store import definition_store
from flowgate.workspace.document.workflow import process
from flowgate.workspace.project.repository import groups
from testkit import seed
from testkit.seed import flow_graph


def canvas_path(flow):
    return f"/api/v1/flows/{flow['group_id']}/canvas"


def layout_path(flow):
    return f"/api/v1/flows/{flow['group_id']}/canvas/layout"


def drawn(client, flow, node_key, **params):
    body = client.get(canvas_path(flow), params=params).json()
    return next(node for node in body["nodes"] if node["node_key"] == node_key)


def test_canvas_of_an_unassigned_flow_draws_its_draft(client, flow, admin_user):
    draft = flow_graph.save_draft(flow, admin_user, [flow_graph.root("r"), flow_graph.card("a")], [("r", "a")])

    response = client.get(canvas_path(flow))

    assert response.status_code == 200, response.json()
    body = response.json()
    assert body["flow_id"] == flow["group_id"] and body["ownership"]["state"] == "unassigned"
    assert body["view"] == {"mode": "draft", "revision_no": None, "draft_version": draft["draft_version"]}
    assert set(draft["keys"].values()) <= {node["node_key"] for node in body["nodes"]}
    assert body["run"] is None


def test_canvas_of_a_graph_flow_draws_the_latest_revision_and_its_run(client, flow, admin_user):
    graph = flow_graph.linear(flow, admin_user, 1)
    run = flow_graph.start(flow, admin_user)

    body = client.get(canvas_path(flow)).json()

    assert body["view"]["mode"] == "revision" and body["view"]["revision_no"] == graph["revision_no"]
    assert body["graph"]["latest_revision_no"] == graph["revision_no"]
    assert body["graph"]["root_binding"]["node_key"] == graph["keys"]["r"]
    assert body["run"]["run_id"] == run["run_id"]
    assert all(node.get("card_ref") for node in body["nodes"] if node["node_key"] in graph["keys"].values())


def test_canvas_draft_view_draws_the_draft_beside_the_revision(client, flow, admin_user):
    graph = flow_graph.linear(flow, admin_user, 1)
    keys = graph["keys"]
    draft = flow_graph.save_draft(flow, admin_user, [
        flow_graph.kept(flow_graph.root("r"), keys["r"]), flow_graph.kept(flow_graph.card("a"), keys["a"]),
        flow_graph.card("b")], [(keys["r"], keys["a"]), (keys["a"], "b")])

    body = client.get(canvas_path(flow), params={"view": "draft"}).json()
    latest = client.get(canvas_path(flow), params={"view": "latest"}).json()

    assert body["view"] == {"mode": "draft", "revision_no": None, "draft_version": draft["draft_version"]}
    assert draft["keys"]["b"] in {node["node_key"] for node in body["nodes"]}
    assert latest["view"]["mode"] == "revision"
    assert draft["keys"]["b"] not in {node["node_key"] for node in latest["nodes"]}


def test_canvas_latest_view_draws_a_newer_revision_than_the_one_the_run_holds(client, flow, admin_user, monkeypatch):
    # F187-2: an idle run takes a Canvas save at once; this case is a confirmed revision the run has not taken (a save
    # whose adoption was refused), so here the save keeps its draft.
    from flowgate.flow.graph.engine import graph_service
    monkeypatch.setattr(graph_service, "_adopt_when_idle", lambda *args, **kwargs: None)
    first = flow_graph.linear(flow, admin_user, 1)
    run = flow_graph.start(flow, admin_user)
    record = definition_store.revision(flow["group_id"], first["revision_no"])
    body = {"draft_version": 0,
            "nodes": [dict(node, client_key=None) for node in record["nodes"]]
            + [{"client_key": "tmp_b", "node_type": "custom", "label": "Added"}],
            "edges": [dict(edge, client_key=None) for edge in record["edges"]]}
    saved = client.put(f"/api/v1/flows/{flow['group_id']}/graph/draft", json=body)
    assert saved.status_code == 200, saved.json()
    added = saved.json()["key_map"]["tmp_b"]
    confirmed = client.post(f"/api/v1/flows/{flow['group_id']}/graph/revisions",
                            json={"draft_version": saved.json()["draft_version"], "base_revision_no": first["revision_no"]})
    assert confirmed.status_code == 201, confirmed.json()

    held = client.get(canvas_path(flow)).json()
    latest = client.get(canvas_path(flow), params={"view": "latest"}).json()

    second = confirmed.json()["revision_no"]
    assert second == first["revision_no"] + 1
    assert held["run"]["run_id"] == run["run_id"] and held["run"]["revision_no"] == first["revision_no"]
    assert held["view"]["mode"] == "revision" and held["view"]["revision_no"] == first["revision_no"]
    assert added not in {node["node_key"] for node in held["nodes"]}
    assert latest["view"]["revision_no"] == second and latest["run"]["revision_no"] == first["revision_no"]
    assert latest["graph"]["latest_revision_no"] == second
    assert {first["keys"]["a"], added} <= {node["node_key"] for node in latest["nodes"]}


def test_canvas_draft_view_without_a_draft_is_not_found(client, flow, admin_user):
    flow_graph.linear(flow, admin_user, 1)

    response = client.get(canvas_path(flow), params={"view": "draft"})

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "draft_not_found"


@pytest.mark.parametrize("params, headers, field", [
    ({"view": "everything"}, {}, "view"),
    ({}, {"x-canvas-client-id": "has space"}, "header.x-canvas-client-id"),
])
def test_canvas_with_an_invalid_view_or_client_id_is_refused(client, flow, params, headers, field):
    response = client.get(canvas_path(flow), params=params, headers=headers)

    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "invalid_request"
    assert [item["field"] for item in error["params"]["errors"]] == [field]


def test_canvas_is_refused_without_credentials_or_read_permission(api_client, flow, outsider):
    assert api_client().get(canvas_path(flow)).status_code == 401
    assert api_client(outsider).get(canvas_path(flow)).status_code == 403


def test_canvas_of_a_missing_flow_is_not_found(client, flow):
    response = client.get(f"/api/v1/flows/{flow['group_id']}x/canvas")

    assert response.status_code == 404


def test_layout_saves_positions_of_drawn_cards_and_ignores_unknown_ones(client, flow, admin_user):
    keys = flow_graph.linear(flow, admin_user, 1)["keys"]
    positions = [{"node_key": keys["a"], "x": 120, "y": -40.5}, {"node_key": "gn_nowhere", "x": 1, "y": 2}]

    response = client.put(layout_path(flow), json={"positions": positions})

    assert response.status_code == 200, response.json()
    body = response.json()
    assert body["saved_positions"] == 1 and body["viewport_saved"] is False
    assert body["ignored"] == [{"node_key": "gn_nowhere", "reason": "unknown_node_key"}]
    position = drawn(client, flow, keys["a"])["position"]
    assert (position["x"], position["y"]) == (120, -40.5)


def test_layout_saves_the_viewport_of_the_person_only(api_client, client, flow, admin_user):
    flow_graph.linear(flow, admin_user, 1)

    response = client.put(layout_path(flow), json={"viewport": {"x": 10, "y": 20, "zoom": 1.5}})
    other = api_client(seed.users.create_admin()).get(canvas_path(flow)).json()

    assert response.status_code == 200, response.json()
    assert response.json()["saved_positions"] == 0 and response.json()["viewport_saved"] is True
    viewport = client.get(canvas_path(flow)).json()["viewport"]
    assert (viewport["x"], viewport["y"], viewport["zoom"]) == (10, 20, 1.5)
    assert other["viewport"] is None or other["viewport"].get("zoom") != 1.5


@pytest.mark.parametrize("body, field, reason", [
    ({}, "positions", "empty_with_null_viewport"),
    ({"positions": "x"}, "positions", "not_a_list"),
    ({"positions": [{"node_key": "gn_a", "x": "1", "y": 2}]}, "positions[0].x", "not_a_number"),
    ({"positions": [{"x": 1, "y": 2}]}, "positions[0].node_key", "required"),
    ({"viewport": {"x": 0, "y": 0, "zoom": 0}}, "viewport.zoom", "not_positive"),
    ([], "body", "not_an_object"),
])
def test_layout_with_an_invalid_body_is_refused(client, flow, body, field, reason):
    response = client.put(layout_path(flow), json=body)

    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "invalid_request"
    assert {"field": field, "reason": reason} in error["params"]["errors"]


def test_layout_is_refused_without_credentials_or_write_permission(api_client, flow, outsider):
    body = {"viewport": {"x": 0, "y": 0, "zoom": 1}}

    assert api_client().put(layout_path(flow), json=body).status_code == 401
    assert api_client(outsider).put(layout_path(flow), json=body).status_code == 403


def test_layout_on_a_missing_flow_is_not_found(client, flow):
    response = client.put(f"/api/v1/flows/{flow['group_id']}x/canvas/layout", json={"viewport": {"x": 0, "y": 0, "zoom": 1}})

    assert response.status_code == 404


@pytest.mark.parametrize("change, code", [
    (lambda flow, user: groups.set_archive(flow["group_id"], True, user["user_id"]), "flow_archived"),
    (lambda flow, user: process.dispose_group(flow["group_id"], "other", "Dropped"), "flow_disposed"),
])
def test_layout_on_an_archived_or_disposed_flow_is_refused(client, flow, admin_user, change, code):
    keys = flow_graph.linear(flow, admin_user, 1)["keys"]
    change(flow, admin_user)

    response = client.put(layout_path(flow), json={"positions": [{"node_key": keys["a"], "x": 1, "y": 1}]})

    assert response.status_code == 409
    assert response.json()["error"]["code"] == code
