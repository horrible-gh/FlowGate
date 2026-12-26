"""Where the cards are drawn after a chat places cards inside a subflow or keeps the places as they are."""
import pytest

from flowgate.flow.graph.store import definition_store, layout_memory, layout_store
from flowgate.workspace.conversation.repository import conversation_turns
from testkit.seed import flow_graph
from testkit.fakes.chat_subflow_place import LAYOUT, AS_ASKED, named, places, in_a_row, placed_keys
from testkit.fakes.chat_subflow_place import place, put  # noqa: F401 -- fixtures


def test_the_end_card_stays_behind_the_cards_placed_inside(client, place, flow, flow_id, admin_user):
    keys = flow_graph.drawn(flow, admin_user, ["r s b"])
    main = {key: places(client, flow_id, keys["s"])[keys[key]] for key in ("r", "s", "b")}

    first = place(subflow=keys["s"], cards=[{"label": "One"}, {"label": "Two"}])
    keys = named(keys, first, "one", "two")

    assert in_a_row(places(client, flow_id, keys["s"]), *(keys[k] for k in ("start", "one", "two", "end")))
    assert first["layout"]["tidied"] == [keys["end"]]

    keys = named(keys, place(subflow=keys["s"], cards=[{"label": "Three"}]), "three")

    after = places(client, flow_id, keys["s"])
    assert in_a_row(after, *(keys[k] for k in ("start", "one", "two", "three", "end")))
    assert {key: after[keys[key]] for key in main} == main


def test_a_line_placed_downwards_ends_in_the_end_card(client, place, flow, flow_id, admin_user):
    keys = flow_graph.drawn(flow, admin_user, ["r s b"])

    answer = place(subflow=keys["s"], cards=[{"label": f"Card {i}"} for i in range(3)], layout={"direction": "vertical"})

    at = places(client, flow_id, keys["s"])
    line = [keys["start"], *placed_keys(answer), keys["end"]]
    x, y = at[line[0]]
    assert [at[key] for key in line] == [(x, y + 160 * i) for i in range(len(line))]


def test_a_line_inside_does_not_wrap_on_a_narrow_canvas(client, worker_client, place, flow, flow_id, admin_user):
    keys = flow_graph.drawn(flow, admin_user, ["r s b"], ["start a c end"])
    layout_memory.save_width(admin_user["user_id"], 700)

    answer = place(subflow=keys["s"], cards=[{"label": "New"}], layout={"preference": "auto"})

    keys = named(keys, answer, "n")
    assert in_a_row(places(client, flow_id, keys["s"]), *(keys[k] for k in ("start", "a", "c", "n", "end")))
    assert answer["layout"]["wrap"] is None

    def upcoming(**params):
        return worker_client.get(f"/api/v2/ai/flows/{flow_id}/context", params=params).json()["flow"]["layout"]["next"]

    assert upcoming(subflow=keys["s"])["wrap"] is None
    assert upcoming()["wrap"] == "rieul"


def test_untidy_cards_inside_are_tidied_and_put_back(client, place, ask_undo, flow, flow_id, admin_user):
    keys = flow_graph.drawn(flow, admin_user, ["r s b"], ["start a c end"])
    layout_store.save_position(flow_id, keys["c"], 900.0, 777.0, admin_user["user_id"])
    before = places(client, flow_id, keys["s"])

    answer = place(subflow=keys["s"], cards=[{"label": "New"}])

    keys = named(keys, answer, "n")
    after = places(client, flow_id, keys["s"])
    assert in_a_row(after, *(keys[k] for k in ("start", "a", "c", "n", "end")))
    assert keys["c"] in answer["layout"]["tidied"] and keys["n"] not in answer["layout"]["tidied"]
    assert answer["layout"]["positions"] == {keys["n"]: dict(zip("xy", after[keys["n"]]))}

    place(cards=[], layout=ask_undo(answer["layout"]["undo_id"]))

    back = places(client, flow_id, keys["s"])
    assert {key: at for key, at in back.items() if key != keys["n"]} == before


@pytest.mark.parametrize("new, layout", [
    ({"label": "New"}, AS_ASKED),
    ({"label": "New", "x": 40, "y": 900}, LAYOUT),
], ids=["a tidy is refused by the request", "the request says where the card goes"])
def test_the_cards_inside_stay_when_the_request_decides_the_places(client, place, flow, flow_id, admin_user, new, layout):
    keys = flow_graph.drawn(flow, admin_user, ["r s b"], ["start a c end"])
    layout_store.save_position(flow_id, keys["c"], 900.0, 777.0, admin_user["user_id"])
    before = places(client, flow_id, keys["s"])

    answer = place(subflow=keys["s"], cards=[new], layout=layout)

    after = places(client, flow_id, keys["s"])
    placed = answer["cards"][0]["node_key"]
    assert {key: at for key, at in after.items() if key != placed} == before
    assert answer["layout"]["tidied"] == [] and answer["layout"]["undo_id"] is None
    assert "x" not in new or after[placed] == (new["x"], new["y"])


def test_a_tidy_is_turned_off_only_with_the_words_of_the_user(place, flow, flow_id, admin_user, worktree_chat):
    flow_graph.drawn(flow, admin_user, ["r s b"])
    conversation_turns.insert_migrated_turn(
        doc_id=worktree_chat["doc_id"], seq=2, speaker="ai", participant_key="provider:p", display_name="AI", locale=None,
        body="I keep your places.", body_hash="b" * 64, based_on_seq=1, idempotency_key="key-of-the-answer",
        idempotency_hash="a" * 64, created_at="2026-01-01T09:00:00+09:00")
    stored, at = definition_store.draft(flow_id), layout_store.positions(flow_id)

    # not sent, blank, said by nobody, written by the AI only
    for words in ({}, {"user_words": " "}, {"user_words": "do not tidy"}, {"user_words": "keep your places"}):
        error = place(422, cards=[{"label": "New"}], layout={**LAYOUT, "tidy": False, **words})
        assert error["code"] == "layout_tidy_not_asked" and "layout.user_words" in error["params"]["next"]

    assert (definition_store.draft(flow_id), layout_store.positions(flow_id)) == (stored, at)


@pytest.mark.parametrize("gap", [100, 104, 107])
def test_a_card_placed_without_a_tidy_keeps_the_drawn_height_away(client, place, put, flow, flow_id, admin_user, gap):
    keys = flow_graph.drawn(flow, admin_user, ["r s b", "z"])
    put(keys, r=(0, 0), s=(260, 0), b=(520, 0), z=(780, gap))

    answer = place(cards=[{"label": "New"}], after=keys["b"], gate=False, layout=AS_ASKED)

    assert places(client, flow_id, keys["s"])[placed_keys(answer)[0]] == (780, 320)
