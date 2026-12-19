"""Sequence edit of a started workflow and of a plan pour: ``PATCH /api/v1/workflow/sequence`` keeps the protected rows (started
rows and the pending report right after a started instruction) and refuses a save that would break them, and a save that
pours a work plan (``expected_plan``) refuses a moved, missing or unreadable plan and a card order the started cards forbid.
Every refusal is 409/422/404 and leaves the stored sequence as it was. The plain edit cases are in
test_workflow_sequence_edit_routes.py."""
import pytest

from testkit.seed import flow_workflow, flow_workflow_scope, flow_workplan

SNAPSHOT_KEYS = ("id", "item_seq", "type", "label", "status", "note", "source_doc_id", "source_revision_no",
                 "source_wp_card_id")


def items_of(client, doc):
    return client.get(f"/api/v1/workflow/sequence?doc_id={doc['doc_id']}").json()["items"]


def snapshot(client, doc):
    return [{key: row[key] for key in SNAPSHOT_KEYS} for row in items_of(client, doc)]


def patch(client, doc, items, **extra):
    return client.patch("/api/v1/workflow/sequence", json={"doc_id": doc["doc_id"], "items": items, **extra})


@pytest.fixture
def started(client, flow, admin_user, decided):
    """``decided`` with its first step T started: a result document fills it, so T and its pending TR are protected."""
    stray = flow_workflow.filed_document(flow, admin_user, type_code="T")
    assert client.post(f"/api/v1/documents/{stray['doc_id']}/workflow/recover", json={}).status_code == 200
    return decided


@pytest.fixture
def plan(flow, admin_user, decided):
    """A work plan (N x1, T x2) hanging from ``decided``."""
    return flow_workplan.create_plan(flow, admin_user, root=decided)


def start_poured_row(client, flow, admin_user, doc, plan, card_id, **provenance):
    """Replace the pending steps with one T of ``plan`` that serves ``card_id`` and start it; returns the T row."""
    row = {"type": "T", "label": "Build", "source_doc_id": plan["doc_id"], **provenance}
    if card_id is not None:
        row["source_wp_card_id"] = card_id
    assert patch(client, doc, [row]).status_code == 200
    stray = flow_workflow.filed_document(flow, admin_user, type_code="T")
    assert client.post(f"/api/v1/documents/{stray['doc_id']}/workflow/recover", json={}).status_code == 200
    return next(item for item in items_of(client, doc) if item["type"] == "T" and item["status"] != "pending")


def pour_expected(plan, **extra):
    return {"wp_doc_id": plan["doc_id"], "wp_revision_no": 0, **extra}


# ── protected rows ──

def test_an_item_naming_a_row_the_sequence_does_not_have_is_sequence_item_stale(client, started):
    before = snapshot(client, started)

    response = patch(client, started, [{"item_id": 987654, "type": "N", "label": "Look around"}])

    assert response.status_code == 409, response.text
    assert response.json() == {"error": "sequence_item_stale", "doc_id": started["doc_id"], "item_index": 0,
                               "item_id": 987654}
    assert snapshot(client, started) == before


def test_an_echo_that_changes_the_type_of_a_protected_row_is_protected_row_modified(client, started):
    before = snapshot(client, started)
    started_row = before[0]

    response = patch(client, started, [{"item_id": started_row["id"], "type": "N", "label": started_row["label"]}])

    assert response.status_code == 409, response.text
    assert response.json() == {"error": "protected_row_modified", "doc_id": started["doc_id"],
                               "item_id": started_row["id"], "fields": ["type"]}
    assert snapshot(client, started) == before


def test_a_lone_report_item_beside_a_protected_pending_report_is_protected_row_echo_ambiguous(client, started):
    before = snapshot(client, started)

    response = patch(client, started, [{"type": "TR", "label": "Report"}])

    assert response.status_code == 409, response.text
    body = response.json()
    assert (body["error"], body["doc_id"], body["item_index"], body["type"]) == (
        "protected_row_echo_ambiguous", started["doc_id"], 0, "TR")
    assert body["protected_item_ids"] == [before[1]["id"]]
    assert snapshot(client, started) == before


