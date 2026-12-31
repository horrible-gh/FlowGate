"""Successor cards retain their order at different canvas widths."""
import pytest

from flowgate.account.settings.repository import user_card_layout
from flowgate.flow.graph.store import layout_memory
from testkit.seed.chat_card_positions import named


@pytest.mark.parametrize("width", [800, 1060], ids=["three cards wide", "four cards wide"])
def test_the_cards_behind_it_keep_their_order_whatever_canvas_width_was_last_looked_at(
        begin, chat_work, admin_user, width):
    user_card_layout.upsert(admin_user["user_id"], "auto")
    layout_memory.save_width(admin_user["user_id"], width)
    work = begin(["r a b c"], {"r": (0, 0), "a": (260, 0), "b": (520, 0), "c": (780, 0)}, "a")

    chat_work()

    assert named(work) == {"r": (0, 0), "a": (260, 0), "chat": (520, 0), "b": (780, 0), "c": (780, 160)}
