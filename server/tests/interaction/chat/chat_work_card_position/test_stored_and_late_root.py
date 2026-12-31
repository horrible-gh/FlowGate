"""Stored chat card places survive new work and a later root card."""
import pytest

from flowgate.account.settings.repository import user_card_layout
from flowgate.flow.graph.engine import root_start
from flowgate.flow.graph.model.root_binding import doc_key
from flowgate.flow.graph.run.source_card import entry
from testkit.seed import delivery_gate, source_cards
from testkit.seed.chat_card_positions import places


def test_the_place_stays_when_more_work_is_gathered_or_the_end_is_told_again(chat_work, worktree_flow, worktree_chat,
                                                                             admin_user, stand):
    start, run = chat_work("a.txt")
    [card] = source_cards.cards(worktree_flow)
    assert places(worktree_flow) == {card["key"]: (260, 0)}
    stand({card["key"]: (700, 500)})

    entry.chat_ended(worktree_flow["group_id"], run.run_id, doc_id=worktree_chat["doc_id"], start_head=start,
                     user_id=admin_user["user_id"])
    chat_work("b.txt")

    assert source_cards.cards(worktree_flow) == [card] and places(worktree_flow) == {card["key"]: (700, 500)}


@pytest.mark.parametrize("preference, card_at, document_at, expected", [
    (None, (260, 0), None, (0, 0)), ("vertical", (0, 160), None, (0, 0)), (None, (260, 0), (0, 320), (0, 320)),
    (None, (260, 0), (300, 50), (0, 0)), (None, (0, 0), None, (0, 160))],
    ids=["one step before", "vertical", "where its document stood", "its document stood on a card", "no room before"])
def test_a_start_card_that_comes_later_is_drawn_beside_the_done_card(
        chat_work, worktree_flow, admin_user, stand, preference, card_at, document_at, expected):
    if preference:
        user_card_layout.upsert(admin_user["user_id"], preference)
    chat_work()
    [card] = source_cards.cards(worktree_flow)
    if card_at == (0, 0):
        stand({card["key"]: card_at})                                   # a card made before places were stored
    root = delivery_gate.root_document(worktree_flow, admin_user)
    if document_at:
        stand({doc_key(root["doc_id"]): document_at})

    key = root_start.ensure_in_guard(worktree_flow["group_id"])

    assert places(worktree_flow) == {key: expected, card["key"]: card_at}