def test_the_same_row_named_twice_is_an_invalid_sequence_item(client, started):
    before = snapshot(client, started)
    row = before[0]
    echo = {"item_id": row["id"], "type": row["type"], "label": row["label"]}

    response = patch(client, started, [echo, echo])

    assert response.status_code == 422, response.text
    body = response.json()
    assert (body["error"], body["item_index"]) == ("invalid_sequence_item", 1)
    assert body["detail"] == f"duplicate item_id {row['id']}"
    assert snapshot(client, started) == before


def test_an_echo_of_the_protected_rows_keeps_them_and_gives_the_pending_report_its_new_note(client, started):
    started_row, report = snapshot(client, started)
    echoes = [{"item_id": started_row["id"], "type": "T", "label": started_row["label"]},
              {"item_id": report["id"], "type": "TR", "label": report["label"], "note": "Hand over the logs"},
              {"type": "N", "label": "Look around"}]

    response = patch(client, started, echoes)

    assert response.status_code == 200, response.text
    assert response.json()["protected_count"] == 2
    after = items_of(client, started)
    assert [row["type"] for row in after] == ["T", "TR", "N", "NR"]
    assert after[0]["id"] == started_row["id"] and after[0]["status"] != "pending"
    assert (after[1]["id"], after[1]["note"]) == (report["id"], "Hand over the logs")


# ── plan pour: the plan named by expected_plan ──

@pytest.mark.parametrize("expected,detail", [
    ({"wp_revision_no": 0}, "wp_doc_id is required"),
    ({"wp_doc_id": "PLAN"}, "wp_revision_no is required"),
    ({"wp_doc_id": "PLAN", "wp_revision_no": "last"}, "wp_revision_no must be an integer"),
], ids=["no-plan", "no-revision", "revision-not-a-number"])
def test_a_pour_that_does_not_name_its_plan_and_revision_is_an_invalid_expected_plan(client, decided, plan, expected, detail):
    before = snapshot(client, decided)
    named = {key: (plan["doc_id"] if value == "PLAN" else value) for key, value in expected.items()}

    response = patch(client, decided, [{"type": "N", "label": "Look around"}], expected_plan=named)

    assert response.status_code == 422, response.text
    assert response.json() == {"error": "invalid_expected_plan", "detail": detail}
    assert snapshot(client, decided) == before


def test_a_pour_of_a_plan_that_does_not_exist_is_plan_not_found(client, flow, decided):
    before = snapshot(client, decided)
    missing = f"{flow['group_id']}.9999-WP"

    response = patch(client, decided, [{"type": "N", "label": "Look around"}],
                     expected_plan={"wp_doc_id": missing, "wp_revision_no": 0})

    assert response.status_code == 404, response.text
    assert response.json() == {"error": "plan_not_found", "wp_doc_id": missing}
    assert snapshot(client, decided) == before


def test_a_pour_of_a_plan_that_moved_on_is_wp_changed(client, decided, plan):
    before = snapshot(client, decided)

    response = patch(client, decided, [{"type": "N", "label": "Look around"}],
                     expected_plan={"wp_doc_id": plan["doc_id"], "wp_revision_no": 7})

    assert response.status_code == 409, response.text
    assert response.json() == {"error": "wp_changed", "wp_doc_id": plan["doc_id"], "expected_wp_revision_no": 7,
                               "current_wp_revision_no": 0}
    assert snapshot(client, decided) == before


def test_a_pour_of_a_plan_whose_file_is_not_json_is_plan_unreadable(client, decided, plan):
    flow_workflow_scope.corrupt_plan(plan)
    before = snapshot(client, decided)

    response = patch(client, decided, [{"type": "N", "label": "Look around"}], expected_plan=pour_expected(plan))

    assert response.status_code == 409, response.text
    assert response.json() == {"error": "plan_unreadable", "wp_doc_id": plan["doc_id"]}
    assert snapshot(client, decided) == before


# ── plan pour: the card order ──

