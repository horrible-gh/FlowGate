"""Card document lines follow the Flow's draft (``documents.lines.sync_draft``, reached through the draft save):
placing, keeping, retyping and removing cards, and the documents each line owns."""
import json

from testkit.fakes.flow_card import card_flow, card_project  # noqa: F401  (fixtures)
from testkit.seed import flow_card, flow_graph


def _lines(flow, node_key):
    return {(row["slot"], row["doc_type"]): row for row in flow_card.stored_lines(flow) if row["node_key"] == node_key}


def _approve(client, flow, node_key, slot):
    """Write a body into the line's document and approve it through the routes (the document goes past draft)."""
    base = f"/api/v1/flows/{flow['group_id']}/nodes/{node_key}/documents"
    node = {"node_key": node_key, "node_type": "custom"}
    doc = flow_card.line_document(flow, node, slot)
    saved = client.post(f"/api/v2/flows/{flow['group_id']}/nodes/{node_key}/slots/{slot}/document/revisions",
                        json={"expected_doc_id": doc["doc_id"], "expected_revision": doc["revision_no"],
                              "content": "Written.\n", "idempotency_key": "lines-write"})
    assert saved.status_code == 200, saved.text
    view = client.get(base + "/decisions").json()
    decided = client.post(base + f"/{slot}/decision", json={
        "action": "approve", "doc_id": doc["doc_id"], "expected_revision": view["documents"][slot]["revision_no"],
        "expected_decision_version": view["decision_version"], "expected_context": view["context"],
        "request_key": "lines-approve"})
    assert decided.status_code == 200, decided.text
    return doc["doc_id"]


def test_placed_custom_card_owns_an_empty_draft_per_line(card_flow, admin_user):
    keys = flow_graph.save_draft(card_flow, admin_user, [flow_graph.card("a")])["keys"]

    lines = _lines(card_flow, keys["a"])

    assert set(lines) == {("instruction", "T"), ("report", "TR")}
    for row in lines.values():
        doc = flow_card.document(row["doc_id"])
        assert row["owned"] and doc["status"] == "draft"
        assert json.loads(doc["meta"])["graph_card"] == {"node_key": keys["a"], "slot": row["slot"], "created_empty": True}


def test_placed_test_card_has_scenario_and_report_and_no_brief_by_default(card_flow, admin_user):
    node = flow_card.test_card(card_flow, admin_user)

    assert set(_lines(card_flow, node["node_key"])) == {("scenario", "TS"), ("report", "TSR")}


def test_two_requirement_cards_show_one_root(card_flow, admin_user):
    keys = flow_graph.save_draft(card_flow, admin_user, [flow_graph.root("r1"), flow_graph.root("r2")])["keys"]

    held = {key: [row["doc_id"] for (slot, _type), row in _lines(card_flow, keys[key]).items() if slot == "requirement"]
            for key in ("r1", "r2")}
    roots = flow_card.root_documents(card_flow)

    # One card's line holds the Flow's only root. A root a line already holds is not given to another card
    # (``documents.lines._existing_root``), so the other card's requirement line stays empty and no second root is made.
    assert len(roots) == 1 and flow_card.document(roots[0])["type_code"] == "R"
    assert sorted(held.values()) == [[], roots], held


def test_gate_card_has_no_lines(card_flow, admin_user):
    keys = flow_graph.save_draft(card_flow, admin_user, [flow_graph.gate("g")])["keys"]

    assert _lines(card_flow, keys["g"]) == {}


def test_resaved_card_keeps_its_documents(card_flow, admin_user):
    keys = flow_graph.save_draft(card_flow, admin_user, [flow_graph.card("a")])["keys"]
    before = {sig: row["doc_id"] for sig, row in _lines(card_flow, keys["a"]).items()}

    flow_graph.save_draft(card_flow, admin_user, [flow_graph.kept(flow_graph.card("a", label="Renamed"), keys["a"]),
                                                  flow_graph.card("b")])

    assert {sig: row["doc_id"] for sig, row in _lines(card_flow, keys["a"]).items()} == before


def test_retyped_card_replaces_its_lines_and_deletes_the_old_drafts(card_flow, admin_user):
    keys = flow_graph.save_draft(card_flow, admin_user, [flow_graph.card("a")])["keys"]
    old = [row["doc_id"] for row in _lines(card_flow, keys["a"]).values()]

    retyped = {"node_type": "document", "doc_type": "N", "label": "Research"}
    flow_graph.save_draft(card_flow, admin_user, [flow_graph.kept(retyped, keys["a"])])

    assert set(_lines(card_flow, keys["a"])) == {("instruction", "N"), ("report", "NR")}
    assert [flow_card.document(doc_id) for doc_id in old] == [None, None]


def test_removed_draft_only_card_deletes_its_drafts(card_flow, admin_user):
    keys = flow_graph.save_draft(card_flow, admin_user, [flow_graph.card("a"), flow_graph.card("b")])["keys"]
    owned = [row["doc_id"] for row in _lines(card_flow, keys["a"]).values()]

    flow_graph.save_draft(card_flow, admin_user, [flow_graph.kept(flow_graph.card("b"), keys["b"])])

    assert _lines(card_flow, keys["a"]) == {}
    assert [flow_card.document(doc_id) for doc_id in owned] == [None, None]


def test_removed_card_keeps_a_document_that_went_past_draft(client, card_flow, admin_user):
    keys = flow_graph.save_draft(card_flow, admin_user, [flow_graph.card("a"), flow_graph.card("b")])["keys"]
    approved = _approve(client, card_flow, keys["a"], "instruction")
    report = _lines(card_flow, keys["a"])[("report", "TR")]["doc_id"]

    flow_graph.save_draft(card_flow, admin_user, [flow_graph.kept(flow_graph.card("b"), keys["b"])])

    kept = flow_card.document(approved)
    assert kept is not None and kept["doc_review_status"] == "approved"
    assert flow_card.document(report) is None


def test_approval_moves_a_draft_to_reviewed(client, card_flow, admin_user):
    keys = flow_graph.save_draft(card_flow, admin_user, [flow_graph.card("a")])["keys"]

    doc = flow_card.document(_approve(client, card_flow, keys["a"], "instruction"))

    assert doc["status"] != "draft" and doc["doc_review_status"] == "approved"
    assert doc["rejection_reason"] is None
