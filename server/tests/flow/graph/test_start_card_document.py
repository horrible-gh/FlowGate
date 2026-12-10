"""F172-11: the start card document a one-stage test card's mention points at (``ai_node_starter``)."""
import pytest

from testkit import seed

from flowgate.flow.graph.engine.nodes import ai_node_starter


def test_start_card_document_is_the_requirement_of_the_flow(flow, admin_user):
    requirement = seed.documents.create_document(flow, admin_user, type_code="R", seq=1)
    seed.documents.create_document(flow, admin_user, type_code="TS", seq=2)

    assert ai_node_starter._start_card_document(flow["group_id"]) == requirement["doc_id"]


def test_start_card_document_may_be_a_bug(flow, admin_user):
    bug = seed.documents.create_document(flow, admin_user, type_code="B", seq=1)

    assert ai_node_starter._start_card_document(flow["group_id"]) == bug["doc_id"]


def test_flow_without_a_start_document_has_none(flow, admin_user):
    seed.documents.create_document(flow, admin_user, type_code="N", seq=1)

    assert ai_node_starter._start_card_document(flow["group_id"]) is None


def test_lookup_failure_has_none_and_never_raises(flow, monkeypatch):
    def broken(_doc_id):
        raise RuntimeError("store down")

    monkeypatch.setattr(ai_node_starter.db_documents, "get_by_id", broken)

    assert ai_node_starter._start_card_document(flow["group_id"]) is None
