import json

import pytest

from testkit import seed


def item(client, path: str, query: str = ""):
    response = client.get(f"/api/v1/help/items/{path}{query}")
    assert response.status_code == 200, (path, response.text)
    return response.json()


def test_group_list_answers_in_sequence_order(worker_client, flow, document, admin_user):
    # The token document takes its number from the testkit's process-wide counter, so it can be any number:
    # the other documents are numbered after it.
    base = document["seq"]
    last = seed.documents.create_document(flow, admin_user, type_code="R", seq=base + 300)
    first = seed.documents.create_document(flow, admin_user, type_code="D", seq=base + 100)
    middle = seed.documents.create_document(flow, admin_user, type_code="N", seq=base + 200)

    content = item(worker_client, "documents/group_list")["content"]

    ids = [doc["doc_id"] for doc in content["documents"]]
    assert ids == [document["doc_id"], first["doc_id"], middle["doc_id"], last["doc_id"]]
    assert [doc["type"] for doc in content["documents"]][1:] == ["D", "N", "R"]
    assert (content["group_id"], content["total"], content["more_url"]) == (flow["group_id"], 4, None)


def test_group_list_of_a_long_flow_shows_the_newest_and_points_at_the_rest(worker_client, flow, document, admin_user):
    # Numbered after the token document, whose number comes from the testkit's process-wide counter.
    created = [seed.documents.create_document(flow, admin_user, type_code="N", seq=document["seq"] + offset)
               for offset in range(1, 23)]

    content = item(worker_client, "documents/group_list")["content"]

    assert (content["total"], content["limit"], len(content["documents"])) == (23, 20, 20)
    assert content["documents"][-1]["doc_id"] == created[-1]["doc_id"]
    assert f"/list/groups/{flow['group_id']}/documents?before={content['documents'][0]['doc_id']}" in content["more_url"]


def test_document_partial_reads_name_the_bounded_routes(worker_client):
    content = item(worker_client, "documents/partial")["content"]

    for part in ("/meta", "/outline", "/relations", "section_id"):
        assert part in content["request"], part
    assert "include_matches=true" in content["response"] and "next_cursor" in content["response"]


def test_document_access_names_the_body_route_of_the_token_document(worker_client, document):
    content = item(worker_client, "documents/access")["content"]

    assert f"/document/{document['doc_id']}" in content["request"]
    assert "content_state" in content["response"]


def test_attachment_help_says_what_a_copy_request_must_carry(worker_client):
    content = item(worker_client, "attachments/read")["content"]

    assert "/attachments/{name}/copy" in content["request"] and "target_path" in content["request"]
    assert "/attachments/{name}/read" in content["request"]


def test_submit_format_carries_the_identity_of_this_token(worker_client, flow, document, project):
    request = item(worker_client, "submit/format")["content"]["request"]

    assert request["route"].endswith("/inbox")
    assert request["headers"]["Authorization"] == "Bearer <YOUR_TOKEN>"
    assert (request["edit"]["project"], request["edit"]["doc_id"]) == (project["project_id"], document["doc_id"])
    assert (request["new"]["project"], request["new"]["group_name"]) == (project["project_id"], flow["group_id"])
    assert request["review"]["doc_id"] == document["doc_id"]
    assert "commit_message" in request["edit"] and request["encoding"]["fields"] == "body_chars, body_sha256"


def test_changed_files_format_gives_a_heading_and_an_example_for_a_report_token(token_client):
    request = item(token_client("TR"), "submit/changed_files")["content"]["request"]

    assert request["example"].startswith("## ") and "\n\n- " in request["example"]
    assert request["empty_case"].startswith("## ")


def test_changed_files_format_is_not_offered_to_a_token_that_changes_nothing(token_client):
    response = token_client("N").get("/api/v1/help/items/submit/changed_files")

    assert response.status_code in (403, 404), response.text