def test_appending_a_plan_whose_rows_are_still_pending_is_plan_rows_pending(client, decided, plan):
    from flowgate.flow.workplan.plan import sequence
    from flowgate.flow.workplan.plan import service as wp
    from flowgate.workspace.document.repository import documents

    row = documents.get_by_id(plan["doc_id"])
    body = wp.load_body(wp.plan_path_for_doc(row), project_id=row.get("project_id"), doc_id=row["doc_id"])
    candidates = sequence.build_candidates(doc=row, plan=body, mode="append")
    poured = patch(client, decided, candidates["rows"], expected_plan=pour_expected(plan, mode="append"),
                   expected_workflow_tag=candidates["workflow_tag"])
    assert poured.status_code == 200, poured.text
    before = snapshot(client, decided)

    response = patch(client, decided, [{"type": "N", "label": "Look around"}],
                     expected_plan=pour_expected(plan, mode="append"))

    assert response.status_code == 409, response.text
    body = response.json()
    assert (body["error"], body["wp_doc_id"]) == ("plan_rows_pending", plan["doc_id"])
    assert body["rows"] and {row["type"] for row in body["rows"]} <= {"N", "NR", "T", "TR"}
    assert snapshot(client, decided) == before


@pytest.mark.parametrize("which,code", [
    ("unknown", "started_card_removed"),
    ("other-type", "card_identity_mismatch"),
    ("later", "order_conflicts_started"),
])
def test_a_pour_the_started_cards_forbid_is_refused_with_the_reason(client, flow, admin_user, decided, plan, which, code):
    cards = flow_workflow_scope.plan_cards(plan)
    by_type = {"N": [c for c in cards if c["type"] == "N"], "T": [c for c in cards if c["type"] == "T"]}
    card_id = {"unknown": "T#99", "other-type": by_type["N"][0]["card_id"], "later": by_type["T"][-1]["card_id"]}[which]
    started = start_poured_row(client, flow, admin_user, decided, plan, card_id, source_revision_no=0)
    before = snapshot(client, decided)

    response = patch(client, decided, [{"item_id": started["id"], "type": "T", "label": started["label"]}],
                     expected_plan=pour_expected(plan))

    assert response.status_code == 409, response.text
    body = response.json()
    assert (body["error"], body["wp_doc_id"]) == (code, plan["doc_id"])
    assert any(card["card_id"] == card_id for card in body["cards"])
    assert snapshot(client, decided) == before


def test_a_started_row_of_the_plan_that_serves_no_provable_card_needs_the_acknowledgement(client, flow, admin_user, decided, plan):
    started = start_poured_row(client, flow, admin_user, decided, plan, None)
    before = snapshot(client, decided)

    response = patch(client, decided, [{"item_id": started["id"], "type": "T", "label": started["label"]}],
                     expected_plan=pour_expected(plan))

    assert response.status_code == 409, response.text
    body = response.json()
    assert (body["error"], body["wp_doc_id"], body["acknowledge_code"]) == (
        "legacy_card_unresolved", plan["doc_id"], "legacy_card_unresolved")
    assert started["id"] in [row["item_id"] for row in body["rows"]]
    assert snapshot(client, decided) == before


def test_a_pour_whose_rows_break_the_card_order_is_plan_order_violation_and_writes_nothing(client, decided, plan):
    cards = flow_workflow_scope.plan_cards(plan)
    first, last = cards[0], cards[-1]
    before = snapshot(client, decided)
    rows = [{"type": last["type"], "label": "Last card first", "source_doc_id": plan["doc_id"], "source_revision_no": 0,
             "source_wp_card_id": last["card_id"]},
            {"type": first["type"], "label": "First card last", "source_doc_id": plan["doc_id"], "source_revision_no": 0,
             "source_wp_card_id": first["card_id"]}]

    response = patch(client, decided, rows, expected_plan=pour_expected(plan))

    assert response.status_code == 409, response.text
    body = response.json()
    assert (body["error"], body["wp_doc_id"]) == ("plan_order_violation", plan["doc_id"])
    assert body["detail"]
    assert snapshot(client, decided) == before
