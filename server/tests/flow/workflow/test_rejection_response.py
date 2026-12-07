"""The answer to a rejection (``record_rejection_response`` of ``pipeline/service``) and the row-id rules that target it: the
answer lands on one history item, never adds an item, and an explicit ``review_id`` or ``rejection_id`` that names nothing records
nothing."""
import pytest

from flowgate.flow.workflow.pipeline import service
from flowgate.flow.workflow.pipeline.rejection_identity import new_rejection_id
from testkit.seed import flow_workflow
from testkit.seed import flow_workflow_history as history


def item(reason, **fields):
    return {"rejection_id": new_rejection_id(), "reason": reason, "rejected_at": "2026-05-01T00:00:00Z", "rejected_by": "u1",
            "ai_response": None, "responded_at": None, "response_recorded_by": None, "response_revision_no": None, **fields}


@pytest.fixture
def rejected(flow, admin_user):
    """A rejected document; ``rejected(items)`` stores ``items`` as its history and returns the document."""
    document = flow_workflow.filed_document(flow, admin_user, doc_review_status="pending_review")
    return lambda items: (history.store_history(document, items), document)[1]


def answer(document, text="done", **target):
    return service.record_rejection_response(doc_id=document["doc_id"], response_text=text, recorded_by="worker", revision_no=3,
                                             **target)


def responses(document):
    return [entry["ai_response"] for entry in history.history_of(document)]


# ── what an answer is ──

def test_an_answer_fills_the_latest_item_and_adds_none(rejected):
    document = rejected([item("one"), item("two")])

    result = answer(document, "  fixed both  ")

    items = history.history_of(document)
    assert len(items) == 2 and responses(document) == [None, "fixed both"]
    assert result == items[1]
    assert (items[1]["response_recorded_by"], items[1]["response_revision_no"]) == ("worker", 3) and items[1]["responded_at"]


def test_answering_twice_overwrites_the_same_item(rejected):
    document = rejected([item("one")])
    answer(document, "first try")

    answer(document, "second try")

    assert responses(document) == ["second try"] and len(history.history_of(document)) == 1


@pytest.mark.parametrize("text", [None, "", "   \n"])
def test_a_blank_answer_records_nothing(rejected, text):
    document = rejected([item("one")])

    assert answer(document, text) is None
    assert responses(document) == [None]


def test_an_answer_longer_than_the_limit_is_cut_to_it(rejected):
    document = rejected([item("one")])

    answer(document, "x" * (service.AI_RESPONSE_MAX_LEN + 500))

    assert responses(document) == ["x" * service.AI_RESPONSE_MAX_LEN]


def test_a_document_without_history_or_unknown_records_nothing(flow, admin_user, unknown_doc_id):
    plain = flow_workflow.filed_document(flow, admin_user)

    assert answer(plain) is None
    assert service.record_rejection_response(doc_id=unknown_doc_id, response_text="x", recorded_by="w", revision_no=1) is None


def test_the_provider_evidence_of_the_answering_run_is_stored_on_the_item(rejected):
    document = rejected([item("one")])

    answer(document, response_ai_run_id="run-1", response_actual_provider_id="aip_1", response_actual_provider_name="Provider One")

    stored = history.history_of(document)[0]
    assert (stored["response_ai_run_id"], stored["response_actual_provider_id"], stored["response_actual_provider_name"]) == (
        "run-1", "aip_1", "Provider One")


# ── which item: review_id ──

def test_a_review_id_picks_its_own_item_not_the_last_one(rejected):
    document = rejected([item("row 101", review_id=101), item("by a person")])

    answer(document, review_id=101)

    assert responses(document) == ["done", None]


def test_a_review_id_is_the_same_as_its_string_form(rejected):
    document = rejected([item("row 244", review_id=244)])

    assert answer(document, review_id="244") is not None
    assert responses(document) == ["done"]


def test_of_two_items_with_one_review_id_the_first_collects_the_answer(rejected):
    document = rejected([item("first", review_id=7), item("second", review_id=7)])

    answer(document, review_id=7)

    assert responses(document) == ["done", None]


def test_a_review_id_that_names_no_item_records_nothing(rejected):
    document = rejected([item("row 7", review_id=7), item("no row")])

    assert answer(document, review_id=999) is None
    assert responses(document) == [None, None]


