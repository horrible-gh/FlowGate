"""Full-text document search service: body, title and id matches, facets, paging and locators."""
import pytest

from flowgate.workspace.document.core.lookup import content_search
from testkit import seed


@pytest.fixture
def corpus(flow, admin_user, save_body):
    """Body hit, title hit and a document that matches nothing."""
    body_hit = seed.documents.create_document(flow, admin_user, type_code="N", title="Release plan")
    save_body(body_hit, "# Plan\n\nThe zebra crossing is closed.\nzebra again\n")
    title_hit = seed.documents.create_document(flow, admin_user, type_code="T", title="Zebra notes")
    save_body(title_hit, "# Notes\n\nnothing relevant\n")
    miss = seed.documents.create_document(flow, admin_user, type_code="N", title="Budget")
    save_body(miss, "# Budget\n\nnumbers only\n")
    return body_hit, title_hit, miss


def search(flow, query, **kwargs):
    return content_search.search_document_bodies(query, project=flow["project_id"], **kwargs)


def test_search_finds_documents_by_body_and_by_title(flow, corpus):
    body_hit, title_hit, _miss = corpus

    items, total = search(flow, "zebra")

    assert total == 2
    by_id = {item["doc_id"]: item for item in items}
    assert by_id[body_hit["doc_id"]]["matched_in"] == "body" and "zebra" in by_id[body_hit["doc_id"]]["snippet"]
    assert by_id[title_hit["doc_id"]]["matched_in"] == "title"


def test_search_matches_by_document_id(flow, corpus):
    _body_hit, _title_hit, miss = corpus

    items, total = search(flow, miss["doc_id"])

    assert total == 1 and items[0]["matched_in"] == "doc_id"


def test_search_is_case_insensitive(flow, corpus):
    assert search(flow, "ZEBRA")[1] == 2


@pytest.mark.parametrize("query", ["", "   ", "absent-term", "%", "_"])
def test_search_without_a_match_is_empty(flow, corpus, query):
    assert search(flow, query) == ([], 0)


def test_search_body_matches_carry_a_locator_per_hit(flow, corpus):
    body_hit = corpus[0]

    items, _total = search(flow, "zebra")
    item = next(i for i in items if i["doc_id"] == body_hit["doc_id"])

    assert item["match_total"] == 2 and len(item["matches"]) == 2
    assert all(match["locator"]["doc_id"] == body_hit["doc_id"] for match in item["matches"])


def test_search_hits_per_document_are_capped(flow, corpus):
    items, _total = search(flow, "zebra", hits_per_doc=1)
    item = next(i for i in items if i["matched_in"] == "body")

    assert item["match_total"] == 2 and len(item["matches"]) == 1


def test_search_without_matches_leaves_those_keys_out(flow, corpus):
    items, _total = search(flow, "zebra", include_matches=False)

    assert items and all("matches" not in item and "match_total" not in item for item in items)


def test_search_filters_by_type_and_status(flow, corpus):
    assert [i["type"] for i in search(flow, "zebra", doc_type="T")[0]] == ["T"]
    assert search(flow, "zebra", status="approved") == ([], 0)


def test_search_filters_by_document_and_group(flow, corpus, admin_user):
    body_hit = corpus[0]
    other = seed.flows.create_flow({"project_id": flow["project_id"]})
    stray = seed.documents.create_document(other, admin_user, type_code="N", title="Zebra elsewhere")

    assert [i["doc_id"] for i in search(flow, "zebra", doc_id=body_hit["doc_id"])[0]] == [body_hit["doc_id"]]
    assert [i["doc_id"] for i in search(flow, "zebra", group_id=other["group_id"])[0]] == [stray["doc_id"]]


def test_search_is_limited_to_the_given_projects(flow, corpus, admin_user):
    foreign = seed.projects.create_project(admin_user)

    assert content_search.search_document_bodies("zebra", project=foreign["project_id"]) == ([], 0)
    assert content_search.search_document_bodies("zebra", allowed_projects=[foreign["project_id"]]) == ([], 0)
    assert content_search.search_document_bodies("zebra", allowed_projects=[flow["project_id"]])[1] == 2


def test_search_pages_over_the_total(flow, corpus):
    first, total = search(flow, "zebra", limit=1)
    second, _ = search(flow, "zebra", limit=1, offset=1)
    beyond, _ = search(flow, "zebra", limit=1, offset=5)

    assert total == 2 and len(first) == 1 and len(second) == 1 and beyond == []
    assert first[0]["doc_id"] != second[0]["doc_id"]




def test_search_with_no_context_lines_leaves_the_neighbours_empty_but_keeps_the_hit_line(flow, corpus):
    items, _total = search(flow, "zebra", context_lines=0)
    item = next(i for i in items if i["doc_id"] == corpus[0]["doc_id"])

    match = item["matches"][0]
    assert match["before"] == [] and match["after"] == [] and "zebra" in match["text"]


def test_search_does_not_invent_a_place_for_a_title_only_match(flow, corpus):
    items, _total = search(flow, "zebra")
    item = next(i for i in items if i["doc_id"] == corpus[1]["doc_id"])

    assert item["matched_in"] == "title" and item["matches"] == [] and item["match_total"] == 0
