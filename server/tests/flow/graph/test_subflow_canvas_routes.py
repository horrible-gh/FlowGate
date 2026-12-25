"""Reading and arranging a Flow with subflow cards: ``GET /flows/{flow_id}/canvas`` (the main canvas, or the inside
with ``subflow``) and ``PUT /flows/{flow_id}/canvas/layout`` for one canvas."""
import pytest

from flowgate.flow.graph.store import layout_store
from testkit.seed import flow_graph
from testkit.seed import flow_graph_release as states

INNER = ("start", "x", "y", "end")


def canvas_path(flow):
    return f"/api/v1/flows/{flow['group_id']}/canvas"


def read(client, flow, **params):
    response = client.get(canvas_path(flow), params=params)
    assert response.status_code == 200, response.json()
    return response.json()


def by_key(body):
    return {node["node_key"]: node for node in body["nodes"]}


def place(client, flow, **body):
    return client.put(f"{canvas_path(flow)}/layout", json=body)


@pytest.fixture
def keys(flow, admin_user):
    """``r -> s -> b`` with ``start -> x -> end`` and a loose ``y`` inside ``s``."""
    return flow_graph.with_subflow(flow, admin_user, loose=("y",))


@pytest.mark.parametrize("confirmed", [False, True], ids=["draft", "revision"])
def test_the_main_canvas_shows_a_subflow_as_one_card(client, flow, admin_user, keys, confirmed):
    if confirmed:
        flow_graph.confirm_stored(flow, admin_user)

    body = read(client, flow)

    shown, inner = by_key(body), {keys[name] for name in INNER}
    assert {keys["r"], keys["s"], keys["b"]} <= set(shown) and not inner & set(shown)
    assert not inner & {end for edge in body["edges"] for end in (edge["source"], edge["target"])}
    card = shown[keys["s"]]
    assert (card["kind"], card["cards"], card["done"], card["state"]) == ("subflow", 1, 0, "waiting")
    assert all("cards" not in node for key, node in shown.items() if key != keys["s"])
    assert "subflow" not in body
    assert [(line["line_no"], line["head_node_key"]) for line in body["lines"]["lines"]] == [(1, keys["r"])]


def test_the_inside_shows_only_its_own_cards(client, flow, keys):
    body = read(client, flow, subflow=keys["s"])

    shown = by_key(body)
    assert set(shown) == {keys[name] for name in INNER}
    assert {(e["source"], e["target"]) for e in body["edges"]} == {
        (keys["start"], keys["x"]), (keys["x"], keys["end"])}
    assert [shown[keys[name]]["kind"] for name in ("start", "end")] == ["subflow_start", "subflow_end"]
    block = body["subflow"]
    assert (block["node_key"], block["start_node_key"], block["end_node_key"]) == (
        keys["s"], keys["start"], keys["end"])
    assert (block["cards"], block["done"], block["state"]) == (1, 0, "waiting") and block["card_ref"]


@pytest.mark.parametrize("status, state", [("open", "running"), ("review", "running"), ("rejected", "intervention"),
                                           ("done", "waiting")])
def test_a_card_nothing_leads_to_tells_the_state_of_the_subflow(client, flow, admin_user, keys, status, state):
    flow_graph.confirm_stored(flow, admin_user)
    run = flow_graph.start(flow, admin_user)
    states.ran(run["run_id"], [])
    states.left_over(run["run_id"], keys["y"], status)

    card = by_key(read(client, flow))[keys["s"]]

    assert (card["cards"], card["done"], card["state"]) == (1, 0, state)


@pytest.mark.parametrize("name", ["b", "x", "nowhere"])
def test_the_inside_of_no_subflow_is_not_found(client, flow, keys, name):
    response = client.get(canvas_path(flow), params={"subflow": keys.get(name, "gn_nowhere")})

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "subflow_not_found"


def test_the_start_and_end_card_show_the_title_of_the_subflow_and_take_none(client, flow, keys):
    title = f"/api/v1/flows/{flow['group_id']}/graph/nodes/{{}}/title"

    renamed = client.put(title.format(keys["s"]), json={"title": "Checkout"})
    refused = client.put(title.format(keys["start"]), json={"title": "Other"})

    assert renamed.status_code == 200, renamed.json()
    assert refused.status_code == 422 and refused.json()["error"]["code"] == "node_title_not_supported"
    body = read(client, flow, subflow=keys["s"])
    shown = by_key(body)
    assert body["subflow"]["title"] == "Checkout"
    assert shown[keys["start"]]["title"] == shown[keys["end"]]["title"] == "Checkout"
    assert shown[keys["x"]]["title"] == "Card x"


def test_the_start_and_end_card_take_no_card_number(client, flow, keys):
    inner = by_key(read(client, flow, subflow=keys["s"]))
    main = by_key(read(client, flow))

    assert inner[keys["start"]]["card_ref"] is None and inner[keys["end"]]["card_ref"] is None
    numbers = sorted(node["card_ref"]["card_no"] for node in (*inner.values(), *main.values()) if node["card_ref"])
    assert numbers == [1, 2, 3, 4, 5]


