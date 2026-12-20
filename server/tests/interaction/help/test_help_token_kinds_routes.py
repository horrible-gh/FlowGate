import pytest

from testkit import seed
from testkit.seed import help as help_seed

CHAT_LEAVES = ("cards/place", "cards/run", "cards/roles", "cards/questions", "conversation/recovery",
               "conversation/turn", "documents/edit", "documents/edit_by_id")


def names_of(client, query: str = "") -> list:
    response = client.get("/api/v1/help" + query)
    assert response.status_code == 200, response.text
    return [item["name"] for item in response.json()["items"]]


def counts_of(client) -> dict:
    return {item["name"]: item["children_count"] for item in client.get("/api/v1/help").json()["items"]}


def children_of(client, name: str) -> set:
    response = client.get(f"/api/v1/help/items/{name}")
    assert response.status_code == 200, response.text
    return {child["name"] for child in response.json()["children"]}


def test_design_token_index_lists_the_template_and_hides_the_task_items(token_client):
    client = token_client("P", scope="new")

    body = client.get("/api/v1/help").json()

    assert [item["name"] for item in body["items"]] == [
        "notices", "documents", "attachments", "source_tools", "cards", "question", "submit", "design_template"]
    assert "hidden" not in body and "context" not in body
    assert body["item_url"].endswith("/help/items/{name}")
    assert client.get("/api/v1/help/items/authoring_guide").status_code == 403


def test_index_children_count_counts_only_the_tools_this_token_may_call(token_client):
    reading = counts_of(token_client("P", scope="new"))
    writing = counts_of(token_client("TR"))

    assert (reading["source_tools"], reading["design_template"], reading["notices"]) == (8, 4, 0)
    assert writing["source_tools"] == 12


def test_report_token_opens_the_write_tools_and_the_report_format(token_client):
    client = token_client("TR")

    assert "authoring_guide" in names_of(client)
    assert {"changed_files", "self_check"} <= children_of(client, "submit")
    assert {"write", "patch", "move", "remove"} <= children_of(client, "source_tools")
    assert client.get("/api/v1/help/items/submit/test_commands").status_code == 404


def test_test_spec_token_shows_the_verified_commands_and_no_self_check(token_client):
    client = token_client("TS")

    submit = children_of(client, "submit")
    assert "test_commands" in submit and "changed_files" not in submit
    assert not {"write", "patch", "move", "remove"} & children_of(client, "source_tools")
    assert client.get("/api/v1/help/items/submit/self_check").status_code == 404


@pytest.mark.parametrize("type_code", ["D", "P", "TR"])
def test_review_token_reads_the_source_and_submits_a_verdict(token_client, type_code):
    client = token_client(type_code, scope="review")

    submit = client.get("/api/v1/help/items/submit/format").json()["content"]
    assert submit["request"]["review"]["verdict"] == "pass | issues | hold"
    assert children_of(client, "source_tools") == {"read", "grep", "glob", "stat", "diff", "log", "show", "merge_preview"}
    assert client.get("/api/v1/help/items/source_tools/write").status_code == 404
    assert client.get("/api/v1/help/items/design_template").status_code == 403


def test_review_submit_format_follows_the_requested_language(token_client):
    client = token_client("D", scope="review")

    bodies = {locale: client.get(f"/api/v1/help/items/submit/format?locale={locale}").json()
              for locale in ("ko", "ja", "en")}

    assert {locale: body["locale"] for locale, body in bodies.items()} == {"ko": "ko", "ja": "ja", "en": "en"}
    assert len({body["content"]["title"] for body in bodies.values()}) == 3


@pytest.mark.parametrize("locale", ["ko", "ja", "en"])
def test_review_submit_format_tells_the_receipt_two_step(token_client, locale):
    """F192-23: a reviewer that read every help item still posted its verdict without a receipt."""
    client = token_client("TR", scope="review")

    content = client.get(f"/api/v1/help/items/submit/format?locale={locale}").json()["content"]

    two_step = content["request"]["review_receipt"]
    assert "`dry_run: true`" in two_step and "`receipt`" in two_step and "receipt_missing" in two_step
    assert "`receipt`" in content["response"]
    for reason in ("receipt_missing", "receipt_expired", "receipt_payload_mismatch", "receipt_used",
                   "review_round_already_registered"):
        assert reason in content["errors"], reason


def test_project_with_local_source_has_no_source_tools_item(api_client, admin_user, project):
    help_seed.local_source(project)
    other = seed.flows.create_flow(project)
    client = api_client(token=help_seed.document_token(other, admin_user, "TR"))

    assert "source_tools" not in names_of(client)
    assert client.get("/api/v1/help/items/source_tools").status_code == 403
    assert client.get("/api/v1/help/items/submit/changed_files").status_code == 200
    tools = client.get("/api/v1/help/tools").json()
    assert (tools["kind"], tools["reason"], tools["tools"]) == ("none", "source_mode_local", [])


