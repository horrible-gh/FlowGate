"""Which remote source tools a token is offered: the registry judgment behind ``GET /help/tools``."""
import pytest

from flowgate.account.identity.tokens import service as token_service
from flowgate.account.settings.system import source_mode
from flowgate.ai.source.tools import registry as tool_registry

URL = "/api/v1/help/tools"
READ_NAMES = ["read", "grep", "glob", "stat", "diff", "log", "show", "merge_preview"]
FULL_NAMES = READ_NAMES + ["write", "patch", "move", "remove"]
WRITE_NOTES = ("path_rule", "auth_rule", "no_disk_edit", "scratch_rule", "report_changes", "attachments", "see_detail")
READ_NOTES = ("path_rule", "auth_rule", "no_disk_edit", "read_only", "attachments", "see_detail")


def names_of(body: dict) -> list[str]:
    return [tool["name"] for tool in body["tools"]]


def scope_token(source, scope: str) -> str:
    """A raw token of ``scope`` that names no document (chat: the token of a conversation)."""
    if scope == "chat":
        return source.chat_token()["raw_token"]
    return source.plain_token(scope)["raw_token"]


def registry_of(source, doc_type: str, locale: str = "ko", action_scope: str = "edit") -> dict:
    record = token_service.verify(source.worker_token(doc_type, action_scope=action_scope)["raw_token"])
    return tool_registry.resolve_registry(record, record["project"], locale)


@pytest.mark.parametrize("doc_type, scope, kind, expected", [
    ("TR", "new", "read_write", FULL_NAMES), ("TR", "edit", "read_write", FULL_NAMES),
    ("TSR", "new", "read_write", FULL_NAMES), ("TSR", "edit", "read_write", FULL_NAMES),
    ("TS", "edit", "read_write", FULL_NAMES),
    ("T", "new", "read", READ_NAMES), ("T", "edit", "read", READ_NAMES),
    ("N", "edit", "read", READ_NAMES), ("NR", "new", "read", READ_NAMES),
    ("TR", "review", "read", READ_NAMES),
])
def test_worker_token_is_offered_the_catalog_of_its_step_kind(api_client, source, doc_type, scope, kind, expected):
    token = source.worker_token(doc_type, action_scope=scope)["raw_token"]

    response = api_client(token=token).get(URL)

    body = response.json()
    assert response.status_code == 200 and body["ok"] is True
    assert body["kind"] == kind and "reason" not in body
    assert names_of(body) == expected
    assert [tool["path"] for tool in body["tools"]] == [f"/remote/{name}" for name in expected]


@pytest.mark.parametrize("scope", ["chat", "workflow_decide", "review"])
def test_scopes_without_a_document_step_only_read(api_client, source, scope):
    response = api_client(token=scope_token(source, scope)).get(URL)

    body = response.json()
    assert response.status_code == 200
    assert body["kind"] == "read" and names_of(body) == READ_NAMES


def test_unassigned_scope_gets_no_tools_and_a_reason(api_client, source):
    response = api_client(token=scope_token(source, "test_run")).get(URL)

    body = response.json()
    assert response.status_code == 200
    assert body["kind"] == "none" and body["reason"] == "token_scope_none"
    assert body["tools"] == [] and "attachments" not in body


@pytest.mark.parametrize("params, headers, locale", [
    ({}, {}, "ko"), ({}, {"x-locale": "en"}, "en"),
    ({"locale": "ja"}, {"x-locale": "en"}, "ja"), ({"locale": "zh"}, {"x-locale": "en"}, "ko"),
])
def test_console_user_gets_no_tools_and_a_localized_note(client, params, headers, locale):
    response = client.get(URL, params=params, headers=headers)

    body = response.json()
    assert response.status_code == 200
    assert body["kind"] == "none" and body["source_mode"] is None and body["reason"] is None
    assert body["tools"] == [] and body["locale"] == locale
    assert body["notes"] == [tool_registry.NOTES[locale]["none_user"]]
    assert body["document_attachments"]["available"] is False


def test_local_source_mode_withdraws_every_tool_until_the_override_is_removed(api_client, source):
    token = source.worker_token("TR", action_scope="edit")["raw_token"]
    worker_client = api_client(token=token)

    source_mode.set_project_mode(source.project_id, "local")
    local = worker_client.get(URL).json()
    source_mode.set_project_mode(source.project_id, None)
    remote = worker_client.get(URL).json()

    assert local["kind"] == "none" and local["reason"] == "source_mode_local" and local["tools"] == []
    assert remote["kind"] == "read_write" and names_of(remote) == FULL_NAMES


