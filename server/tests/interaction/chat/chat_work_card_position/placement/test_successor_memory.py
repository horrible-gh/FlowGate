"""Moving the successor cards leaves the layout learning unchanged."""
import pytest

from flowgate.flow.graph.store import layout_memory
from testkit.seed import flow_graph
from testkit.seed.chat_card_positions import named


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
