"""The boot-time rejection_id backfill: legacy rejection history items get an id and empty answer fields.

It replaces a SQLite-only JSON migration, runs on every boot, and must be a no-op once done.
"""
import pytest

from flowgate.flow.workflow.pipeline.rejection_identity import legacy_rejection_id
from flowgate.infra.db.backfills.rejection_id_backfill import run_rejection_id_backfill
from testkit import seed
from testkit.seed import migrations as migration_seed

FIRST = "2026-06-10T12:34:56+09:00"
SECOND = "2026-06-11T01:02:03+09:00"
RESPONSE_FIELDS = ("ai_response", "responded_at", "response_recorded_by", "response_revision_no")


@pytest.fixture
def make_document(store):
    """Creates documents of one Flow; every call returns a new document."""
    owner = seed.users.create_admin()
    flow = seed.flows.create_flow(seed.projects.create_project(owner))
    return lambda: seed.documents.create_document(flow, owner)


def backfill(store) -> int:
    return run_rejection_id_backfill(migration_seed.store_backend(store))


def test_items_without_an_id_get_a_legacy_id_from_their_array_position(store, make_document):
    document = make_document()
    migration_seed.set_rejection_history(store, document["doc_id"], [
        {"reason": "a", "rejected_at": FIRST}, {"reason": "b", "rejected_at": SECOND}])

    assert backfill(store) == 1

    history = migration_seed.rejection_history(store, document["doc_id"])
    assert [item["rejection_id"] for item in history] == [
        legacy_rejection_id(FIRST, 0), legacy_rejection_id(SECOND, 1)]
    assert history[0]["rejection_id"] == "rej_legacy_20260610123456_0"


def test_items_get_empty_answer_fields_and_keep_their_other_keys(store, make_document):
    document = make_document()
    migration_seed.set_rejection_history(
        store, document["doc_id"], [{"reason": "a", "rejected_at": FIRST, "custom": "kept"}])

    backfill(store)

    item = migration_seed.rejection_history(store, document["doc_id"])[0]
    assert {field: item[field] for field in RESPONSE_FIELDS} == dict.fromkeys(RESPONSE_FIELDS)
    assert (item["reason"], item["custom"]) == ("a", "kept")


def test_second_run_changes_nothing(store, make_document):
    document = make_document()
    migration_seed.set_rejection_history(store, document["doc_id"], [{"reason": "a", "rejected_at": FIRST}])
    backfill(store)
    done = migration_seed.rejection_history(store, document["doc_id"])

    assert backfill(store) == 0
    assert migration_seed.rejection_history(store, document["doc_id"]) == done


def test_complete_items_keep_their_id_and_their_answer(store, make_document):
    document = make_document()
    history = [{"rejection_id": "rej_keep", "reason": "a", "rejected_at": FIRST, "ai_response": "answered",
                "responded_at": SECOND, "response_recorded_by": "u1", "response_revision_no": 2}]
    migration_seed.set_rejection_history(store, document["doc_id"], history)

    assert backfill(store) == 0
    assert migration_seed.rejection_history(store, document["doc_id"]) == history


def test_only_documents_that_needed_a_change_are_counted(store, make_document):
    complete, incomplete = make_document(), make_document()
    migration_seed.set_rejection_history(store, complete["doc_id"], [
        {"rejection_id": "rej_keep", "rejected_at": FIRST, **dict.fromkeys(RESPONSE_FIELDS)}])
    migration_seed.set_rejection_history(store, incomplete["doc_id"], [{"rejected_at": SECOND}])

    assert backfill(store) == 1


@pytest.mark.parametrize("raw", ["[]", "{not json", '{"a": 1}', '["text"]'],
                         ids=["empty-array", "invalid-json", "not-an-array", "no-object-items"])
def test_histories_with_nothing_to_fill_are_skipped(store, make_document, raw):
    document = make_document()
    migration_seed.set_rejection_history(store, document["doc_id"], raw)

    assert backfill(store) == 0


def test_items_that_are_not_objects_stay_and_still_count_for_the_position(store, make_document):
    document = make_document()
    migration_seed.set_rejection_history(store, document["doc_id"], ["note", {"rejected_at": FIRST}])

    assert backfill(store) == 1

    history = migration_seed.rejection_history(store, document["doc_id"])
    assert history[0] == "note"
    assert history[1]["rejection_id"] == legacy_rejection_id(FIRST, 1)


def test_item_without_a_timestamp_gets_a_zero_filled_id(store, make_document):
    document = make_document()
    migration_seed.set_rejection_history(store, document["doc_id"], [{"reason": "a"}])

    backfill(store)

    assert migration_seed.rejection_history(store, document["doc_id"])[0]["rejection_id"] == (
        "rej_legacy_00000000000000_0")
