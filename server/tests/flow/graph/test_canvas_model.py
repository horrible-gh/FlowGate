"""Pure Canvas rules of ``model`` (no DB): the kind / state / editable tables (``canvas_mapping``), the ownership truth
table (``ownership``), the automatic positions (``auto_layout``) and the layout request shape (``layout_request``)."""
import pytest

from flowgate.flow.graph.model import canvas_mapping as cm
from flowgate.flow.graph.model.auto_layout import layout
from flowgate.flow.graph.model.layout_request import LAYOUT_POSITIONS_MAX, NODE_KEY_MAX_LEN, parse_layout
from flowgate.flow.graph.model.ownership import judge_ownership

FLOW = "proj.none.0051"


KINDS = [
    ("R", "requirement"), ("b", "requirement"), ("DB", "design"), ("NR", "research"), ("WP", "unknown"),
    ("TR2", "task"), ("V", "test"), ("DC", "approval"), ("A", "memo"), ("ZZ", "unknown"), (None, "unknown"),
]


def test_a_document_type_maps_to_its_card_kind():
    assert [cm.kind_for_type(type_code) for type_code, _ in KINDS] == [kind for _, kind in KINDS]


STATES = [
    ("approved", "R", "done"), ("wf_done", "R", "done"), ("pending_review", "N", "review"),
    ("revised", "D", "review"), ("rejected", "D", "blocked"), ("wf_in_progress", "R", "in_progress"),
    (None, "M", "done"), (None, "CH", "done"), (None, "Q", "in_progress"), ("weird", "D", None),
]


def test_a_review_status_maps_to_its_card_state():
    assert [cm.document_state(review, type_code) for review, type_code, _ in STATES] == [state for *_, state in STATES]


def test_a_slot_without_a_result_is_a_draft():
    assert cm.slot_state(None, "approved", "D") == "draft"
    assert cm.slot_state("doc", "approved", "D") == "done"


@pytest.mark.parametrize("doc, alive", [
    ({"group_id": FLOW, "status": "open"}, True),
    ({"group_id": FLOW, "status": "cancelled"}, False),
    ({"group_id": FLOW, "status": "open", "superseded_by": "x"}, False),
    ({"group_id": "other", "status": "open"}, False),
])
def test_only_an_open_unreplaced_document_of_the_flow_is_alive(doc, alive):
    assert cm.is_alive(doc, FLOW) is alive


def test_the_collapse_query_keeps_its_order_and_sets_unknown_names_apart():
    assert cm.parse_collapse("conversation,memo,archive, memo") == (["conversation", "memo"], ["archive"])
    assert cm.parse_collapse(None) == ([], [])


def test_documents_and_slots_move_but_only_a_draft_card_changes_structure():
    for state in cm.OWNERSHIP_STATES:
        assert cm.editable_for(state, "document") == {"move": True, "structure": False}
        assert cm.editable_for(state, "sequence_slot") == {"move": True, "structure": False}
    assert cm.editable_for("unassigned", "draft_node") == {"move": True, "structure": True}


@pytest.mark.parametrize("assigned, sequence, state", [
    (False, False, "unassigned"), (False, True, "v01"), (True, False, "graph"), (True, True, "conflict"),
])
def test_ownership_follows_the_graph_assignment_and_the_sequence(assigned, sequence, state):
    assert judge_ownership(assigned, sequence) == state


def test_free_documents_are_placed_in_one_row():
    keys = ["R", "N", "M", "Q", "D"]

    placed = layout("documents", free_docs=keys)

    assert [(placed[k]["x"], placed[k]["y"], placed[k]["source"]) for k in keys] == [
        (0, 0, "auto"), (260, 0, "auto"), (520, 0, "auto"), (780, 0, "auto"), (1040, 0, "auto")]


def test_a_sequence_is_placed_in_a_chain_and_follows_a_saved_card():
    placed = layout("sequence", chain=["R", "N", "NR", "D"], free_docs=["M"])
    moved = layout("sequence", chain=["R", "N", "P"], saved={"N": (300.0, 40.0)})

    assert [(placed[k]["x"], placed[k]["y"]) for k in ["R", "N", "NR", "D", "M"]] == [
        (0, 0), (260, 0), (520, 0), (780, 0), (260, 180)]
    assert moved["N"] == {"x": 300.0, "y": 40.0, "source": "saved"}
    assert moved["P"] == {"x": 560.0, "y": 40.0, "source": "auto"}


def test_an_automatic_card_that_would_overlap_a_saved_one_moves_down():
    placed = layout("documents", free_docs=["A", "B"], saved={"A": (250.0, 10.0)})

    assert placed["B"] == {"x": 260, "y": 120, "source": "auto"}


def test_a_layout_request_is_checked_field_by_field():
    assert parse_layout({"positions": [], "viewport": None}).only_empty
    bad = parse_layout({"positions": [{"node_key": "doc:a", "x": "320", "y": 60}], "viewport": {"x": 0, "y": 0, "zoom": 0}})
    assert bad.errors == [{"field": "positions[0].x", "reason": "not_a_number"},
                          {"field": "viewport.zoom", "reason": "not_positive"}]
    too_many = parse_layout({"positions": [{"node_key": "k", "x": 1, "y": 1}] * (LAYOUT_POSITIONS_MAX + 1)})
    assert too_many.errors == [{"field": "positions", "reason": "too_many_items"}]
    not_a_number = parse_layout({"positions": [{"node_key": "k", "x": float("nan"), "y": 1}]})
    assert not_a_number.errors == [{"field": "positions[0].x", "reason": "not_a_number"}]


def test_a_valid_layout_request_is_normalized():
    good = parse_layout({"positions": [{"node_key": "k", "x": 1, "y": 2.5}], "viewport": {"x": -40, "y": 12, "zoom": 0.85}})

    assert not good.errors and good.positions == [{"node_key": "k", "x": 1.0, "y": 2.5}]
    assert good.viewport == {"x": -40.0, "y": 12.0, "zoom": 0.85}
    assert parse_layout({"viewport": {"x": 0, "y": 0, "zoom": 1}}).errors == []


@pytest.mark.parametrize("length, accepted", [(NODE_KEY_MAX_LEN, True), (NODE_KEY_MAX_LEN + 1, False), (200, False)])
def test_a_card_key_longer_than_the_limit_is_refused(length, accepted):
    request = parse_layout({"positions": [{"node_key": "k" * length, "x": 1, "y": 1}]})

    assert NODE_KEY_MAX_LEN == 120
    if accepted:
        assert request.errors == []
    else:
        assert request.errors == [{"field": "positions[0].node_key", "reason": "too_long"}] and request.positions == []
