import pytest

READ_TOOLS = ["read", "grep", "glob", "stat", "diff", "log", "show", "merge_preview"]


def refusal_of(response, status: int) -> str:
    assert response.status_code == status, response.text
    body = response.json()
    assert (body["ok"], body["http_status"]) == (False, status)
    return body["error_message"]


def test_tools_without_token_is_unauthorized(anonymous_client):
    response = anonymous_client.get("/api/v1/help/tools")

    assert response.status_code == 401, response.text


def test_tools_with_a_token_the_server_does_not_know_is_unauthorized(stranger_client):
    response = stranger_client.get("/api/v1/help/tools")

    assert response.status_code == 401, response.text


def test_tools_of_a_worker_token_are_the_read_tools_with_their_paths(worker_client):
    response = worker_client.get("/api/v1/help/tools")

    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["ok"], body["kind"]) == (True, "read")
    assert [tool["name"] for tool in body["tools"]] == READ_TOOLS
    assert all(tool["path"] == f"/remote/{tool['name']}" and tool["summary"] for tool in body["tools"])
    assert body["detail_url"].endswith("/help/tools/{name}")
    assert {"attachment_list", "attachment_read"} <= set(body["attachments"])


def test_tools_of_a_user_session_are_none(client):
    response = client.get("/api/v1/help/tools")

    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["kind"], body["tools"]) == ("none", [])
    assert body["document_attachments"]["available"] is False


@pytest.mark.parametrize(("locale", "expected"), [("en", "en"), ("ja", "ja"), ("zh", "ko")])
def test_tools_language_follows_the_query(worker_client, locale, expected):
    response = worker_client.get(f"/api/v1/help/tools?locale={locale}")

    assert response.status_code == 200, response.text
    assert response.json()["locale"] == expected


def test_tool_detail_without_token_is_unauthorized(anonymous_client):
    response = anonymous_client.get("/api/v1/help/tools/read")

    assert response.status_code == 401, response.text


def test_tool_detail_with_a_token_the_server_does_not_know_is_unauthorized(stranger_client):
    response = stranger_client.get("/api/v1/help/tools/read")

    assert response.status_code == 401, response.text


def test_tool_detail_gives_the_request_contract(worker_client):
    response = worker_client.get("/api/v1/help/tools/read")

    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["ok"], body["kind"], body["tool"]["title"]) == (True, "read", "read")
    request = body["tool"]["request"]
    assert request["route"].endswith("/remote/{name}") and request["path_parameters"] == {"name": "read"}
    assert "path" in {field["name"] for field in request["fields"]}


def test_every_tool_of_the_list_has_its_detail(worker_client):
    listed = worker_client.get("/api/v1/help/tools").json()["tools"]

    for tool in listed:
        response = worker_client.get(f"/api/v1/help/tools/{tool['name']}")
        assert response.status_code == 200, (tool["name"], response.text)
        assert response.json()["tool"]["title"] == tool["name"]


def test_unknown_tool_is_not_found(worker_client):
    response = worker_client.get("/api/v1/help/tools/nope")

    assert refusal_of(response, 404) == "Unknown tool: nope"


def test_tool_the_token_cannot_call_is_forbidden(worker_client):
    response = worker_client.get("/api/v1/help/tools/write")

    assert refusal_of(response, 403) == "Tool 'write' is not available for this token"


def test_attachment_operation_of_the_token_has_its_detail(worker_client):
    response = worker_client.get("/api/v1/help/tools/attachment_read")

    assert response.status_code == 200, response.text
    assert response.json()["ok"] is True


def test_attachment_operation_the_token_cannot_use_is_forbidden(worker_client):
    response = worker_client.get("/api/v1/help/tools/attachment_copy")

    assert refusal_of(response, 403) == "Tool 'attachment_copy' is not available for this token"


def test_tool_detail_of_a_user_session_is_forbidden(client):
    response = client.get("/api/v1/help/tools/read")

    assert refusal_of(response, 403) == "Tool 'read' is not available for this token"
