"""Content guards of ``patch`` and of read-then-write round trips, the base hash chain and the tool catalog."""
import hashlib
import logging

import pytest

from flowgate.ai.source.tools import api_server, registry, write_guard

SECRET = "example-secret-value-42"
GUARD_FIELDS = {"base_sha256", "allow_mask_substitution", "allow_replacement_char", "reason"}


@pytest.fixture
def token(source):
    return source.grant(["read", "write", "grep", "remove"])


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def reason_of(body) -> str:
    return body["error"]["details"]["reason"]


@pytest.mark.parametrize("old, new", [
    ('API_KEY = "{secret}"; // version 1\n', 'API_KEY = "***"; // version 1\n'),
    ("{secret}", "***"),
    ('"{secret}"; // version 1', '"***"; // version 2'),
], ids=["whole-line", "value-only", "value-and-tail"])
def test_patch_that_swaps_a_value_for_a_mask_is_refused_and_the_file_stays(remote, source, token, old, new):
    original = f'x = 1\nAPI_KEY = "{SECRET}"; // version 1\ny = 2\n'.encode()
    source.put("k.js", original)

    status, body = remote(token, "patch", {"path": "k.js", "old_string": old.format(secret=SECRET),
                                           "new_string": new})

    assert status == 422 and reason_of(body) == "masked_substitution_suspect"
    assert body["error"]["details"]["lines"] == [2] and SECRET not in str(body)
    assert source.get("k.js") == original


def test_patch_with_a_mask_and_the_override_succeeds_and_is_reported_and_logged(remote, source, token, caplog):
    source.put("l.py", b'label = "Total"\n')
    body = {"path": "l.py", "old_string": "Total", "new_string": "***"}

    refused, answer = remote(token, "patch", body)
    no_reason, _ = remote(token, "patch", {**body, "allow_mask_substitution": True})
    with caplog.at_level(logging.WARNING, logger="flowgate.ai.source.tools.remote_tool"):
        allowed, patched = remote(token, "patch", {**body, "allow_mask_substitution": True,
                                                   "reason": "redacted label by design"})

    assert refused == 422 and answer["error"]["details"]["override"] == "allow_mask_substitution+reason"
    assert no_reason == 422 and source.get("l.py") == b'label = "***"\n'
    assert allowed == 200 and patched["content_guard"] == {
        "overridden": {"masked_substitution_suspect": [1]}, "reason": "redacted label by design"}
    assert any("content guard overridden" in record.getMessage() and "l.py" in record.getMessage()
               for record in caplog.records)


def test_an_edit_of_the_text_around_a_mask_the_file_already_holds_is_allowed(remote, source, token):
    line = 'const example = "Long documentation literal: ***old value";\n'
    source.put("doc.js", line)

    written, _ = remote(token, "write", {"path": "doc.js", "content": line.replace("***old value", "***value")})
    patched, _ = remote(token, "patch", {"path": "doc.js", "old_string": "***value", "new_string": "***newer value"})

    assert written == 200 and patched == 200
    assert source.get("doc.js") == line.replace("***old value", "***newer value").encode()


def test_a_patch_may_add_a_line_holding_a_mask_literal(remote, source, token):
    source.put("a.py", "x = 1\n")

    status, _ = remote(token, "patch", {"path": "a.py", "old_string": "x = 1\n", "new_string": 'x = 1\nOTHER = "***"\n'})

    assert status == 200 and source.get("a.py") == b'x = 1\nOTHER = "***"\n'


def test_masking_is_still_caught_in_a_crlf_file_and_normal_edits_pass(remote, source, token):
    source.put("w.py", b"a = 1\r\nkey = 'abc123'\r\nb = 2\r\n")

    written, _ = remote(token, "write", {"path": "w.py", "content": "a = 1\r\nkey = 'abc123'\r\nb = 3\r\n"})
    patched, body = remote(token, "patch", {"path": "w.py", "old_string": "b = 3\n", "new_string": "b = 4\n"})
    masked, refusal = remote(token, "patch", {"path": "w.py", "old_string": "key = 'abc123'\nb = 4\n",
                                              "new_string": "key = '***'\nb = 5\n"})

    assert written == 200 and patched == 200 and body["eol_normalized"] is True
    assert masked == 422 and reason_of(refusal) == "masked_substitution_suspect"
    assert source.get("w.py") == b"a = 1\r\nkey = 'abc123'\r\nb = 4\r\n"


def test_a_read_that_replaced_bytes_is_marked_and_writing_it_back_is_refused(remote, source, token):
    original = b"x = 1\nname = 'caf\xe9'\ny = 2\n"
    source.put("l1.py", original)
    answer = remote(token, "read", {"path": "l1.py"})[1]
    edited = answer["content"].replace("y = 2", "y = 3")

    status, body = remote(token, "write", {"path": "l1.py", "content": edited})
    forced, report = remote(token, "write", {"path": "l1.py", "content": edited, "allow_replacement_char": True,
                                             "reason": "re-encode the file as UTF-8"})

    assert answer["transformed"] is True and chr(0xFFFD) in answer["content"]
    assert status == 422 and reason_of(body) == "replacement_char_introduced"
    assert body["error"]["details"]["lines"] == [2]
    assert forced == 200 and report["content_guard"]["overridden"] == {"replacement_char_introduced": [2]}


