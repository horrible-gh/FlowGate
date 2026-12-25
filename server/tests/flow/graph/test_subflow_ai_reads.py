"""The AI reads of a Flow with a subflow card: ``GET /api/v2/ai/flows/{flow_id}/canvas`` and ``.../context`` answer the
main canvas, or with ``subflow`` its inside; one card is read wherever it is."""
import pytest

from testkit import seed
from testkit.fakes.command_queue import command_controller  # noqa: F401 -- fixture of live_chat
from testkit.fakes.interaction_chat import live_chat  # noqa: F401 -- fixture
from testkit.seed import flow_graph
from testkit.seed import flow_graph_release as states

INNER = ("start", "x", "y", "end")


@pytest.fixture
def chat_flow(project, storage_root):
    return seed.flows.create_flow(project)


@pytest.fixture
def keys(chat_flow, admin_user):
    """``r -> s -> b`` confirmed, with ``start -> x -> end`` and a loose ``y`` inside ``s``."""
    keys = flow_graph.with_subflow(chat_flow, admin_user, loose=("y",))
    flow_graph.confirm_stored(chat_flow, admin_user)
    return keys


@pytest.fixture
def ask(api_client, live_chat, chat_flow, admin_user, keys):  # noqa: F811
    """``ask(path, **query)``: a read of a live read-only chat run of ``chat_flow``."""
    chat = seed.conversations.create_conversation(chat_flow, admin_user)
    reader = api_client(token=live_chat(chat_flow, chat, mode="read_only").token)
    return lambda path, **query: reader.get(f"/api/v2/ai/flows/{chat_flow['group_id']}/{path}", params=query)


@pytest.mark.parametrize("path, field", [("canvas", "nodes"), ("context", "cards")])
def test_a_chat_reads_the_main_canvas_or_the_inside(ask, keys, path, field):
    main, inside = ask(path), ask(path, subflow=keys["s"])

    assert (main.status_code, inside.status_code) == (200, 200), (main.json(), inside.json())
    shown = {card["node_key"]: card for card in main.json()[field]}
    inner = {keys[name] for name in INNER}
    assert keys["b"] in shown and not inner & set(shown)
    assert [shown[keys["s"]][name] for name in ("kind", "cards", "done", "state")] == ["subflow", 1, 0, "waiting"]
    assert {card["node_key"] for card in inside.json()[field]} == inner
    assert inside.json()["subflow"]["node_key"] == keys["s"] and "subflow" not in main.json()


def test_the_context_names_neighbours_on_the_same_canvas(ask, keys):
    main = {card["node_key"]: card for card in ask("context").json()["cards"]}
    inside = {card["node_key"]: card for card in ask("context", subflow=keys["s"]).json()["cards"]}

    assert (main[keys["s"]]["prev"], main[keys["s"]]["next"]) == ([keys["r"]], [keys["b"]])
    assert (inside[keys["x"]]["prev"], inside[keys["x"]]["next"]) == ([keys["start"]], [keys["end"]])


def test_the_context_offers_no_delete_of_the_start_and_end_of_a_subflow(ask, keys):
    cards = {card["node_key"]: card for query in ({}, {"subflow": keys["s"]})
             for card in ask("context", **query).json()["cards"]}

    assert all(cards[keys[name]]["delete_refusal"]["reasons"] == ["subflow_card"] for name in ("start", "end"))
    assert all(cards[keys[name]]["deletable"] is True for name in ("s", "x", "b"))


def test_a_card_inside_that_may_not_go_keeps_the_subflow(ask, chat_flow, admin_user, keys):
    run_id = flow_graph.start(chat_flow, admin_user)["run_id"]
    states.ran(run_id, [keys["r"]])
    write = states.set_status if flow_graph.node_row(run_id, keys["x"]) else states.left_over
    write(run_id, keys["x"], "done")

    on_canvas = next(card for card in ask("context").json()["cards"] if card["node_key"] == keys["s"])
    alone = ask(f"nodes/{keys['s']}").json()["card"]

    for card in (on_canvas, alone):
        assert card["deletable"] is False and card["delete_refusal"]["code"] == "chat_card_started"
        assert [inner["node_key"] for inner in card["delete_refusal"]["cards"]] == [keys["x"]]


def test_one_card_is_read_wherever_it_is(ask, keys):
    response = ask(f"nodes/{keys['x']}")

    assert response.status_code == 200, response.json()
    assert response.json()["card"]["prev"] == [keys["start"]] and response.json()["card"]["next"] == [keys["end"]]


@pytest.mark.parametrize("path", ["canvas", "context"])
def test_the_inside_of_no_subflow_is_not_found(ask, keys, path):
    response = ask(path, subflow=keys["b"])

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "subflow_not_found"


@pytest.mark.parametrize("path", ["runs/current", "nodes/any", "canvas"])
def test_a_subflow_is_asked_for_only_where_a_canvas_is_read(ask, path):
    response = ask(path, subflow="")

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_request"


def test_a_card_worker_cannot_read_the_inside_of_a_subflow(api_client, card_ai):
    response = api_client(token=card_ai["token"]).get(f"/api/v2/ai/flows/{card_ai['flow']['group_id']}/canvas",
                                                      params={"subflow": "gn_any"})

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "flow_access_denied"
