"""POST /api/v2/chat/flows/{flow_id}/cards with a subflow: a subflow card on the main canvas, and cards inside one."""
import pytest

from flowgate.flow.graph.store import definition_store, layout_store
from testkit.seed import flow_graph
from testkit.seed import flow_graph_release as states

LAYOUT = {"direction": "horizontal"}


@pytest.fixture
def place(worker_client, flow_id):
    """``place(status, **body)`` -> the chat's placement answer, or its error."""
    def go(status=201, **body):
        response = worker_client.post(f"/api/v2/chat/flows/{flow_id}/cards", json={"layout": LAYOUT, **body})
        assert response.status_code == status, response.text
        return response.json() if status == 201 else response.json()["error"]

    return go


def named(keys, answer, *names):
    """``keys`` with the placed cards under ``names``."""
    return {**keys, **dict(zip(names, (card["node_key"] for card in answer["cards"])))}


def places(client, flow_id, subflow_key):
    """``{node_key: (x, y)}`` of both canvases as a person sees them."""
    out = {}
    for params in ({}, {"subflow": subflow_key}):
        response = client.get(f"/api/v1/flows/{flow_id}/canvas", params={"view": "draft", **params})
        assert response.status_code == 200, response.text
        out |= {n["node_key"]: (n["position"]["x"], n["position"]["y"]) for n in response.json()["nodes"]}
    return out


def test_a_subflow_goes_on_the_main_canvas_and_a_line_inside_it(place, flow, root_doc):
    made = place(cards=[{"label": "Before"}, {"kind": "subflow", "label": "Login"}])
    card = made["cards"][1]
    keys = {"r": made["root"]["node_key"], "g": made["gate"]["node_key"], "a": made["cards"][0]["node_key"],
            "s": card["node_key"], "start": card["start_node_key"], "end": card["end_node_key"]}

    assert (card["label"], card["node_type"], card["doc_type"]) == ("Login", "subflow", None)
    assert flow_graph.chart(flow, keys) == ({"r>a", "a>s", "s>g"}, {"start>end"})

    inside = place(subflow=keys["s"], cards=[{"label": "One"}, {"label": "Two", "doc_type": "N"}])

    assert (inside["subflow"], inside["after"], inside["gate"], inside["root"]) == (keys["s"], keys["start"], None, None)
    assert all(card["roles"] and card["instruction"]["doc_id"] for card in inside["cards"])
    assert flow_graph.chart(flow, named(keys, inside, "one", "two")) == (
        {"r>a", "a>s", "s>g"}, {"start>one", "one>two", "two>end"})


def test_the_default_name_follows_the_language_and_no_role_is_taken(place, flow, admin_user):
    keys = flow_graph.drawn(flow, admin_user, ["r s b"])

    answer = place(cards=[{"kind": "subflow"}], after=keys["b"], gate=False)

    assert answer["cards"][0]["label"] in ("서브플로우", "Subflow", "サブフロー") and answer["defaults_used"] == []
    assert flow_graph.chart(flow, named(keys, answer, "n"))[0] == {"r>s", "s>b", "b>n"}


def test_several_lines_run_to_the_end_card_without_a_join(place, flow, admin_user):
    keys = flow_graph.drawn(flow, admin_user, ["r s b"])

    answer = place(subflow=keys["s"], cards=[{"label": "A"}, {"label": "B"}], links=[
        {"source": "$after", "target": "card:0"}, {"source": "$after", "target": "card:1"},
        {"source": "card:0", "target": "$end"}, {"source": "card:1", "target": "$end"}])

    assert flow_graph.chart(flow, named(keys, answer, "x", "y")) == (
        {"r>s", "s>b"}, {"start>x", "start>y", "x>end", "y>end"})


@pytest.mark.parametrize("inside, after, expected", [
    (["start a end"], None, {"start>a", "a>n", "n>end"}),
    (["start a end"], "start", {"start>a", "a>end", "start>n", "n>end"}),
    (["start a g end"], None, {"start>a", "a>n", "n>g", "g>end"}),
    (["start a g c end"], None, {"start>a", "a>g", "g>c", "c>n", "n>end"}),
    (["start a g c g2 end"], None, {"start>a", "a>g", "g>c", "c>n", "n>g2", "g2>end"}),
    (["start a end", "y"], "y", {"start>a", "a>end", "y>n", "n>end"}),
], ids=["behind the last card", "a line of its own", "before a confirm card", "past a confirm card in the middle",
        "before the last of two confirm cards", "behind a loose card"])
