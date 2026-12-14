import pytest


def refusal_of(response, status: int) -> str:
    assert response.status_code == status, response.text
    body = response.json()
    assert (body["ok"], body["http_status"]) == (False, status)
    return body["error_message"]


def test_item_without_token_is_unauthorized(anonymous_client):
    response = anonymous_client.get("/api/v1/help/items/notices")

    assert response.status_code == 401, response.text


def test_item_with_a_token_the_server_does_not_know_is_unauthorized(stranger_client):
    response = stranger_client.get("/api/v1/help/items/notices")

    assert response.status_code == 401, response.text


def test_item_with_a_body_answers_its_content(worker_client):
    response = worker_client.get("/api/v1/help/items/notices")

    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["ok"], body["name"], body["form"]) == (True, "notices", "content")
    assert body["title"] and body["content"]["body"] and isinstance(body["original_fields"], list)
    assert body["language"]["resolved_locale"] == "ko"


def test_item_with_children_answers_the_child_list(worker_client):
    response = worker_client.get("/api/v1/help/items/documents")

    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["name"], body["form"]) == ("documents", "children")
    assert {"access", "list"} <= {child["name"] for child in body["children"]}
    assert all(child["summary"] for child in body["children"])


def test_child_answers_its_content(worker_client):
    response = worker_client.get("/api/v1/help/items/submit/format")

    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["name"], body["child"], body["form"]) == ("submit", "format", "content")
    assert body["content"]["request"]["route"].startswith("POST ")


def test_every_item_of_the_index_answers_its_direct_call(worker_client):
    index = worker_client.get("/api/v1/help").json()["items"]

    for entry in index:
        response = worker_client.get(f"/api/v1/help/items/{entry['name']}")
        assert response.status_code == 200, (entry["name"], response.text)
        body = response.json()
        if body["form"] == "children":
            assert len(body["children"]) == entry["children_count"], entry["name"]


def test_every_child_of_an_item_answers_its_direct_call(worker_client):
    children = worker_client.get("/api/v1/help/items/submit").json()["children"]

    for child in children:
        response = worker_client.get(f"/api/v1/help/items/submit/{child['name']}")
        assert response.status_code == 200, (child["name"], response.text)
        assert response.json()["child"] == child["name"]


@pytest.mark.parametrize("name", ["nope", "chat_control", "document_access"])
def test_unknown_item_is_not_found(worker_client, name):
    response = worker_client.get(f"/api/v1/help/items/{name}")

    assert refusal_of(response, 404) == f"Unknown help item: {name}"


def test_removed_mention_items_are_not_found(worker_client):
    response = worker_client.get("/api/v1/help/items/mention/chat.read")

    assert refusal_of(response, 404) == "Unknown help item: mention"


# F172-31: "cards" holds cards/test, open to every token; "conversation" stays a chat-only area
@pytest.mark.parametrize("name", ["design_template", "conversation"])
def test_item_the_token_may_not_see_is_forbidden_not_hidden_as_unknown(worker_client, name):
    response = worker_client.get(f"/api/v1/help/items/{name}")

    assert refusal_of(response, 403) == f"Help item '{name}' is not available for this token"


def test_child_of_an_item_the_token_may_not_see_is_forbidden(worker_client):
    response = worker_client.get("/api/v1/help/items/design_template/P")

    assert refusal_of(response, 403) == "Help item 'design_template' is not available for this token"


def test_unknown_child_is_not_found(worker_client):
    response = worker_client.get("/api/v1/help/items/submit/nope")

    assert refusal_of(response, 404) == "Unknown child 'nope' of help item 'submit'"


def test_child_of_an_item_without_children_is_not_found(worker_client):
    response = worker_client.get("/api/v1/help/items/notices/anything")

    assert refusal_of(response, 404) == "Unknown child 'anything' of help item 'notices'"


def test_guide_of_the_type_the_token_works_on_is_answered(worker_client):
    response = worker_client.get("/api/v1/help/items/authoring_guide/N")

    assert response.status_code == 200, response.text
    assert (response.json()["name"], response.json()["child"]) == ("authoring_guide", "N")


def test_guide_of_another_type_is_not_found(worker_client):
    response = worker_client.get("/api/v1/help/items/authoring_guide/TR")

    assert refusal_of(response, 404) == "Unknown child 'TR' of help item 'authoring_guide'"


def test_source_tool_the_token_cannot_call_is_not_a_child(worker_client):
    response = worker_client.get("/api/v1/help/items/source_tools/write")

    assert refusal_of(response, 404) == "Unknown child 'write' of help item 'source_tools'"


@pytest.mark.parametrize(("query", "header", "locale"), [
    (None, None, "ko"), ("en", None, "en"), ("ja", None, "ja"), ("zh", None, "ko"),
    (None, "ja", "ja"), ("en", "ja", "en"), ("fr", "ja", "ko"),
])
def test_item_language_follows_query_then_header_then_korean(worker_client, query, header, locale):
    response = worker_client.get("/api/v1/help/items/notices", params={"locale": query} if query else None,
                                 headers={"x-locale": header} if header else None)

    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["locale"], body["language"]["requested_locale"]) == (locale, locale)
    assert body["language"]["resolved_locale"] in (locale, "ko")


@pytest.mark.parametrize("locale", ["en", "ja"])
def test_child_falls_back_to_korean_only_with_the_fallback_named(worker_client, locale):
    response = worker_client.get(f"/api/v1/help/items/submit/format?locale={locale}")

    assert response.status_code == 200, response.text
    language = response.json()["language"]
    assert language["requested_locale"] == locale
    assert (language["resolved_locale"] == locale) == (not language["fallback_fragments"])


def test_user_session_sees_only_its_own_items(client):
    documents = client.get("/api/v1/help/items/documents")
    doc_type = client.get("/api/v1/help/items/documents/doc_type")
    notices = client.get("/api/v1/help/items/notices")
    nope = client.get("/api/v1/help/items/nope")

    assert documents.status_code == 200, documents.text
    assert [child["name"] for child in documents.json()["children"]] == ["doc_type"]
    assert doc_type.status_code == 200, doc_type.text
    assert doc_type.json()["form"] == "content"
    assert refusal_of(notices, 403) == "Help item 'notices' is not available for this token"
    assert refusal_of(nope, 404) == "Unknown help item: nope"
