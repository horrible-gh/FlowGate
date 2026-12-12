"""Workflow sequence items link to the document that is their result (migration 032 and the files after it)."""
import pytest

from testkit.seed import migrations_workflow as workflow_seed


@pytest.fixture
def items(latest_database):
    workflow_seed.seed_empty_items(latest_database)
    return latest_database


def test_items_have_a_result_document_column(latest_database):
    assert "result_doc_id" in latest_database.schema()["tables"]["workflow_sequence_items"]


def test_deleting_the_result_document_clears_the_link_and_keeps_the_item(items):
    first = workflow_seed.RESULT_DOCS[0]
    workflow_seed.link_result(items, 1, first)
    assert workflow_seed.result_of(items, 1) == first

    workflow_seed.delete_document(items, first)

    assert workflow_seed.result_of(items, 1) is None
    assert items.query("SELECT id FROM workflow_sequence_items WHERE id = ?", [1]) != []


def test_a_document_cannot_be_the_result_of_two_items(items):
    first = workflow_seed.RESULT_DOCS[0]
    workflow_seed.link_result(items, 1, first)

    with pytest.raises(items.rejection):
        workflow_seed.link_result(items, 2, first)

    assert workflow_seed.result_of(items, 2) is None


def test_items_without_a_result_may_be_many(items):
    assert [workflow_seed.result_of(items, item_id) for item_id in (1, 2, 3)] == [None, None, None]

    workflow_seed.link_result(items, 2, workflow_seed.RESULT_DOCS[1])

    assert [workflow_seed.result_of(items, item_id) for item_id in (1, 2, 3)] == [None, workflow_seed.RESULT_DOCS[1], None]
