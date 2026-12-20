"""TS/TSR may no longer change source (only TR may), yet an older TS/TSR keeps its work-scope records: the detail card,
the stored verdict through an edit and the paths it reported for the group. A TS/TSR created now is marked read-only."""
import json

import pytest

import flowgate.infra.db  # noqa: F401  (loads the packages in the app's order; scope alone hits a circular import)
from flowgate.delivery.report.commit import scope

SECTION = "# Report\n\n## Changed Files\n\n- server/app.py\n"
MARKED = json.dumps({"source_access": "read"})
STORED = {"verdict": "pass", "reported": {"count": 1, "items": ["server/app.py"]}}


@pytest.mark.parametrize("type_code", ["TS", "TSR"])
def test_an_older_test_card_without_a_section_keeps_its_unevaluated_card(type_code):
    verdict = scope.unevaluated_verdict(type_code, "# Report\n", None)

    assert verdict["evaluated"] is False and verdict["scope_reason"] == "not_evaluated_no_section"
    assert verdict["reported"] == {"count": 0, "items": []}


def test_an_older_test_card_with_a_section_shows_its_declared_paths():
    verdict = scope.unevaluated_verdict("TS", SECTION, json.dumps({"graph_card": {"slot": "scenario"}}))

    assert verdict["scope_reason"] == "not_evaluated" and verdict["reported"]["items"] == ["server/app.py"]


@pytest.mark.parametrize("meta", [MARKED, {"source_access": "read"}], ids=["text", "dict"])
@pytest.mark.parametrize("type_code", ["TS", "TSR"])
def test_a_read_only_test_card_draws_no_card(type_code, meta):
    assert scope.unevaluated_verdict(type_code, SECTION, meta) is None


def test_the_marker_never_hides_a_source_writing_report():
    assert scope.unevaluated_verdict("TR", None, MARKED)["scope_reason"] == "not_evaluated_no_section"


@pytest.mark.parametrize("type_code, marked", [
    ("TS", True), ("TSR", True), ("ts", True), ("TR", False), ("N", False), (None, False),
])
def test_only_the_test_card_types_are_stamped_read_only(type_code, marked):
    stamped = scope.stamp_read_only_source(type_code, None)

    assert scope.is_read_only_source(stamped) is marked
    assert (stamped is None) is (not marked)


def test_stamping_keeps_the_meta_already_there_and_leaves_unreadable_meta_alone():
    stamped = scope.stamp_read_only_source("TS", json.dumps({"graph_card": {"slot": "scenario"}}))

    assert json.loads(stamped) == {"graph_card": {"slot": "scenario"}, "source_access": "read"}
    assert scope.stamp_read_only_source("TS", "{not json") == "{not json"


@pytest.mark.parametrize("type_code", ["TS", "TSR"])
def test_editing_an_older_test_card_keeps_its_stored_verdict(type_code):
    from flowgate.flow.card.document_edit.rules.type_rules import MarkdownRule

    doc = {"doc_id": f"p.m.0001.0001-{type_code}", "type_code": type_code, "meta": json.dumps({"tr_scope": STORED})}

    built = MarkdownRule().validate_and_build(SECTION, doc, None)

    assert json.loads(built.row_updates["meta"])["tr_scope"] == STORED


def test_paths_an_older_test_card_reported_stay_declared_for_the_group(flow, admin_user, storage_root):
    from testkit.seed import flow_workflow

    flow_workflow.report_changes(flow, admin_user, ["older-ts.txt"], type_code="TS")

    assert "older-ts.txt" in scope.group_declared_paths(flow["group_id"])


def test_document_detail_tells_an_older_test_card_from_a_read_only_one(client, flow, admin_user, storage_root):
    from flowgate.workspace.document.repository import documents
    from testkit.seed import flow_workflow

    created_now = flow_workflow.filed_document(flow, admin_user, type_code="TS")
    older = flow_workflow.filed_document(flow, admin_user, type_code="TS")
    documents.update(older["doc_id"], {"meta": None})

    assert scope.is_read_only_source(documents.get_by_id(created_now["doc_id"])["meta"]) is True
    assert "tr_scope" not in client.get(f"/api/v1/documents/{created_now['doc_id']}").json()
    card = client.get(f"/api/v1/documents/{older['doc_id']}").json()["tr_scope"]
    assert card["evaluated"] is False and card["scope_reason"] == "not_evaluated_no_section"
