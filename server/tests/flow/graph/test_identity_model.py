"""Pure card identity rules of ``model`` (no DB): rematching recorded cards to the current sequence rows (``rematch``)
and handing an identity along a document's supersede chain (``supersede``)."""
import itertools

from flowgate.flow.graph.model.rematch import lcs_pairs, linear_pairs, rematch, same_type_and_label
from flowgate.flow.graph.model.supersede import chain_reaches, live_end, pending_handoffs

FLOW = "proj.none.0051"


def recorded(key, item_id, item_seq, item_type, label, order, source="sequence_slot", card=None, result=None):
    return {"node_key": key, "identity_source": source, "item_id": item_id, "item_seq": item_seq,
            "item_type": item_type, "label": label, "sort_order": order, "source_wp_card_id": card,
            "result_doc_id": result}


def row(item_id, item_seq, item_type, label, order, card=None, result=None):
    return {"id": item_id, "item_seq": item_seq, "type": item_type, "label": label, "sort_order": order,
            "source_wp_card_id": card, "result_doc_id": result}


def keys_of(result):
    return {assignment.row["id"]: assignment.node_key for assignment in result.assignments}


def new_slot_keys():
    counter = itertools.count(1)
    return lambda: f"slot_new{next(counter)}"


def document(doc_id, superseded_by=None, status="open", group=FLOW):
    return {"doc_id": doc_id, "superseded_by": superseded_by, "status": status, "group_id": group}


def test_rows_keep_their_documents_a_moved_card_keeps_its_slot_and_a_new_row_gets_a_new_slot():
    prev = [recorded("doc:doc-N", 4811, 1, "N", "Survey", 0, "document", result="doc-N"),
            recorded("doc:doc-NR", 4812, 2, "NR", "Survey result", 1, "document", result="doc-NR"),
            recorded("slot_q7", 4820, 5, "D", "Sort design", 2, card="c_k0")]
    cur = [row(4811, 1, "N", "Survey", 0, result="doc-N"), row(4812, 2, "NR", "Survey result", 1, result="doc-NR"),
           row(4831, 6, "P", "Sort protocol", 2), row(4832, 7, "D", "Sort design", 3, card="c_k0")]

    result = rematch(prev, cur, {4811, 4812}, new_slot_key=new_slot_keys())

    assert keys_of(result) == {4811: "doc:doc-N", 4812: "doc:doc-NR", 4831: "slot_new1", 4832: "slot_q7"}
    assert result.retired_keys == [] and result.handoffs == []


def test_a_started_slot_hands_its_identity_to_its_document():
    result = rematch([recorded("slot_a", 10, 3, "D", "Design", 0)], [row(10, 3, "D", "Design", 0, result="doc-D")],
                     {10}, new_slot_key=new_slot_keys())

    assert keys_of(result) == {10: "doc:doc-D"}
    assert result.handoffs == [("slot_a", "doc:doc-D")]


def test_a_protected_report_row_keeps_a_row_identity():
    cur = [row(20, 3, "T", "Build", 0, result="doc-T"), row(21, 4, "TR", "Report", 1)]

    result = rematch([recorded("slot_tr", 21, 4, "TR", "Report", 1)], cur, {20, 21}, new_slot_key=new_slot_keys())

    assert keys_of(result) == {20: "doc:doc-T", 21: "row:21"}
    assert result.handoffs == [("slot_tr", "row:21")]


def test_a_superseded_result_document_is_followed_to_its_successor():
    docs = {"old": {"doc_id": "old", "superseded_by": "new"}, "new": {"doc_id": "new"}}

    result = rematch([recorded("doc:old", 30, 1, "D", "Design", 0, "document", result="old")],
                     [row(30, 1, "D", "Design", 0, result="new")], {30}, new_slot_key=new_slot_keys(),
                     supersede_reaches=lambda old, new: chain_reaches(old, new, docs))

    assert result.handoffs == [("doc:old", "doc:new")]


def test_ties_pair_the_earlier_card_and_a_changed_label_is_a_new_card():
    two_recorded = rematch([recorded("slot_1", 1, 1, "D", "Design", 0), recorded("slot_2", 2, 2, "D", "Design", 1)],
                           [row(9, 3, "D", "Design", 0)], set(), new_slot_key=new_slot_keys())
    two_rows = rematch([recorded("slot_1", 1, 1, "D", "Design", 0)],
                       [row(8, 2, "D", "Design", 0), row(9, 3, "D", "Design", 1)], set(), new_slot_key=new_slot_keys())
    renamed = rematch([recorded("slot_1", 1, 1, "D", "Design", 0)], [row(8, 2, "D", "Other design", 0)], set(),
                      new_slot_key=new_slot_keys())

    assert keys_of(two_recorded) == {9: "slot_1"} and two_recorded.retired_keys == ["slot_2"]
    assert keys_of(two_rows) == {8: "slot_1", 9: "slot_new1"}
    assert keys_of(renamed) == {8: "slot_new1"} and renamed.retired_keys == ["slot_1"]


def test_the_first_record_gives_each_row_its_identity():
    cur = [row(1, 1, "N", "Survey", 0, result="doc-N"), row(2, 2, "NR", "Result", 1), row(3, 3, "D", "Design", 2)]

    result = rematch([], cur, {1, 2}, new_slot_key=new_slot_keys())

    assert keys_of(result) == {1: "doc:doc-N", 2: "row:2", 3: "slot_new1"}


def test_the_longest_common_pairing_and_the_linear_fallback_agree_on_a_simple_input():
    recorded_cards = [{"item_type": t, "label": t} for t in "ABCD"]
    current_rows = [{"type": t, "label": t} for t in "AXCD"]

    for pairs in (lcs_pairs(recorded_cards, current_rows, same_type_and_label),
                  linear_pairs(recorded_cards, current_rows, same_type_and_label)):
        assert [(p["label"], c["label"]) for p, c in pairs] == [("A", "A"), ("C", "C"), ("D", "D")]


def test_an_identity_goes_to_the_live_end_of_its_chain_nearest_first():
    docs = {d["doc_id"]: d for d in [document("a", "b"), document("b", "c"), document("c")]}

    assert live_end(FLOW, docs["a"], docs) == (docs["c"], 2)
    assert pending_handoffs(FLOW, docs, {"doc:a", "doc:b"}, set()) == [
        {"from_key": "doc:b", "to_key": "doc:c", "hops": 1}, {"from_key": "doc:a", "to_key": "doc:c", "hops": 2}]
    assert pending_handoffs(FLOW, docs, {"doc:a"}, {"doc:a"}) == []


def test_no_identity_goes_along_a_cancelled_foreign_or_cyclic_chain():
    docs = {d["doc_id"]: d for d in [document("a", "b"), document("b", status="cancelled"),
                                      document("x", "y"), document("y", group="other"),
                                      document("p", "q"), document("q", "p")]}

    assert pending_handoffs(FLOW, docs, {"doc:a", "doc:x", "doc:p"}, set()) == []