def test_where_a_card_goes_inside(place, flow, admin_user, inside, after, expected):
    keys = flow_graph.drawn(flow, admin_user, ["r s b"], inside)

    answer = place(subflow=keys["s"], cards=[{"label": "New"}], **({"after": keys[after]} if after else {}))

    assert flow_graph.chart(flow, named(keys, answer, "n")) == ({"r>s", "s>b"}, expected)


def test_two_lines_inside_ask_for_the_card_before(place, flow, admin_user):
    keys = flow_graph.drawn(flow, admin_user, ["r s b"], ["start a end", "start c end"])

    error = place(409, subflow=keys["s"], cards=[{"label": "New"}])

    assert error["code"] == "chat_cards_anchor_ambiguous"
    assert set(error["params"]["candidates"]) == {keys["a"], keys["c"]}


def test_no_card_that_is_there_gets_another_place(client, place, flow, flow_id, admin_user):
    keys = flow_graph.drawn(flow, admin_user, ["r s b"], ["start a c end"])
    layout_store.save_position(flow_id, keys["c"], 900.0, 777.0, admin_user["user_id"])
    before = places(client, flow_id, keys["s"])

    answer = place(subflow=keys["s"], cards=[{"label": "New"}])

    after = places(client, flow_id, keys["s"])
    new = answer["cards"][0]["node_key"]
    assert {key: at for key, at in after.items() if key != new} == before
    assert set(answer["layout"]["positions"]) == {new} and answer["layout"]["tidied"] == []


def test_what_no_canvas_takes_is_refused_and_nothing_is_saved(place, flow, flow_id, admin_user):
    keys = flow_graph.drawn(flow, admin_user, ["r s b"], ["start a end"])
    stored = definition_store.draft(flow_id)
    s, new = keys["s"], [{"label": "New"}]

    def reason(**body):
        error = place(422, **body)
        return error["code"], [(e["field"], e["reason"]) for e in error["params"].get("errors", [])]

    assert reason(subflow=s, cards=[{"kind": "subflow"}]) == ("subflow_nested", [])
    crossing = [{"subflow": s, "cards": new, "after": keys["b"]}, {"cards": new, "after": keys["a"]},
                {"subflow": s, "cards": new, "links": [{"source": keys["b"], "target": "card:0"}]}]
    assert {reason(**body)[0] for body in crossing} == {"subflow_link_crosses"}
    assert reason(subflow=s, cards=new, gate=True)[1] == [("gate", "not_applicable_inside_subflow")]
    assert reason(subflow=s, cards=new, layout={"tidy": True})[1] == [("layout.tidy", "not_applicable_inside_subflow")]
    assert reason(subflow=s, cards=new, after=keys["end"])[1] == [("after", "end_card_has_no_next_card")]
    assert reason(cards=[{"kind": "subflow", "doc_type": "T"}])[1] == [
        ("cards[0].doc_type", "not_applicable_to_subflow_card")]
    assert reason(cards=[{"kind": "gate"}])[1] == [("cards[0].kind", "not_one_of:join,subflow")]
    assert place(404, subflow=keys["b"], cards=new)["code"] == "subflow_not_found"
    assert definition_store.draft(flow_id) == stored


def test_a_subflow_whose_next_card_started_takes_no_card(place, flow, admin_user):
    keys = flow_graph.drawn(flow, admin_user, ["r s b"], ["start a end"])
    flow_graph.confirm_stored(flow, admin_user)
    run_id = flow_graph.start(flow, admin_user)["run_id"]
    states.ran(run_id, [keys["r"], keys["b"]])

    error = place(409, subflow=keys["s"], cards=[{"label": "New"}])

    assert (error["code"], error["params"]["reason"], error["params"]["node_keys"]) == (
        "subflow_card_started", "next_card_started", [keys["b"]])


def test_a_reading_mode_chat_places_nothing_inside(api_client, read_run, flow, flow_id, admin_user):
    keys = flow_graph.drawn(flow, admin_user, ["r s b"])

    response = api_client(token=read_run.token).post(f"/api/v2/chat/flows/{flow_id}/cards", json={
        "subflow": keys["s"], "cards": [{"label": "New"}]})

    assert (response.status_code, response.json()["error"]["code"]) == (403, "chat_edit_mode_required")
    assert flow_graph.chart(flow, keys)[1] == {"start>end"}