def test_test_commands_without_registered_commands_is_a_normal_answer(token_client):
    body = item(token_client("TS"), "submit/test_commands")

    response = body["content"]["response"]
    assert not response["original"]
    assert response["host_os"] and response["shell"]
    assert response["engine_recipe_route"].startswith("GET ") and response["engine_recipe_route"].endswith("/test-commands/help")
    assert body["original_fields"] == ["/response/original"]


def test_notices_answer_the_same_lines_to_an_unmanned_chain_token(token_client):
    attended = item(token_client("TS"), "notices")["content"]
    unmanned = item(token_client("TS", continuation_target_seq=9), "notices")["content"]

    assert attended["body"] and unmanned == attended


def test_notices_follow_the_requested_language(token_client):
    client = token_client("TS", continuation_target_seq=9)

    notices = {locale: item(client, "notices", f"?locale={locale}")["content"] for locale in ("ko", "en", "ja")}

    assert all(notices.values()) and len({json.dumps(content) for content in notices.values()}) == 3


@pytest.mark.parametrize("locale", ["ko", "ja", "en"])
@pytest.mark.parametrize("name", ["grep", "diff", "log"])
def test_source_tool_child_is_the_detail_the_tools_route_serves(token_client, locale, name):
    client = token_client("P", scope="new")

    child = item(client, f"source_tools/{name}", f"?locale={locale}")["content"]
    detail = client.get(f"/api/v1/help/tools/{name}?locale={locale}").json()["tool"]

    assert child == detail
    assert child["title"] == name and child["request"]["fields"]


@pytest.mark.parametrize("type_code", ["D", "L", "DB", "P"])
def test_design_template_list_points_at_the_type_being_written(token_client, type_code):
    body = item(token_client(type_code, scope="new"), "design_template")

    assert body["form"] == "children"
    assert body["default_child"] == type_code
    assert [child["name"] for child in body["children"]] == ["D", "P", "L", "DB"]


def test_design_template_child_answers_a_body_from_the_real_templates(token_client):
    client = token_client("P", scope="new")

    content = item(client, "design_template/P")["content"]

    assert content["type_code"] == "P"
    assert content["resolution"] in {"exact", "fallback-ko", "global-exact", "global-fallback-ko", "type-default"}
    assert content["body"].strip() and content["rendered"].startswith(content["heading"])
    assert client.get("/api/v1/help/items/design_template/TR").status_code == 404


@pytest.mark.parametrize("type_code,other", [("N", "TR"), ("TR", "N"), ("TS", "TR")])
def test_authoring_guide_is_the_guide_of_the_type_the_token_writes(token_client, type_code, other):
    client = token_client(type_code)

    listed = item(client, "authoring_guide")
    guide = item(client, f"authoring_guide/{type_code}")

    assert [child["name"] for child in listed["children"]] == [type_code]
    assert guide["child"] == type_code and guide["content"]
    assert client.get(f"/api/v1/help/items/authoring_guide/{other}").status_code == 404


def test_report_guide_points_at_the_changed_files_format_and_no_local_path(token_client, storage_root):
    text = json.dumps(item(token_client("TR"), "authoring_guide/TR"), ensure_ascii=False)

    assert "submit/changed_files" in text
    assert str(storage_root) not in text


def test_doc_type_item_lists_what_the_doc_type_route_lists(token_client):
    client = token_client("P", scope="new")

    types = item(client, "documents/doc_type")["content"]["types"]

    assert types == client.get("/api/v1/help/doc_type").json()
    assert {"R", "D", "P", "TR"} <= {row["type_code"] for row in types}


@pytest.mark.parametrize("locale", ["ko", "ja", "en"])
def test_every_tool_of_the_list_has_its_detail_in_every_language(token_client, locale):
    client = token_client("TR")

    listed = client.get(f"/api/v1/help/tools?locale={locale}").json()["tools"]

    assert len(listed) == 12
    for tool in listed:
        response = client.get(f"/api/v1/help/tools/{tool['name']}?locale={locale}")
        assert response.status_code == 200, (tool["name"], response.text)
        assert response.json()["locale"] == locale