def test_patch_or_append_that_adds_a_replacement_character_is_refused(remote, source, token):
    source.put("u.py", "a = 1\n")
    added = "'" + chr(0xFFFD) + "'"

    patched, first = remote(token, "patch", {"path": "u.py", "old_string": "a = 1", "new_string": f"a = {added}"})
    appended, second = remote(token, "write", {"path": "u.py", "content": f"b = {added}\n", "mode": "append"})

    assert patched == 422 and reason_of(first) == "replacement_char_introduced"
    assert appended == 422 and reason_of(second) == "replacement_char_introduced"
    assert source.get("u.py") == b"a = 1\n"


@pytest.mark.parametrize("operation, fields, reason, field", [
    ("write", {"base_sha256": "nothex"}, "invalid_base_sha256", None),
    ("patch", {"base_sha256": 5}, "invalid_base_sha256", None),
    ("patch", {"allow_mask_substitution": "yes", "reason": "r"}, "invalid_field", "allow_mask_substitution"),
    ("write", {"allow_replacement_char": 1, "reason": "r"}, "invalid_field", "allow_replacement_char"),
    ("write", {"reason": 5}, "invalid_field", "reason"),
    ("patch", {"allow_mask_substitution": True}, "override_reason_required", None),
])
def test_guard_field_of_the_wrong_shape_names_what_is_wrong(remote, source, token, operation, fields, reason, field):
    source.put("a.py", "x = 1\n")
    base = ({"content": "x = 2\n"} if operation == "write" else {"old_string": "1", "new_string": "2"})

    status, body = remote(token, operation, {"path": "a.py", **base, **fields})

    assert status == 422 and reason_of(body) == reason
    assert body["error"]["details"].get("field") == field
    assert source.get("a.py") == b"x = 1\n"


def test_the_hash_chain_runs_from_read_through_write_to_patch(remote, source, token):
    original = b"a = 1\nb = 2\n"
    source.put("c.py", original)

    whole = remote(token, "read", {"path": "c.py"})[1]
    lines = remote(token, "read", {"path": "c.py", "start_line": 1, "end_line": 1})[1]
    written_status, written = remote(token, "write", {"path": "c.py", "content": "a = 1\nb = 3\n",
                                                      "base_sha256": whole["source_sha256"]})
    patched_status, patched = remote(token, "patch", {"path": "c.py", "old_string": "b = 3", "new_string": "b = 4",
                                                      "base_sha256": written["sha256"].upper()})

    assert whole["source_sha256"] == lines["source_sha256"] == sha(original) and whole["transformed"] is False
    assert written_status == 200 and written["sha256"] == sha(b"a = 1\nb = 3\n")
    assert patched_status == 200 and patched["sha256"] == sha(source.get("c.py"))


def test_a_stale_base_hash_refuses_a_patch_and_names_the_hash_on_disk(remote, source, token):
    source.put("c.py", "a = 1\n")

    status, body = remote(token, "patch", {"path": "c.py", "old_string": "1", "new_string": "2",
                                           "base_sha256": sha(b"a = 0\n")})

    assert status == 409 and reason_of(body) == "base_changed"
    assert body["error"]["details"]["current_sha256"] == sha(b"a = 1\n")
    assert source.get("c.py") == b"a = 1\n"


def test_a_patch_or_append_reports_the_syntax_of_the_whole_stored_file(remote, source, token):
    source.put("bad.py", "def f(:\n    pass\n")
    source.put("tail.py", "x = (\n")

    fixed, patched = remote(token, "patch", {"path": "bad.py", "old_string": "def f(:", "new_string": "def f():"})
    added, appended = remote(token, "write", {"path": "tail.py", "content": "1)\n", "mode": "append"})

    assert fixed == 200 and patched["post_write_check"] == {"checker": "python_compile", "status": "ok"}
    assert added == 200 and appended["post_write_check"] == {"checker": "python_compile", "status": "ok"}


@pytest.mark.parametrize("removed, added, suspect", [
    ('const example = "Long documentation literal: ***old value";',
     'const example = "Long documentation literal: ***value";', False),
    ('const token = "example-secret"; // version 1', 'const token = "***"; // version 2', True),
    ('const token = "example-secret";', 'const token = "***";', True),
    ('msg = "***done"', 'msg = "***finished"', False),
    ('label = "Total"', 'label = "***"', True),
    ("- item one", "- ***item one***", False),
    ("---", "***", False),
])
def test_prefix_rule_tells_a_masked_value_from_a_literal_mask(removed, added, suspect):
    assert write_guard.is_masked_substitution(added, removed) is suspect


@pytest.mark.parametrize("locale", ["ko", "ja", "en"])
@pytest.mark.parametrize("operation", ["write", "patch"])
def test_the_help_catalog_and_the_api_schema_list_the_guard_fields(operation, locale):
    detail = registry.build_tool_detail(operation, locale, "http://localhost/flowgate/api/v1")
    properties = api_server.SCHEMAS[f"{operation}_source_file"]["properties"]

    assert GUARD_FIELDS <= {field["name"] for field in detail["request_fields"]}
    assert GUARD_FIELDS <= set(properties)
    assert "base_changed" in api_server.DESCRIPTIONS[f"{operation}_source_file"]
