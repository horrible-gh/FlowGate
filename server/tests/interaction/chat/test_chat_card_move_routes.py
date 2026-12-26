"""POST /api/v2/chat/flows/{flow_id}/nodes/move and the tool ``move_flow_cards``: a chat puts cards into a subflow and
takes them out. How the arrows are led is tested with the Canvas's own move (``test_subflow_move_routes``)."""
import pytest

from flowgate.account.settings.repository import user_card_layout
from flowgate.flow.graph.model import card_tidy
from flowgate.flow.graph.store import definition_store, layout_memory, layout_store
from flowgate.interaction.chat.control import move_tools
from testkit.seed import flow_graph
from testkit.seed import flow_graph_release as states


@pytest.fixture
def move(worker_client, flow_id):
    def go(status, cards, subflow, **more):
        response = worker_client.post(f"/api/v2/chat/flows/{flow_id}/nodes/move",
                                      json={"cards": cards, "subflow": subflow, **more})
        assert response.status_code == status, response.text
        return response.json() if status == 200 else response.json()["error"]

    return go


def test_a_card_goes_in_and_comes_out_again(move, flow, admin_user):
    keys = flow_graph.drawn(flow, admin_user, ["r s x b"])

    put = move(200, [keys["x"]], keys["s"])

    assert (put["subflow"], put["moved"]) == (keys["s"], [keys["x"]])
    assert flow_graph.chart(flow, keys) == ({"r>s", "s>b"}, {"start>x", "x>end"})

    taken = move(200, [keys["x"]], None, draft_version=put["draft_version"])

    assert taken["subflow"] is None and taken["draft_version"] == put["draft_version"] + 1
    assert flow_graph.chart(flow, keys)[1] == {"start>end"} and any(
        "x" in arrow.split(">") for arrow in flow_graph.chart(flow, keys)[0])


def put_at(flow_id, keys, user, **grid):
    """Cards stored at ``alias=(column, line)``."""
    for alias, (column, line) in grid.items():
        layout_store.save_position(flow_id, keys[alias], 260.0 * column, 160.0 * line, user["user_id"])


def grid(flow_id, keys, *aliases):
    """``{alias: (columns, lines)}`` from the first of ``aliases``."""
    at = layout_store.positions(flow_id)
    x, y = at[keys[aliases[0]]]
    return {alias: ((at[keys[alias]][0] - x) / 260, (at[keys[alias]][1] - y) / 160) for alias in aliases}


@pytest.fixture
def three_lines(flow, flow_id, admin_user):
    """Three lines on the main canvas and, on the free line under them, the subflow card made for them."""
    keys = flow_graph.drawn(flow, admin_user, ["r n s", "n a", "n b c", "n d e"])
    put_at(flow_id, keys, admin_user, r=(0, 0), n=(1, 0), a=(2, 0), b=(2, 1), c=(3, 1), d=(2, 2), e=(3, 2), s=(2, 3),
           start=(0, 2), end=(1, 2))
    return keys


def test_both_canvases_are_tidied_after_a_move(move, three_lines, flow_id):
    keys = three_lines

    answer = move(200, [keys[k] for k in "abcde"], keys["s"])

    assert grid(flow_id, keys, "r", "n", "s") == {"r": (0, 0), "n": (1, 0), "s": (2, 0)}
    inside = grid(flow_id, keys, "start", *"abcde", "end")
    assert {alias: column for alias, (column, _line) in inside.items()} == {
        "start": 0, "a": 1, "b": 1, "d": 1, "c": 2, "e": 2, "end": 3}
    assert inside["b"][1] == inside["c"][1] == inside["end"][1] == 0
    assert inside["d"][1] == inside["e"][1] and sorted(inside[k][1] for k in "abd") == [0, 1, 2]
    assert set(answer["layout"]["tidied"]) == {keys["s"], keys["end"]}
    at = layout_store.positions(flow_id)
    assert {p["node_key"]: (p["x"], p["y"]) for p in answer["positions"]} == {keys[k]: at[keys[k]] for k in "abcde"}


def test_a_line_moved_inside_does_not_wrap_on_a_narrow_canvas(move, flow, flow_id, admin_user):
    keys = flow_graph.drawn(flow, admin_user, ["r s", "r x y"])
    user_card_layout.upsert(admin_user["user_id"], "auto")
    layout_memory.save_width(admin_user["user_id"], 500)

    move(200, [keys["x"], keys["y"]], keys["s"])

    assert grid(flow_id, keys, "start", "x", "y", "end") == {
        "start": (0, 0), "x": (1, 0), "y": (2, 0), "end": (3, 0)}


