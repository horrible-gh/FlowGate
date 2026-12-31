"""A first card moves behind the occupied positions when another comes in front."""
from testkit.seed import flow_graph_release, source_cards
from testkit.seed.chat_card_positions import places


def test_the_first_card_of_a_line_goes_behind_what_is_in_its_way_when_a_card_comes_in_front(
        chat_work, worktree_flow, client, papers):
    chat_work("a.txt")
    [first] = source_cards.cards(worktree_flow)
    run_id = client.get(f"/api/v1/flows/{worktree_flow['group_id']}/runs/current").json()["run"]["run_id"]
    flow_graph_release.set_status(run_id, first["key"], "pending")      # the card as a rewind leaves it
    taken = papers([(520 + 260 * at, 0) for at in range(60)])

    chat_work("b.txt")

    new = next(card["key"] for card in source_cards.cards(worktree_flow) if card["key"] != first["key"])
    assert places(worktree_flow) == {**taken, new: (260, 0), first["key"]: (520 + 260 * 60, 0)}
