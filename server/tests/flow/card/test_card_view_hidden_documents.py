"""What the Canvas draws of card line documents (``documents.lines.CardView``, read by ``GET /flows/{flow_id}/canvas``):
a document a card line holds, or held before a save removed its draft-only card, is drawn inside its card only, also
once the card has left the Graph, so a card leaves no free card behind. A root a requirement card only shows is the
one line document left to the Canvas."""
import pytest

from flowgate.flow.card.documents import document_access, lines, repository
from flowgate.flow.graph.canvas.flow_guard import with_flow_guard
from flowgate.flow.graph.ports import card_document_ports
from testkit.fakes.flow_card import card_flow, card_project  # noqa: F401  (fixtures)
from testkit.seed import flow_card, flow_graph


def _drawn(client, flow):
    response = client.get(f"/api/v1/flows/{flow['group_id']}/canvas")
    assert response.status_code == 200, response.text
    return {node["node_key"] for node in response.json()["nodes"]}


def _line(flow, node_key, slot):
    return next(row for row in flow_card.stored_lines(flow) if row["node_key"] == node_key and row["slot"] == slot)


def test_a_result_on_a_card_that_left_the_graph_is_not_drawn_as_a_free_card(client, card_flow, admin_user):
    flow_id = card_flow["group_id"]
    keys = flow_graph.confirm(card_flow, admin_user, [flow_graph.root("r"), flow_graph.card("a")], [("r", "a")])["keys"]
    result = flow_card.standalone_document(card_flow, admin_user, title="Report", type_code="TR", body="Done.\n")
    with_flow_guard(flow_id, lambda: card_document_ports.result_bound(flow_id, keys["a"], result["doc_id"]))
    person = flow_card.standalone_document(card_flow, admin_user)
    report = _line(card_flow, keys["a"], "report")
    assert report["doc_id"] == result["doc_id"] and not report["owned"]

    flow_graph.confirm(card_flow, admin_user, [flow_graph.kept(flow_graph.root("r"), keys["r"]), flow_graph.card("b")],
                       [(keys["r"], "b")])

    drawn = _drawn(client, card_flow)
    assert _line(card_flow, keys["a"], "report")["doc_id"] == result["doc_id"]   # the first revision keeps the line
    assert keys["a"] not in drawn and f"doc:{result['doc_id']}" not in drawn
    assert f"doc:{person['doc_id']}" in drawn                                    # a document of no line stays free


@pytest.mark.parametrize("root_exists, hidden", [(True, False), (False, True)])
def test_a_root_is_left_to_the_canvas_only_when_its_card_did_not_make_it(card_flow, admin_user, root_exists, hidden):
    if root_exists:
        flow_card.standalone_document(card_flow, admin_user, title="Requirement", type_code="R")
    keys = flow_graph.save_draft(card_flow, admin_user, [flow_graph.root("r"), flow_graph.card("a")], [("r", "a")])["keys"]
    docs = {doc["doc_id"]: doc for doc in document_access.flow_documents(card_flow["group_id"])}
    root = _line(card_flow, keys["r"], "requirement")

    view = lines.CardView(card_flow["group_id"], docs)

    assert bool(root["owned"]) is not root_exists
    assert (root["doc_id"] in view.hidden_doc_ids) is hidden
    assert {_line(card_flow, keys["a"], slot)["doc_id"] for slot in ("instruction", "report")} <= view.hidden_doc_ids


def test_an_approved_document_of_a_removed_draft_card_is_not_drawn_as_a_free_card(client, card_flow, admin_user):
    """A draft-only card's line is deleted when the card is removed; the document that went past draft stays (only a
    person deletes it) and its card meta still names the card, so the Canvas draws no free card for it."""
    keys = flow_graph.save_draft(card_flow, admin_user, [flow_graph.card("a"), flow_graph.card("b")])["keys"]
    node = {"node_key": keys["a"], "node_type": "custom"}
    approved = flow_card.write_line(client, card_flow, node, "instruction", "Written.\n")["doc_id"]
    decided = client.post(f"/api/v1/flows/{card_flow['group_id']}/nodes/{keys['a']}/documents/instruction/decision",
                          json=flow_card.decision_request(client, card_flow, node, "instruction"))
    assert decided.status_code == 200, decided.text
    person = flow_card.standalone_document(card_flow, admin_user)

    flow_graph.save_draft(card_flow, admin_user, [flow_graph.kept(flow_graph.card("b"), keys["b"])])

    drawn = _drawn(client, card_flow)
    assert [row for row in flow_card.stored_lines(card_flow) if row["node_key"] == keys["a"]] == []
    assert flow_card.document(approved)["doc_review_status"] == "approved"     # the document is kept, not deleted
    assert f"doc:{person['doc_id']}" in drawn                                    # a document of no line stays free
    assert keys["a"] not in drawn and f"doc:{approved}" not in drawn


def test_a_root_a_line_only_shows_stays_on_the_canvas_though_a_card_made_it(card_flow, admin_user):
    flow_id = card_flow["group_id"]
    keys = flow_graph.save_draft(card_flow, admin_user, [flow_graph.root("r")])["keys"]
    root = _line(card_flow, keys["r"], "requirement")
    with_flow_guard(flow_id, lambda: repository.rebind(flow_id, keys["r"], "requirement", root["doc_type"], root["doc_id"]))
    docs = {doc["doc_id"]: doc for doc in document_access.flow_documents(flow_id)}

    view = lines.CardView(flow_id, docs)

    assert not _line(card_flow, keys["r"], "requirement")["owned"]
    assert root["doc_id"] not in view.hidden_doc_ids
