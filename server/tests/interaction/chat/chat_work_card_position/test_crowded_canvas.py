"""A chat work card finds a place even with sixty occupied places."""
import pytest

from flowgate.flow.graph.model import card_layout
from testkit.seed import flow_graph, source_cards
from testkit.seed.chat_card_positions import named, places


@pytest.mark.parametrize("main, behind, moved", [
    ("r a", {}, {}), ("r a b", {"b": (520 + 260 * 60, 0)}, {"b": (520 + 260 * 61, 0)})],
    ids=["nothing behind", "a stopped card behind"])
def test_a_card_finds_a_place_behind_sixty_taken_ones_and_keeps_it(begin, chat_work, papers, main, behind, moved):
    work = begin([main], {"r": (0, 0), "a": (260, 0), **behind}, "a")
    taken = papers([(520 + 260 * at, 0) for at in range(60)])

    chat_work()

    drawn, [card] = places(work.flow), source_cards.cards(work.flow)
    assert named(work) == {"r": (0, 0), "a": (260, 0), "chat": (520 + 260 * 60, 0), **moved}
    assert taken.items() <= drawn.items() and not card_layout.overlapped(drawn, [card["key"]])
    states = flow_graph.node_states(work.run_id)
    assert (states[work.keys["a"]], card["status"], source_cards.unfinished(work.flow)) == ("done", "done", 0)

    source_cards.make_again(work.flow)

    assert places(work.flow) == drawn and source_cards.cards(work.flow) == [card]
    assert flow_graph.node_states(work.run_id) == states and source_cards.unfinished(work.flow) == 0