def test_positions_of_one_canvas_leave_the_other_alone(client, flow, keys):
    inside = place(client, flow, canvas=keys["s"], positions=[
        {"node_key": keys["x"], "x": 40, "y": 50}, {"node_key": keys["b"], "x": 1, "y": 1}])
    main = place(client, flow, canvas="main", positions=[
        {"node_key": keys["b"], "x": 700, "y": 80}, {"node_key": keys["x"], "x": 2, "y": 2}])

    assert inside.status_code == main.status_code == 200, (inside.json(), main.json())
    assert inside.json()["ignored"] == [{"node_key": keys["b"], "reason": "other_canvas"}]
    assert main.json()["ignored"] == [{"node_key": keys["x"], "reason": "other_canvas"}]
    assert by_key(read(client, flow, subflow=keys["s"]))[keys["x"]]["position"] == {"x": 40, "y": 50, "source": "saved"}
    assert by_key(read(client, flow))[keys["b"]]["position"] == {"x": 700, "y": 80, "source": "saved"}


def inside_places(client, flow, keys, *names):
    shown = by_key(read(client, flow, subflow=keys["s"]))
    return {name: (shown[keys[name]]["position"]["x"], shown[keys[name]]["position"]["y"]) for name in names}


def test_a_card_or_an_arrow_added_inside_leaves_the_start_and_end_card_where_they_were(client, flow, keys):
    before = inside_places(client, flow, keys, "start", "x", "y", "end")
    draft_path = f"/api/v1/flows/{flow['group_id']}/graph/draft"
    body = flow_graph.canvas_request(flow, keys["s"])
    body["nodes"].append({"client_key": "tmp_z", "node_type": "custom", "label": "Card z"})
    body["edges"].append({"client_key": "tmp_xz", "source": keys["x"], "target": "tmp_z"})
    body["edges"].append({"client_key": "tmp_zend", "source": "tmp_z", "target": keys["end"]})

    added = client.put(draft_path, json=body)

    assert added.status_code == 200, added.json()
    assert inside_places(client, flow, keys, "start", "x", "y", "end") == before
    body = flow_graph.canvas_request(flow, keys["s"])
    body["edges"].append({"client_key": "tmp_y", "source": keys["start"], "target": keys["y"]})
    joined = client.put(draft_path, json=body)
    assert joined.status_code == 200, joined.json()
    assert inside_places(client, flow, keys, "start", "x", "y", "end") == before


def test_a_card_removed_from_the_inside_keeps_no_place(client, flow, keys):
    body = flow_graph.canvas_request(flow, keys["s"])
    body["nodes"] = [node for node in body["nodes"] if node["node_key"] != keys["y"]]

    saved = client.put(f"/api/v1/flows/{flow['group_id']}/graph/draft", json=body)

    assert saved.status_code == 200, saved.json()
    places = layout_store.positions(flow["group_id"])
    assert keys["y"] not in places and {keys["start"], keys["end"]} <= set(places)


def test_a_draft_save_of_one_canvas_keeps_the_positions_of_the_other(client, flow, keys):
    place(client, flow, positions=[{"node_key": keys["x"], "x": 40, "y": 50}, {"node_key": keys["b"], "x": 9, "y": 8}])

    for canvas in ("main", keys["s"]):
        saved = client.put(f"/api/v1/flows/{flow['group_id']}/graph/draft",
                           json=flow_graph.canvas_request(flow, canvas))
        assert saved.status_code == 200, saved.json()

    assert by_key(read(client, flow, subflow=keys["s"]))[keys["x"]]["position"]["x"] == 40
    assert by_key(read(client, flow))[keys["b"]]["position"]["x"] == 9


def test_each_canvas_remembers_its_own_viewport(client, flow, keys):
    main, inside = {"x": 1.0, "y": 2.0, "zoom": 1.5}, {"x": 30.0, "y": 40.0, "zoom": 0.5}

    assert place(client, flow, viewport=main).status_code == 200
    assert place(client, flow, canvas=keys["s"], viewport={"x": 3, "y": 4, "zoom": 1}).status_code == 200
    assert place(client, flow, canvas=keys["s"], viewport=inside).status_code == 200

    assert read(client, flow)["viewport"] == main
    assert read(client, flow, subflow=keys["s"])["viewport"] == inside


def test_a_layout_save_for_no_subflow_is_not_found(client, flow, keys):
    response = place(client, flow, canvas=keys["b"], viewport={"x": 0, "y": 0, "zoom": 1})

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "subflow_not_found"


def test_the_canvas_of_a_flow_without_a_subflow_gets_no_new_field(client, flow, admin_user):
    flow_graph.linear(flow, admin_user, 2)

    body = read(client, flow)

    assert "subflow" not in body
    assert not any({"cards", "done", "subflow_key"} & set(node) for node in body["nodes"])
