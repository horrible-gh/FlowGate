"""The conflict of a chat or pull card that is run again after it was taken back can be given up: the source and the card
are as before the run, nothing starts by itself, and the next command tries anew."""
import pytest

from flowgate.flow.graph.run.result import merge as result_merge
from testkit.seed import flow_graph
from testkit.seed.flow_source_again import CHAT, SHARED, rest


def stands_still(card) -> None:
    """The card waits as after its rewind and nothing asks for it, not even the start of the server."""
    for _ in range(2):
        assert (card.work.states()[card.alias], card.work.states()["b"]) == ("pending", "pending")
        assert flow_graph.run_row(card.work.run_id)["status"] == "idle"
        assert card.client.get(card.path).json()["state"] == "hidden"
        result_merge.recover()


@pytest.mark.parametrize("alias", ["chat", "pull"])
def test_a_conflict_given_up_leaves_the_source_and_the_card_as_before(again, alias):
    """In the card's window, then by the abort of another screen; the next command tries anew, and the picked side of
    the card is what the source then holds."""
    card = again(alias)
    before = card.source()

    for where in ("window", "elsewhere"):
        shown = card.run()
        answer = card.press(shown, "give_up") if where == "window" else card.abort(shown)
        assert answer.status_code == 200, answer.text
        stands_still(card)
        assert card.source() == before, where

    answer = card.pick(card.run(), "card")

    assert answer.status_code == 200, answer.text
    assert (card.work.states()[alias], card.work.states()["b"]) == ("done", "open")
    assert card.line.texts() == {**rest(alias), SHARED: CHAT}