@pytest.fixture
def put_back(worker_client, flow_id, ask_undo):
    """``put_back(undo_id)`` after the user asked for it; ``layout``: what the chat sends instead, with nobody asking."""
    def go(undo_id="last", layout=None):
        return worker_client.post(f"/api/v2/chat/flows/{flow_id}/cards", json={
            "cards": [], "layout": ask_undo(undo_id) if layout is None else layout})

    return go


@pytest.mark.parametrize("named", ["by its stored id", "last"])
def test_the_tidy_of_a_move_is_put_back_on_both_canvases(move, put_back, three_lines, flow_id, named):
    keys = three_lines
    before = layout_store.positions(flow_id)
    answer = move(200, [keys[k] for k in "abcde"], keys["s"])
    assert answer["layout"]["undo_id"] == "last"
    assert {keys[k] for k in "abcde"} <= set(answer["names"])
    assert answer["names"][keys["end"]] == f"the end card of {answer['names'][keys['s']]}"

    response = put_back("last" if named == "last" else layout_memory.last_undo_id(flow_id))

    assert response.status_code == 201, response.text
    assert set(response.json()["layout"]["restored"]) <= set(response.json()["names"])
    after = layout_store.positions(flow_id)
    assert {k: after[keys[k]] for k in ("r", "n", "s", "start", "end")} == {
        k: before[keys[k]] for k in ("r", "n", "s", "start", "end")}


def test_the_last_tidy_is_put_back_once(move, put_back, three_lines):
    keys = three_lines
    none_yet = put_back("last")
    move(200, [keys[k] for k in "abcde"], keys["s"])

    assert put_back("last").status_code == 201
    again = put_back("last")

    assert (none_yet.status_code, none_yet.json()["error"]["code"]) == (404, "layout_undo_unknown")
    assert (again.status_code, again.json()["error"]["code"]) == (409, "layout_undo_used")
    for refused in (none_yet, again):          # what the chat is told to say, with no id and no code to repeat
        error = refused.json()["error"]
        assert "in plain words only" in error["params"]["next"] and "undo_id" not in error["params"]
        assert "no card moved" in error["params"]["next"] and "went back" not in error["params"]["next"]
        assert error["code"] not in error["message"] + error["params"]["next"]
    assert "Do not say that the cards stand" in again.json()["error"]["params"]["next"]


def test_the_context_tells_whether_there_is_a_tidy_to_put_back(worker_client, move, put_back, three_lines, flow_id):
    keys = three_lines

    def context() -> dict:
        response = worker_client.get(f"/api/v2/ai/flows/{flow_id}/context")
        assert response.status_code == 200, response.text
        return response.json()

    untouched = context()
    assert untouched["flow"]["layout"]["last_tidy"] == "none"
    # a stored place does not tell who put the card there
    assert {card["position"]["source"] for card in untouched["cards"]} <= {"saved", "auto"}

    move(200, [keys[k] for k in "abcde"], keys["s"])
    assert context()["flow"]["layout"]["last_tidy"] == "can_be_put_back"

    assert put_back("last").status_code == 201
    assert context()["flow"]["layout"]["last_tidy"] == "already_put_back"


def test_a_tidy_is_put_back_only_with_words_the_user_sent_after_it(move, put_back, say_later, three_lines, flow_id):
    keys = three_lines
    before = layout_store.positions(flow_id)
    move(200, [keys[k] for k in "abcde"], keys["s"])
    tidied = layout_store.positions(flow_id)
    say_later("I put the cards back.", speaker="ai")

    # not sent, blank, said before the tidy, said by nobody, written by the AI only
    for words in ({}, {"user_words": " "}, {"user_words": "look at the repository"}, {"user_words": "undo the tidy"},
                  {"user_words": "put the cards back"}):
        response = put_back(layout={"undo_id": "last", **words})
        error = response.json()["error"]
        assert (response.status_code, error["code"]) == (422, "layout_undo_not_asked"), words
        assert "layout.user_words" in error["params"]["next"] and "undo_id" not in error["params"]
    assert layout_store.positions(flow_id) == tidied

    say_later("Please look at the repository.")
    asked = put_back(layout={"undo_id": "last", "user_words": "look at  the repository"})

    assert asked.status_code == 201, asked.text
    assert layout_store.positions(flow_id)[keys["s"]] == before[keys["s"]] != tidied[keys["s"]]


