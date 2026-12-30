"""The start card a chat places in a Flow that only held cards of source changes: connected, bound and drawn in front of
the first of them, like the one a registered root document gets."""
import pytest

from flowgate.flow.card.documents import repository as card_lines
from flowgate.flow.graph.canvas.canvas import drawn_positions, load_flow
from flowgate.flow.graph.store import assignment_store
from flowgate.interaction.chat.control import service
from testkit.seed import documents, source_cards


@pytest.fixture
def card(talk, repo, worktree_flow):
    """The done card of a chat's work, the only card of the Flow."""
    talk(lambda: source_cards.commit(repo, "chat.txt", "chat\n"))
    [made] = source_cards.cards(worktree_flow)
    return made


@pytest.fixture
def place(worktree_flow, admin_user):
    """``place(doc_type, x=, y=)``: a chat places the start card -> the placement's answer."""
    return lambda doc_type, **at: service.place(load_flow(worktree_flow["group_id"]), admin_user["user_id"],
                                                {"cards": [{"doc_type": doc_type, **at}]}, "en")


@pytest.mark.parametrize("doc_type", ["R", "B"])
@pytest.mark.parametrize("spot, written, expected", [
    ({}, False, (0, 0)), ({}, True, (0, 0)), ({"x": 0, "y": 320}, False, (0, 320))],
    ids=["no document yet", "its document is there", "a requested place"])
def test_a_start_card_a_chat_places_later_goes_in_front_of_the_done_card(
        card, place, worktree_flow, admin_user, doc_type, spot, written, expected):
    flow_id = worktree_flow["group_id"]
    root = documents.create_document(worktree_flow, admin_user, type_code=doc_type)["doc_id"] if written else None

    answer = place(doc_type, **spot)

    key = answer["root"]["node_key"]
    first, second = source_cards.line(worktree_flow)
    assert (first["key"], first["status"], second["key"], second["status"]) == (key, "done", card["key"], "done")
    assert drawn_positions(flow_id, None)[None] == {key: expected, card["key"]: (260, 0)}
    [line] = [row for row in card_lines.rows(flow_id) if row["node_key"] == key]
    assert line["doc_id"] == answer["root"]["doc_id"] == assignment_store.root_binding(flow_id)["doc_id"]
    assert (line["doc_id"] == root, bool(line["owned"])) == (written, not written)


def test_a_start_card_beside_a_root_of_the_other_kind_stays_unconnected(card, place, worktree_flow, admin_user):
    flow_id = worktree_flow["group_id"]
    documents.create_document(worktree_flow, admin_user, type_code="R")

    place("B")

    assert [c["key"] for c in source_cards.line(worktree_flow)] == [card["key"]]
    assert assignment_store.root_binding(flow_id) is None
