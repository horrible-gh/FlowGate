"""What an API provider may send to the server tools: strict input schemas and the ``read_help`` tool."""
import pytest

from flowgate.ai.source.tools import api_server as tools

INVALID_READ_DOCUMENT = [
    {"lines": {"start": 4, "end": 2}},
    {"chars": {"start": 12, "end": 1}},
    {"section": "Overview", "lines": {"start": 1, "end": 2}},
    {"section_id": "intro", "chars": {"start": 0, "end": 2}},
    {"lines": {"start": 0, "end": 1}},
    {"chars": {"start": -1, "end": 0}},
]


def refusal(call, *args) -> tools.ToolError:
    with pytest.raises(tools.ToolError) as caught:
        call(*args)
    return caught.value


def help_run(source, doc_type="TR", scope="edit", locale=None, **run):
    """``(run, raw_token)`` of a worker on a new ``doc_type`` document of the Flow."""
    issued = source.worker_token(doc_type, action_scope=scope, locale=locale)
    return dict(run), issued["raw_token"]


@pytest.mark.parametrize("name, value", [
    ("read_source_file", {"path": "x", "cwd": "C:/escape"}),
    ("read_source_file", {"path": None}),
    ("read_source_file", {}),
    ("read_source_file", {"path": "a", "offset": -1}),
    ("read_source_file", {"path": "a", "max_bytes": True}),
    ("stat_source", {"path": ""}),
    ("write_source_file", {"path": "a", "content": "x", "mode": "bogus"}),
    ("move_source_file", {"source_path": "a"}),
    ("log_source", {"max_count": 0}),
])
def test_source_tool_input_outside_the_schema_is_refused(name, value):
    error = refusal(tools.validate, tools.SCHEMAS[name], value)

    assert (error.status, error.reason) == (422, "schema_validation_failed")


@pytest.mark.parametrize("name, value", [
    ("read_source_file", {"path": "a.py", "start_line": 1, "end_line": 3}),
    ("write_source_file", {"path": "a", "content": "", "mode": "append"}),
    ("log_source", {}),
    ("diff_source", {"target_ref": "main"}),
    ("remove_source_file", {"path": "dir", "recursive": True}),
])
def test_source_tool_input_inside_the_schema_is_accepted(name, value):
    assert tools.validate(tools.SCHEMAS[name], value) is None


@pytest.mark.parametrize("tool_input, canonical", [
    ({}, {}),
    ({"section": "Overview"}, {"section": "Overview"}),
    ({"section_id": "intro"}, {"section_id": "intro"}),
    ({"lines": {"start": 1, "end": 1}}, {"lines": {"start": 1, "end": 1}}),
    ({"chars": {"start": 0, "end": 0}}, {"chars": {"start": 0, "end": 0}}),
    ({"section": None, "chars": None}, {}),
    ({"lines": {"start": 1, "end": 5}, "chars": None}, {"lines": {"start": 1, "end": 5}}),
])
def test_read_document_input_is_reduced_to_its_single_selector(tool_input, canonical):
    tools.validate(tools.SCHEMAS["read_document"], tool_input)

    assert tools.normalize_read_document_input(tool_input) == canonical


@pytest.mark.parametrize("tool_input", INVALID_READ_DOCUMENT)
def test_read_document_conflicting_selectors_and_bad_ranges_are_refused(tool_input):
    error = refusal(tools.validate, tools.SCHEMAS["read_document"], tool_input)

    assert error.reason == "schema_validation_failed"


@pytest.mark.parametrize("tool_input", [{"section": ""}, {"lines": {"start": 1}}, {"unknown": "x"}, "section", None])
def test_read_document_malformed_input_is_refused_by_normalization(tool_input):
    error = refusal(tools.normalize_read_document_input, tool_input)

    assert (error.status, error.reason) == (422, "schema_validation_failed")


def test_read_document_schema_is_flat_and_nulls_are_tolerated_only_there():
    schema = tools.SCHEMAS["read_document"]

    assert "oneOf" not in schema
    assert set(schema["properties"]) == {"section", "section_id", "lines", "chars"}
    assert refusal(tools.validate, tools.SCHEMAS["read_source_file"], {"path": None}).reason == "schema_validation_failed"


@pytest.mark.parametrize("tool_input", [{"child": "read"}, {"item": ""}, {"item": 1}, {"other": "x"}])
def test_read_help_input_refused_when_child_has_no_item_or_fields_are_unknown(tool_input):
    error = refusal(tools.normalize_read_help_input, tool_input)

    assert error.reason == "schema_validation_failed"


@pytest.mark.parametrize("tool_input", [{}, {"item": "source_tools"}, {"item": "source_tools", "child": "read"}])
def test_read_help_input_with_item_and_optional_child_is_kept(tool_input):
    assert tools.normalize_read_help_input(tool_input) == tool_input


@pytest.mark.parametrize("run_extra, base", [
    ({}, "/flowgate/api/v1"),
    ({"api_base_url": "https://example.test/api/v1/"}, "https://example.test/api/v1"),
])
def test_read_help_without_input_returns_the_index_with_urls_of_the_run(source, run_extra, base):
    run, raw = help_run(source, **run_extra)

    status, payload = tools.read_help(run, raw, {})

    assert status == 200 and payload["ok"] is True and payload["form"] == "index"
    assert payload["base_url"] == base and payload["item_url"] == f"{base}/help/items/{{name}}"
    assert payload["child_url"] == f"{base}/help/items/{{name}}/{{child}}"
    assert payload["items"] and all(item["name"] for item in payload["items"])
    assert "source_tools" in [item["name"] for item in payload["items"]]


@pytest.mark.parametrize("scope_token, tool_input, status", [
    ("tr_edit", {"item": "source_tools"}, 200),
    ("tr_edit", {"item": "source_tools", "child": "read"}, 200),
    ("tr_edit", {"item": "source_tools/read"}, 200),
    ("tr_edit", {"item": "no_such_item"}, 404),
    ("tr_edit", {"item": "source_tools", "child": "no_such_tool"}, 404),
    ("test_run", {"item": "source_tools"}, 403),
])
def test_read_help_answers_item_and_child_with_the_status_of_the_http_route(source, scope_token, tool_input, status):
    if scope_token == "tr_edit":
        run, raw = help_run(source)
    else:
        run, raw = {}, source.plain_token("test_run")["raw_token"]

    answer, payload = tools.read_help(run, raw, tool_input)

    assert answer == status and payload["ok"] is (status == 200)
    if status != 200:
        assert payload["http_status"] == status and payload["error_message"]


def test_read_help_item_with_a_conflicting_child_is_refused(source):
    run, raw = help_run(source)

    error = refusal(tools.read_help, run, raw, {"item": "source_tools/read", "child": "write"})

    assert (error.status, error.reason) == (422, "schema_validation_failed")


def test_read_help_without_a_valid_token_is_refused(store):
    error = refusal(tools.read_help, {}, "not-a-token", {})

    assert (error.status, error.reason) == (401, "help_token_invalid")


@pytest.mark.parametrize("locale, expected", [(None, "ko"), ("en", "en"), ("ja", "ja")])
def test_read_help_follows_the_locale_carried_by_the_token(source, locale, expected):
    run, raw = help_run(source, locale=locale)

    _, payload = tools.read_help(run, raw, {})

    assert payload["locale"] == expected
