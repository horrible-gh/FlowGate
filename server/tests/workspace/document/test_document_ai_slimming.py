"""An AI token gets the same partial reads as a person, minus the fields that are empty."""
import pytest


BODY = "# Plan\n\nIntro\n\n## Alpha\n\nalpha line\n"
EMPTY = (None, [], {}, "")


@pytest.fixture
def body_document(document, save_body):
    save_body(document, BODY)
    return document


def get(client, document, route, **params):
    response = client.get(f"/api/v1/document/{document['doc_id']}/{route}", params=params)
    assert response.status_code == 200, response.json()
    return response.json()


def test_a_person_keeps_every_field_of_meta_and_an_ai_token_loses_only_the_empty_ones(client, worker_client, body_document):
    person = get(client, body_document, "meta")
    ai = get(worker_client, body_document, "meta")

    for key in ("ai_review", "ai_review_history", "test_run", "test_run_history", "rejection_history"):
        assert key in person, key
    assert set(ai) < set(person)
    assert all(person[key] in EMPTY for key in set(person) - set(ai))
    assert all(ai[key] == person[key] for key in ai)


def test_a_person_keeps_the_empty_pointers_of_a_section_that_an_ai_token_drops(client, worker_client, body_document):
    person = get(client, body_document, "section", section="Alpha")
    ai = get(worker_client, body_document, "section", section="Alpha")

    assert person["next_locator"] is None and person["candidates"] == []
    assert ai["text"] == person["text"] and ai["heading"] == person["heading"]
    assert "candidates" not in ai


def test_an_ai_token_still_gets_an_empty_item_list_for_a_document_without_headings(worker_client, document, save_body):
    save_body(document, "plain text only\n")

    body = get(worker_client, document, "outline")

    assert body["items"] == [] and body["section_total"] == 0 and body["truncated"] is False
