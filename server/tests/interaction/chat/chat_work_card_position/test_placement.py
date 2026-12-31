"""A chat work card is drawn after the preceding card and moves only its successors."""
import pytest

from flowgate.account.settings.repository import user_card_layout
from flowgate.flow.graph.store import layout_memory
from testkit.seed import flow_graph
from testkit.seed.chat_card_positions import named, places


@pytest.mark.parametrize("main, at, expected", [
    ("r a", {}, (520, 0)),
    ("r a b c", {"r": (0, 0), "a": (260, 0), "b": (520, 0), "c": (520, 160)}, (260, 160)),
    ("r a", {"r": (0, 0), "a": (0, 160)}, (0, 320)),
    ("r a", {"r": (0, 0), "a": (500, 300)}, (760, 300)),
], ids=["one line", "second line", "vertical", "the card before was moved"])
def test_the_card_is_drawn_right_after_the_card_before_it(begin, chat_work, main, at, expected):
    work = begin([main], at, *main.split()[1:])
    before = {alias: places(work.flow)[key] for alias, key in work.keys.items()}

    chat_work()

    assert named(work) == {**before, "chat": expected}


@pytest.mark.parametrize("mode, behind", [("step", "pending"), (None, "open")], ids=["waiting", "stopped"])
def test_the_cards_behind_it_go_one_place_on_and_nothing_is_learned_from_it(begin, chat_work, admin_user, mode, behind):
    work = begin(["r a b c"], {}, "a", mode=mode)
    undo = layout_memory.save_undo(work.flow_id, admin_user["user_id"], {})
    layout_memory.mark_placed(work.flow_id, admin_user["user_id"], {work.keys["b"]: (520, 0, work.keys["a"])})

    chat_work()

    assert flow_graph.node_states(work.run_id).get(work.keys["b"], "pending") == behind
    assert named(work) == {"r": (0, 0), "a": (260, 0), "chat": (520, 0), "b": (780, 0), "c": (1040, 0)}
    assert layout_memory.placed_since(work.flow_id, undo) == {work.keys["b"]: (780, 0)}
    assert layout_memory.last_undo_id(work.flow_id) == undo and layout_memory.samples(admin_user["user_id"]) == []


@pytest.mark.parametrize("width", [800, 1060], ids=["three cards wide", "four cards wide"])
def test_the_cards_behind_it_keep_their_order_whatever_canvas_width_was_last_looked_at(
        begin, chat_work, admin_user, width):
    user_card_layout.upsert(admin_user["user_id"], "auto")
    layout_memory.save_width(admin_user["user_id"], width)
    work = begin(["r a b c"], {"r": (0, 0), "a": (260, 0), "b": (520, 0), "c": (780, 0)}, "a")

    chat_work()

    assert named(work) == {"r": (0, 0), "a": (260, 0), "chat": (520, 0), "b": (780, 0), "c": (780, 160)}


def test_a_card_of_another_line_and_a_document_are_passed_over(begin, chat_work, papers):
    work = begin(["r a b", "a x"], {"r": (0, 0), "a": (260, 0), "b": (520, 0), "x": (780, 0)}, "a")
    paper = papers([(1040, 0)])

    chat_work()

    assert named(work) == {"r": (0, 0), "a": (260, 0), "chat": (520, 0), "x": (780, 0), "b": (1300, 0)}
    assert paper.items() <= places(work.flow).items()