def test_the_place_a_card_left_is_closed_in_the_direction_of_the_flow(move, flow, flow_id, admin_user):
    keys = flow_graph.drawn(flow, admin_user, ["r x s a b c"])
    at = {alias: (0, line) for line, alias in enumerate(("r", "x", "s", "a", "b", "c"))}
    put_at(flow_id, keys, admin_user, **at)

    move(200, [keys["x"]], keys["s"])

    assert grid(flow_id, keys, "r", "s", "a", "b", "c") == {
        "r": (0, 0), "s": (0, 1), "a": (0, 2), "b": (0, 3), "c": (0, 4)}


def test_a_conversation_no_canvas_draws_stands_under_no_card(client, move, flow, flow_id, admin_user):
    keys = flow_graph.drawn(flow, admin_user, ["r s b"], ["start x y end"])
    for alias, y in {"r": 0.0, "s": 220.0, "b": 440.0}.items():
        layout_store.save_position(flow_id, keys[alias], 0.0, y, admin_user["user_id"])

    move(200, [keys["x"]], None)

    nodes = client.get(f"/api/v1/flows/{flow_id}/canvas", params={"view": "draft"}).json()["nodes"]
    at = {n["node_key"]: (n["position"]["x"], n["position"]["y"]) for n in nodes}
    talks = [n["node_key"] for n in nodes if n["doc_type"] == "CH"]
    assert talks and not set(talks) & set(layout_store.positions(flow_id))
    assert not card_tidy.overlapping(at)


def test_a_tidy_canvas_keeps_its_places(move, flow, flow_id, admin_user):
    keys = flow_graph.drawn(flow, admin_user, ["r s a", "x"], ["start y end"])
    put_at(flow_id, keys, admin_user, r=(0, 0), s=(1, 0), a=(2, 0), x=(1, 3), start=(0, 0), y=(1, 0), end=(2, 0))
    before = layout_store.positions(flow_id)

    answer = move(200, [keys["x"]], keys["s"])

    after = layout_store.positions(flow_id)
    assert answer["layout"] == {"tidied": [], "undo_id": None}
    assert {alias: after[key] for alias, key in keys.items() if alias != "x"} == {
        alias: before[key] for alias, key in keys.items() if alias != "x"}


def test_what_may_not_move_is_refused_and_nothing_changes(move, flow, flow_id, admin_user):
    keys = flow_graph.drawn(flow, admin_user, ["r s x s2"])
    stored = definition_store.draft(flow_id)

    assert move(422, [keys["s2"]], keys["s"])["code"] == "subflow_nested"
    assert move(422, [keys["r"]], keys["s"])["code"] == "subflow_card_fixed"
    assert move(404, ["gn_none"], keys["s"])["code"] == "node_not_found"
    assert move(404, [keys["x"]], keys["x"])["code"] == "subflow_not_found"
    assert move(409, [keys["x"]], keys["s"], draft_version=stored["draft_version"] + 5)["code"]
    assert move(422, [], keys["s"])["code"] == "invalid_request"
    assert definition_store.draft(flow_id) == stored


def test_a_card_that_started_stays_where_it_is(move, flow, admin_user):
    keys = flow_graph.drawn(flow, admin_user, ["r s x b"])
    flow_graph.confirm_stored(flow, admin_user)
    states.ran(flow_graph.start(flow, admin_user)["run_id"], [keys["r"], keys["x"]])

    error = move(409, [keys["x"]], keys["s"])

    assert (error["code"], error["params"]["reason"]) == ("subflow_card_started", "card_started")


def test_the_tool_moves_as_the_route_does(edit_run, flow, admin_user):
    keys = flow_graph.drawn(flow, admin_user, ["r s x b"])

    status, answer = move_tools.call(edit_run.record, {"cards": [keys["x"]], "subflow": keys["s"]})

    assert (status, answer.get("moved")) == (200, [keys["x"]]), answer


def test_a_reading_mode_chat_and_no_token_move_nothing(api_client, anonymous_client, read_run, flow, flow_id, admin_user):
    keys = flow_graph.drawn(flow, admin_user, ["r s x b"])
    body = {"cards": [keys["x"]], "subflow": keys["s"]}
    reader_client = api_client(token=read_run.token)

    reader = reader_client.post(f"/api/v2/chat/flows/{flow_id}/nodes/move", json=body)
    nobody = anonymous_client.post(f"/api/v2/chat/flows/{flow_id}/nodes/move", json=body)

    assert (reader.status_code, reader.json()["error"]["code"]) == (403, "chat_edit_mode_required")
    assert nobody.status_code == 401
    assert flow_graph.chart(flow, keys) == ({"r>s", "s>x", "x>b"}, {"start>end"})