def test_local_source_mode_notes_say_attachments_are_closed_too(source):
    source_mode.set_project_mode(source.project_id, "local")

    result = registry_of(source, "TR", "ko")

    assert result["kind"] == "none" and result["source_mode"] == "local" and result["reason"] == "source_mode_local"
    assert result["tools"] == []
    assert result["notes"] == [tool_registry.NOTES["ko"]["none_local"], tool_registry.NOTES["ko"]["attachments_none"]]


def test_resolve_base_dirty_is_offered_only_to_its_own_scope(api_client, source):
    own = api_client(token=scope_token(source, "resolve_base_dirty")).get(URL).json()
    edit_token = source.worker_token("TR", action_scope="edit")["raw_token"]
    edit_client = api_client(token=edit_token)

    refused = edit_client.get(f"{URL}/resolve_base_dirty")

    assert own["kind"] == "read_write" and names_of(own) == FULL_NAMES + ["resolve_base_dirty"]
    assert refused.status_code == 403 and refused.json()["http_status"] == 403
    assert "resolve_base_dirty" not in names_of(edit_client.get(URL).json())


@pytest.mark.parametrize("doc_type, name, status", [
    ("TR", "read", 200), ("TR", "patch", 200), ("N", "read", 200),
    ("N", "write", 403), ("N", "remove", 403), ("TR", "nonexistent", 404),
    ("N", "attachment_list", 200), ("N", "attachment_copy", 403), ("TR", "attachment_copy", 200),
    ("N", "attachment_upload_request", 200),
])
def test_tool_detail_follows_the_catalog_of_the_token(api_client, source, doc_type, name, status):
    token = source.worker_token(doc_type, action_scope="edit")["raw_token"]

    response = api_client(token=token).get(f"{URL}/{name}")

    body = response.json()
    assert response.status_code == status and body["ok"] is (status == 200)
    if status == 200:
        assert body["kind"] == ("read_write" if doc_type == "TR" else "read")
    else:
        assert body["http_status"] == status and body["error_message"]


@pytest.mark.parametrize("doc_type, locale, note_keys, expected", [
    ("TR", "ko", WRITE_NOTES, FULL_NAMES), ("T", "en", READ_NOTES, READ_NAMES), ("N", "ja", READ_NOTES, READ_NAMES),
])
def test_registry_lists_tools_and_notes_in_the_order_of_the_kind(source, doc_type, locale, note_keys, expected):
    result = registry_of(source, doc_type, locale)

    assert result["source_mode"] == "remote" and result["reason"] is None
    assert names_of(result) == expected == [name for name in tool_registry.DISPLAY_ORDER if name in expected]
    assert result["notes"] == [tool_registry.NOTES[locale][key] for key in note_keys]
    first = result["tools"][0]
    assert first == {"name": "read", "method": "POST", "path": "/remote/read", "scope": "read",
                     "summary": tool_registry.SUMMARY[locale]["read"]}


def test_registry_of_a_console_user_has_no_source_mode_and_one_note():
    result = tool_registry.resolve_registry({"_is_user_jwt": True}, None, "en")

    assert result["kind"] == "none" and result["source_mode"] is None and result["reason"] is None
    assert result["tools"] == [] and result["notes"] == [tool_registry.NOTES["en"]["none_user"]]


@pytest.mark.parametrize("scope, step_type, failed, expected", [
    ("review", "TR", False, ("read", None)), ("review", "TR", True, ("read", None)),
    ("workflow_decide", None, False, ("read", None)), ("chat", None, False, ("read", None)),
    ("resolve_conflict", None, False, ("read", None)),
    ("resolve_base_dirty", None, False, ("read_write", None)),
    ("test_run", None, False, ("none", "token_scope_none")),
    ("new", "TR", False, ("read_write", None)), ("edit", "TSR", False, ("read_write", None)),
    ("edit", "TS", False, ("read_write", None)),
    ("new", "T", False, ("read", None)), ("edit", "N", False, ("read", None)),
    ("new", "TR", True, ("read", "step_lookup_failed")), ("edit", None, True, ("read", "step_lookup_failed")),
])
def test_kind_for_step_judges_scope_and_step_type(scope, step_type, failed, expected):
    assert tool_registry.kind_for_step(scope, step_type, failed) == expected


@pytest.mark.parametrize("kind, scope, expected", [
    ("read_write", None, FULL_NAMES), ("read_write", "edit", FULL_NAMES),
    ("read_write", "resolve_base_dirty", FULL_NAMES + ["resolve_base_dirty"]),
    ("read", "resolve_base_dirty", READ_NAMES), ("read", None, READ_NAMES), ("none", "resolve_base_dirty", []),
])
def test_tool_names_never_widen_a_kind(kind, scope, expected):
    assert tool_registry.tool_names(kind, scope) == expected