@pytest.mark.parametrize("claim", [True, "", "   ", "abc", 0, -4, 3.5, [1], service.UNIDENTIFIABLE_REVIEW_ID])
def test_a_review_id_that_cannot_name_a_row_records_nothing_and_does_not_fall_back_to_the_latest(rejected, claim):
    document = rejected([item("row 7", review_id=7), item("latest")])

    assert answer(document, review_id=claim) is None
    assert responses(document) == [None, None]


def test_no_review_id_at_all_answers_the_latest_item(rejected):
    document = rejected([item("row 5", review_id=5), item("no row")])

    answer(document)

    assert responses(document) == [None, "done"]


def test_a_stored_review_id_that_cannot_be_one_is_never_matched(rejected):
    document = rejected([item("bad", review_id="abc"), item("blank", review_id=" "), item("bool", review_id=True)])

    assert answer(document, review_id="abc") is None
    assert answer(document, review_id=True) is None
    assert responses(document) == [None, None, None]


# ── which item: rejection_id ──

def test_a_rejection_id_picks_its_item_whatever_the_order(rejected):
    first, second = item("auto", review_id=11), item("manual")
    document = rejected([first, second])

    answer(document, rejection_id=first["rejection_id"])

    assert responses(document) == ["done", None]


def test_a_rejection_id_outranks_a_review_id_that_points_elsewhere(rejected):
    first, second = item("row 11", review_id=11), item("row 12", review_id=12)
    document = rejected([first, second])

    answer(document, rejection_id=second["rejection_id"], review_id=11)

    assert responses(document) == [None, "done"]


def test_an_unknown_rejection_id_leaves_the_history_untouched(rejected):
    document = rejected([item("one")])
    before = history.history_of(document)

    assert answer(document, rejection_id="rej_unknown") is None
    assert history.history_of(document) == before


def test_answering_the_same_rejection_id_again_overwrites_its_item_only(rejected):
    first, second = item("one"), item("two")
    document = rejected([first, second])
    answer(document, "old", rejection_id=first["rejection_id"])

    answer(document, "new", rejection_id=first["rejection_id"])

    assert responses(document) == ["new", None]


def test_a_history_that_is_not_a_list_of_items_records_nothing(flow, admin_user):
    from flowgate.workspace.document.repository import documents

    document = flow_workflow.filed_document(flow, admin_user)
    documents.update(document["doc_id"], {"rejection_history": "{not json"})

    assert answer(document) is None
    assert flow_workflow.stored_document(document["doc_id"])["rejection_history"] == "{not json"


# ── the row-id rules ──

@pytest.mark.parametrize("value,expected", [
    (1, True), (244, True), ("244", True), (" 244 ", True), (0, False), (-3, False), (True, False), (False, False),
    ("", False), ("   ", False), ("abc", False), ("12a", False), (3.5, False), (None, False), ([1], False),
    ("²", False), ("9" * 5000, False)])
def test_only_a_positive_whole_number_can_be_a_review_row_id(value, expected):
    assert service.is_review_row_id(value) is expected


@pytest.mark.parametrize("value,key", [(244, "244"), ("244", "244"), (" 244 ", "244"), (0, ""), (True, ""), ("abc", ""),
                                       (None, ""), (service.UNIDENTIFIABLE_REVIEW_ID, "")])
def test_a_review_row_id_and_its_json_round_trip_make_one_key_and_the_rest_make_none(value, key):
    assert service.rejection_review_key(value) == key


def test_a_new_rejection_id_is_unique_and_prefixed():
    ids = {new_rejection_id() for _ in range(300)}

    assert len(ids) == 300 and all(value.startswith("rej_") and len(value) == len("rej_") + 16 for value in ids)


@pytest.mark.parametrize("raw,expected", [(None, []), ("", []), ("{bad", []), ('{"a": 1}', []), ('[{"a": 1}, 3, "x"]', [{"a": 1}]),
                                          ([{"a": 1}, 5], [{"a": 1}])])
def test_a_history_column_that_is_not_clean_is_cut_down_to_its_items(raw, expected):
    assert service.parse_rejection_history(raw) == expected
