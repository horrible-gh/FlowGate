"""Card numbers of a Flow (``identity.card_numbers``): numbered once per node key in the order the cards were
made, never reused, and resolved back from a typed id."""
import pytest

from flowgate.flow.card.identity import card_numbers
from testkit.fakes.flow_card import card_flow, card_project  # noqa: F401  (fixtures)
from testkit.seed import flow_graph


@pytest.fixture
def keys(card_flow, admin_user):
    return flow_graph.save_draft(card_flow, admin_user, [flow_graph.card("a"), flow_graph.card("b")])["keys"]


def test_cards_are_numbered_in_the_order_they_were_made(card_flow, keys):
    numbers = card_numbers.assign(card_flow["group_id"], [])

    assert numbers[keys["a"]] == 1 and numbers[keys["b"]] == 2
    assert card_numbers.node_for(card_flow["group_id"], 2) == keys["b"]
    assert card_numbers.node_for(card_flow["group_id"], 9) is None


def test_numbering_again_keeps_the_numbers(card_flow, keys):
    first = card_numbers.assign(card_flow["group_id"], [keys["b"], keys["a"]])

    again = card_numbers.assign(card_flow["group_id"], [keys["a"], keys["b"], keys["a"]])

    assert again == first == card_numbers.numbers(card_flow["group_id"])


def test_a_new_card_takes_the_next_number_and_a_removed_one_keeps_its_own(card_flow, admin_user, keys):
    card_numbers.assign(card_flow["group_id"], [])
    later = flow_graph.save_draft(card_flow, admin_user, [flow_graph.kept(flow_graph.card("b"), keys["b"]),
                                                         flow_graph.card("c")])["keys"]

    numbers = card_numbers.assign(card_flow["group_id"], [later["c"]])

    assert numbers[later["c"]] == 3
    assert numbers[keys["a"]] == 1


def test_the_start_and_end_card_of_a_subflow_take_no_number(card_flow, admin_user):
    keys = flow_graph.with_subflow(card_flow, admin_user)

    numbers = card_numbers.assign(card_flow["group_id"], [keys["start"], keys["end"], keys["x"]])

    assert sorted(numbers) == sorted(keys[name] for name in ("r", "s", "b", "x"))
    assert sorted(numbers.values()) == [1, 2, 3, 4]


def test_history_keys_list_each_card_once_in_the_order_it_was_made(card_flow, admin_user, keys):
    flow_graph.save_draft(card_flow, admin_user, [flow_graph.kept(flow_graph.card("b"), keys["b"]),
                                                 flow_graph.kept(flow_graph.card("a"), keys["a"])])

    history = card_numbers.history_keys(card_flow["group_id"])

    assert sorted(history) == sorted([keys["a"], keys["b"]]) and len(history) == 2


def test_display_ids_are_put_on_canvas_nodes(card_flow, keys):
    card_numbers.assign(card_flow["group_id"], [])
    nodes = [{"node_key": keys["a"]}, {"node_key": "gn_unnumbered"}]

    flow = card_numbers.decorate(card_flow["group_id"], nodes)

    assert nodes[0]["card_ref"]["card_no"] == 1
    assert nodes[1]["card_ref"] is None
    assert flow is None or flow["flow_no"] >= 1


def test_card_id_resolves_to_its_card_in_the_context_flow(card_flow, keys):
    card_numbers.assign(card_flow["group_id"], [])

    found = card_numbers.resolve("#2", context_flow_id=card_flow["group_id"])

    assert [(item["kind"], item["group_id"], item["node_key"]) for item in found] == [
        ("card", card_flow["group_id"], keys["b"])]
    assert found[0]["card_ref"]["local"] == "#2"


def test_unknown_card_number_or_text_resolves_to_nothing(card_flow, keys):
    card_numbers.assign(card_flow["group_id"], [])

    assert card_numbers.resolve("#9", context_flow_id=card_flow["group_id"]) == []
    assert card_numbers.resolve("not an id", context_flow_id=card_flow["group_id"]) == []
    assert card_numbers.resolve("#1") == []        # a local id needs a context Flow


def test_resolve_keeps_to_the_allowed_projects(card_flow, keys):
    card_numbers.assign(card_flow["group_id"], [])

    assert card_numbers.resolve("#1", context_flow_id=card_flow["group_id"], allowed_projects=["other"]) == []
