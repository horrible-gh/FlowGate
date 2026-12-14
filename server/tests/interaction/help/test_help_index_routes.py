import pytest

EXPECTED_ITEMS = {"notices", "documents", "attachments", "question", "submit"}
ALL_ITEMS = ["notices", "documents", "attachments", "source_tools", "question", "submit", "authoring_guide"]


def refusal_of(response, status: int) -> dict:
    """The refusal body of a help route: ``ok`` false, the status twice and the help URL to look at."""
    assert response.status_code == status, response.text
    body = response.json()
    assert body["ok"] is False
    assert body["http_status"] == status
    assert body["help_url"].endswith("/api/v1/help")
    return body


def test_index_without_token_is_the_endpoint_catalog(anonymous_client):
    response = anonymous_client.get("/api/v1/help")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["form"] == "endpoints"
    assert body["base_url"].endswith("/api/v1")
    paths = {(entry["method"], entry["path"]) for entry in body["endpoints"]}
    assert {("GET", "/help/items/{name}"), ("GET", "/help/items/{name}/{child}"), ("GET", "/help/tools"),
            ("GET", "/help/doc_type"), ("GET", "/help/question"), ("POST", "/inbox")} <= paths
    assert body["error_format"]["ok"] is False


def test_bulk_request_without_token_is_unauthorized(anonymous_client):
    response = anonymous_client.get("/api/v1/help?items=notices")

    assert refusal_of(response, 401)["error_message"] == "Authorization header is required"


def test_detail_request_without_token_is_unauthorized(anonymous_client):
    response = anonymous_client.get("/api/v1/help?detail=true")

    assert refusal_of(response, 401)["error_message"] == "Authorization header is required"


def test_index_with_a_token_the_server_does_not_know_is_unauthorized(stranger_client):
    response = stranger_client.get("/api/v1/help")

    assert refusal_of(response, 401)["error_message"] == "Token is invalid"


def test_worker_index_lists_the_items_of_the_token(worker_client):
    response = worker_client.get("/api/v1/help")

    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["ok"], body["form"], body["locale"]) == (True, "index", "ko")
    assert "{name}" in body["item_url"] and "{child}" in body["child_url"]
    assert "{name1}" in body["bulk_url"] and body["detail_url"].endswith("/help?detail=true")
    assert [set(item) for item in body["items"]] == [{"name", "summary", "children_count"}] * len(body["items"])
    assert EXPECTED_ITEMS <= {item["name"] for item in body["items"]}
    assert body["items"][0] == {"name": "notices", "summary": body["items"][0]["summary"], "children_count": 0}
    assert "context" not in body and "hidden" not in body


def test_worker_index_leaves_out_the_items_the_token_may_not_see(worker_client):
    response = worker_client.get("/api/v1/help")

    names = {item["name"] for item in response.json()["items"]}
    assert response.status_code == 200, response.text
    assert not names & {"design_template", "chat_control"}
    # F172-31: the cards area holds only cards/test (open to every token) for a worker token
    assert [c["name"] for c in worker_client.get("/api/v1/help/items/cards").json()["children"]] == ["test"]


def test_user_session_index_carries_its_context_and_the_hidden_items(client):
    response = client.get("/api/v1/help")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["form"] == "index"
    assert {"document_access", "doc_type"} <= {item["name"] for item in body["items"]}
    assert body["context"]["reason"] == "user_session" and body["context"]["tool_kind"] == "none"
    assert {"name": "notices", "reason": "user_session"} in body["hidden"]


def test_bulk_returns_the_requested_items_in_the_order_asked(worker_client):
    response = worker_client.get("/api/v1/help?items=submit,notices")

    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["form"], body["requested"], body["returned"], body["unavailable"]) == (
        "bulk", ["submit", "notices"], 2, [])
    assert [(item["name"], item["form"]) for item in body["items"]] == [("submit", "children"), ("notices", "content")]


def test_bulk_drops_blanks_and_repeated_names(worker_client):
    response = worker_client.get("/api/v1/help?items=notices,%20notices,%20submit")

    assert response.status_code == 200, response.text
    assert response.json()["requested"] == ["notices", "submit"]


def test_bulk_names_the_unknown_item_and_still_answers_the_rest(worker_client):
    response = worker_client.get("/api/v1/help?items=notices,nope")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["returned"] == 1
    assert body["unavailable"] == [{"name": "nope", "http_status": 404, "reason": "unknown_item"}]


def test_bulk_names_the_hidden_item_as_forbidden_and_still_answers_the_rest(worker_client):
    response = worker_client.get("/api/v1/help?items=notices,design_template")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["returned"] == 1
    assert body["unavailable"] == [{"name": "design_template", "http_status": 403, "reason": "not_design_type"}]


def test_bulk_of_only_unknown_items_is_not_found(worker_client):
    response = worker_client.get("/api/v1/help?items=nope,none")

    body = refusal_of(response, 404)
    assert body["error_message"] == "None of the requested help items exist"
    assert [entry["name"] for entry in body["unavailable"]] == ["nope", "none"]


def test_bulk_of_items_the_token_may_not_see_is_forbidden(worker_client):
    response = worker_client.get("/api/v1/help?items=design_template,nope")

    body = refusal_of(response, 403)
    assert body["error_message"] == "None of the requested help items are available for this token"
    assert {entry["http_status"] for entry in body["unavailable"]} == {403, 404}


@pytest.mark.parametrize("items", ["", ",,", ",".join(ALL_ITEMS + ["a1", "a2", "a3", "a4"])],
                         ids=["empty", "only-separators", "more-than-ten"])
def test_bulk_with_a_bad_item_list_is_refused(worker_client, items):
    response = worker_client.get(f"/api/v1/help?items={items}")

    assert "error_message" in refusal_of(response, 422)


def test_detail_returns_every_item_of_the_index_in_one_answer(worker_client):
    index = worker_client.get("/api/v1/help").json()["items"]

    response = worker_client.get("/api/v1/help?detail=true")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["form"] == "bulk"
    assert body["requested"] == [item["name"] for item in index]
    assert [item["name"] for item in body["items"]] == body["requested"]
    assert body["unavailable"] == []


def test_detail_other_than_true_is_the_plain_index(worker_client):
    response = worker_client.get("/api/v1/help?detail=yes")

    assert response.status_code == 200, response.text
    assert response.json()["form"] == "index"


def test_items_win_over_detail(worker_client):
    response = worker_client.get("/api/v1/help?items=notices&detail=true")

    assert response.status_code == 200, response.text
    assert response.json()["requested"] == ["notices"]


@pytest.mark.parametrize(("query", "header", "locale"), [
    (None, None, "ko"), ("en", None, "en"), ("ja", None, "ja"), ("zh", None, "ko"),
    (None, "en", "en"), ("ja", "en", "ja"), ("zh", "en", "ko"), (None, "zh", "ko"),
])
def test_index_language_follows_query_then_header_then_korean(worker_client, query, header, locale):
    response = worker_client.get("/api/v1/help", params={"locale": query} if query else None,
                                 headers={"x-locale": header} if header else None)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["locale"] == locale
    assert body["language"]["requested_locale"] == locale
    assert body["language"]["resolved_locale"] in (locale, "ko")
