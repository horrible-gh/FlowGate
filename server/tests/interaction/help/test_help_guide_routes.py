QUESTION_ITEMS = ["question/register", "question/precheck", "question/answers", "question/policy"]


def refusal_of(response, status: int) -> str:
    assert response.status_code == status, response.text
    body = response.json()
    assert (body["ok"], body["http_status"]) == (False, status)
    return body["error_message"]


def test_doc_type_without_token_is_unauthorized(anonymous_client):
    response = anonymous_client.get("/api/v1/help/doc_type")

    assert response.status_code == 401, response.text


def test_doc_type_with_a_token_the_server_does_not_know_is_unauthorized(stranger_client):
    response = stranger_client.get("/api/v1/help/doc_type")

    assert response.status_code == 401, response.text


def test_doc_type_lists_the_active_document_types(worker_client):
    response = worker_client.get("/api/v1/help/doc_type")

    assert response.status_code == 200, response.text
    rows = response.json()
    assert all(set(row) == {"type_code", "name", "series", "description"} for row in rows)
    codes = [row["type_code"] for row in rows]
    assert len(codes) == len(set(codes))
    assert {"R", "D", "M"} <= set(codes)


def test_doc_type_is_the_same_list_for_a_user_session(client, worker_client):
    response = client.get("/api/v1/help/doc_type")

    assert response.status_code == 200, response.text
    assert response.json() == worker_client.get("/api/v1/help/doc_type").json()


def test_question_without_token_is_unauthorized(anonymous_client):
    response = anonymous_client.get("/api/v1/help/question")

    assert response.status_code == 401, response.text


def test_question_with_a_token_the_server_does_not_know_is_unauthorized(stranger_client):
    response = stranger_client.get("/api/v1/help/question")

    assert response.status_code == 401, response.text


def test_question_gives_the_four_question_items_in_one_answer(worker_client, document):
    response = worker_client.get("/api/v1/help/question")

    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["form"], body["requested"], body["returned"], body["unavailable"]) == ("bulk", QUESTION_ITEMS, 4, [])
    assert [(item["name"], item["child"]) for item in body["items"]] == [("question", name.split("/")[1])
                                                                          for name in QUESTION_ITEMS]


def test_question_register_item_names_the_document_of_the_token(worker_client, document):
    response = worker_client.get("/api/v1/help/question")

    register = response.json()["items"][0]["content"]["request"]
    assert response.status_code == 200, response.text
    assert register["route"].startswith("POST ")
    assert register["route"].endswith(f"/api/v1/q/{document['doc_id']}/questions")


def test_question_is_the_same_answer_as_asking_for_its_items(worker_client):
    response = worker_client.get("/api/v1/help/question")
    items = worker_client.get("/api/v1/help?items=" + ",".join(QUESTION_ITEMS))

    assert response.status_code == 200, response.text
    assert items.status_code == 200, items.text
    assert response.json()["items"] == items.json()["items"]