def test_step_that_touches_no_source_hides_the_tools_for_its_own_reason(token_client):
    client = token_client("N", scope="test_run")

    assert "source_tools" not in names_of(client)
    assert client.get("/api/v1/help/items/source_tools").status_code == 403
    tools = client.get("/api/v1/help/tools").json()
    assert (tools["kind"], tools["reason"]) == ("none", "token_scope_none")


def test_token_language_is_used_when_the_request_names_none(token_client):
    client = token_client("P", scope="new", continuation_locale="ja")

    assert client.get("/api/v1/help").json()["locale"] == "ja"
    assert client.get("/api/v1/help?locale=en").json()["locale"] == "en"


def test_item_names_never_translate(token_client):
    client = token_client("TR")

    listed = {locale: names_of(client, f"?locale={locale}") for locale in ("ko", "ja", "en")}

    assert listed["ja"] == listed["ko"] == listed["en"]
    assert listed["ko"][:2] == ["notices", "documents"]


@pytest.mark.parametrize("type_code", ["N", "TR", "TS", "P"])
def test_every_listed_item_answers_and_no_chat_leaf_opens(token_client, type_code):
    client = token_client(type_code, scope="new" if type_code == "P" else "edit")

    for name in names_of(client):
        response = client.get(f"/api/v1/help/items/{name}")
        assert response.status_code == 200, (name, response.text)
        for child in response.json().get("children", []):
            assert client.get(f"/api/v1/help/items/{name}/{child['name']}").status_code == 200, (name, child)
    for leaf in CHAT_LEAVES:
        assert client.get(f"/api/v1/help/items/{leaf}").status_code in (403, 404), leaf


@pytest.mark.parametrize("type_code,scope", [("TR", "edit"), ("P", "new"), ("TS", "edit"), ("TR", "review")])
def test_no_item_answers_with_a_placeholder_left_unfilled(token_client, type_code, scope):
    client = token_client(type_code, scope=scope)

    answer = client.get("/api/v1/help?detail=true")

    assert answer.status_code == 200, answer.text
    assert "{{" not in answer.text
    for item in answer.json()["items"]:
        for child in item.get("children", []):
            text = client.get(f"/api/v1/help/items/{item['name']}/{child['name']}").text
            assert "{{" not in text, (item["name"], child["name"])


def test_item_names_are_case_sensitive(token_client):
    assert token_client("TR").get("/api/v1/help/items/Notices").status_code == 404


@pytest.mark.parametrize("type_code,scope,visible", [
    ("TR", "edit", True), ("TR", "new", True), ("TS", "edit", False), ("N", "edit", False),
    ("TR", "review", False), ("P", "new", False),
])
def test_self_check_help_is_only_for_a_worker_writing_a_report(token_client, type_code, scope, visible):
    client = token_client(type_code, scope=scope)

    answer = client.get("/api/v1/help/items/submit/self_check")

    assert ("self_check" in children_of(client, "submit")) is visible
    assert answer.status_code == (200 if visible else 404), answer.text


def test_submit_lists_the_self_check_leaves_for_a_report_token_only(token_client, chat_client):
    report = children_of(token_client("TR"), "submit")

    assert report == {"format", "changed_files", "self_check", "check_errors", "check_baseline", "check_parallel",
                      "check_attempt", "check_group"}
    assert children_of(token_client("N"), "submit") == {"format"}
    assert children_of(chat_client(), "submit") == {"format"}


def test_tools_of_a_report_token_are_the_read_write_tools_with_their_detail(token_client):
    client = token_client("TR")

    listed = client.get("/api/v1/help/tools").json()
    detail = client.get("/api/v1/help/tools/write").json()

    assert listed["kind"] == "read_write"
    assert {tool["name"] for tool in listed["tools"]} == {
        "read", "grep", "glob", "stat", "diff", "log", "show", "merge_preview", "write", "patch", "move", "remove"}
    assert detail["tool"]["title"] == "write" and detail["tool"]["request"]["fields"]


def test_tools_language_query_beats_the_header_and_an_unknown_language_folds_to_korean(token_client):
    client = token_client("TR")

    asked = client.get("/api/v1/help/tools?locale=en", headers={"x-locale": "ja"}).json()
    unknown = client.get("/api/v1/help/tools?locale=zz", headers={"x-locale": "ja"}).json()
    header = client.get("/api/v1/help/tools", headers={"x-locale": "ja"}).json()

    assert (asked["locale"], unknown["locale"], header["locale"]) == ("en", "ko", "ja")
