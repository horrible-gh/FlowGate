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


def test_startup_supersedes_a_report_draft_a_retry_left_on_no_line(card_flow, admin_user):
    """F178-2: a retry before ``retire_replaced_draft`` moved the report line to a new draft and left the old one alive
    on no line. The startup cleanup supersedes it with the line's report; a line's document, a card draft with a body
    and a person's document stay."""
    from flowgate.flow.card.documents import document_access, lines, repository, slots
    from flowgate.flow.graph.canvas.flow_guard import with_flow_guard
    from flowgate.infra.storage.paths import resolve_storage_path

    keys = flow_graph.save_draft(card_flow, admin_user, [flow_graph.card("a")])["keys"]
    flow_id, node = card_flow["group_id"], {"node_key": keys["a"], "label": "Card a"}
    slot = next(s for s in slots.card_slots("custom", None) if s.slot == slots.REPORT)
    before = _lines(card_flow, keys["a"])
    orphan, instruction = before[("report", "TR")]["doc_id"], before[("instruction", "T")]["doc_id"]

    def old_retry():                                # the retry as it was: new report, old draft not retired
        new = document_access.create_document(card_flow, node, slot, admin_user["user_id"])
        repository.retarget(flow_id, keys["a"], "report", "TR", "TR", new)
        return new, document_access.create_document(card_flow, node, slot, admin_user["user_id"])

    new, written = with_flow_guard(flow_id, old_retry)
    path = resolve_storage_path(flow_card.document(written)["file_path"], card_flow["project_id"])
    path.write_text(path.read_text(encoding="utf-8") + "Written.\n", encoding="utf-8")
    person = flow_card.standalone_document(card_flow, admin_user, type_code="TR", body="")["doc_id"]

    assert lines.retire_orphan_drafts_all() == [(orphan, new)]
    assert flow_card.document(orphan)["superseded_by"] == new
    assert [flow_card.document(d)["superseded_by"] for d in (new, instruction, written, person)] == [None] * 4
    assert lines.retire_orphan_drafts_all() == []


def test_startup_keeps_a_report_draft_another_line_shows_through_its_supersede_chain(card_flow, admin_user):
    """F178-2 rework: a blank card draft no line stores but another card's line shows (the live end of that line's
    supersede chain) is not an orphan, even when its own card's line shows a newer report."""
    from flowgate.flow.card.documents import document_access, lines, repository, slots
    from flowgate.flow.graph.canvas.flow_guard import with_flow_guard

    keys = flow_graph.save_draft(card_flow, admin_user, [flow_graph.card("a"), flow_graph.card("b")])["keys"]
    flow_id, node = card_flow["group_id"], {"node_key": keys["a"], "label": "Card a"}
    slot = next(s for s in slots.card_slots("custom", None) if s.slot == slots.REPORT)
    draft = _lines(card_flow, keys["a"])[("report", "TR")]["doc_id"]
    other = _lines(card_flow, keys["b"])[("report", "TR")]["doc_id"]

    def old_retry():                                # card a's line moves on; card b's line follows a chain to a's draft
        new = document_access.create_document(card_flow, node, slot, admin_user["user_id"])
        repository.retarget(flow_id, keys["a"], "report", "TR", "TR", new)
        document_access.supersede(other, draft)
        return new

    with_flow_guard(flow_id, old_retry)

    assert lines.orphan_drafts(flow_id) == []
    assert lines.retire_orphan_drafts_all() == []
    assert flow_card.document(draft)["superseded_by"] is None


def test_startup_cleanup_failure_names_the_flow_and_reaches_the_server_log_file(card_flow, admin_user, monkeypatch,
                                                                                 tmp_path):
    """F178-2 rework: ``lines``' records reach LogAssist's file handler (``logs/default.log``), and a Flow whose cleanup
    fails is handed back to the startup summary."""
    import logging

    from flowgate.flow.card.documents import lines

    flow_graph.save_draft(card_flow, admin_user, [flow_graph.card("a")])
    flow_id = card_flow["group_id"]

    def boom(_flow_id):
        raise RuntimeError("scan failed")

    monkeypatch.setattr(lines, "orphan_drafts", boom)
    log_file = tmp_path / "default.log"
    handler = logging.FileHandler(log_file, encoding="utf-8")
    assist = logging.getLogger("LogAssist.log")
    assist.addHandler(handler)
    try:
        failed: list[str] = []
        assert lines.retire_orphan_drafts_all(failed) == []
    finally:
        assist.removeHandler(handler)
        handler.close()

    assert flow_id in failed
    assert f"[orphan_draft] {flow_id}: startup cleanup failed: RuntimeError: scan failed" in log_file.read_text("utf-8")
