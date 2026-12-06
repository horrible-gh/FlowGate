"""The content guards of ``write`` and ``patch``: masked values, U+FFFD and the overrides that let them through."""
import pytest


@pytest.fixture
def token(source):
    return source.grant(["read", "write", "grep", "remove"])


SECRET_FILE = "settings.txt"
SECRET_BODY = "name = example\nkey = example-secret-value-42\nmode = fast\n"


@pytest.fixture
def settings(source):
    source.put(SECRET_FILE, SECRET_BODY)


def test_overwriting_a_value_with_a_mask_is_refused_without_naming_the_value(remote, source, token, settings):
    masked = "name = example\nkey = ***\nmode = fast\n"

    status, body = remote(token, "write", {"path": SECRET_FILE, "content": masked})

    assert status == 422 and body["error"]["code"] == "invalid_request"
    details = body["error"]["details"]
    assert details["reason"] == "masked_substitution_suspect" and details["lines"] == [2] and details["line_count"] == 1
    assert details["override"] == "allow_mask_substitution+reason" and details["path"] == SECRET_FILE
    assert "example-secret-value-42" not in str(body)
    assert source.get(SECRET_FILE) == SECRET_BODY.encode()


def test_a_patch_whose_new_text_is_masked_is_refused_and_a_masked_old_text_finds_nothing(remote, source, token, settings):
    masked_new, body = remote(token, "patch", {"path": SECRET_FILE, "old_string": "key = example-secret-value-42",
                                               "new_string": "key = ***"})
    masked_old, _ = remote(token, "patch", {"path": SECRET_FILE, "old_string": "key = ***", "new_string": "key = x"})

    assert masked_new == 422 and body["error"]["details"]["reason"] == "masked_substitution_suspect"
    assert masked_old == 404
    assert source.get(SECRET_FILE) == SECRET_BODY.encode()


def test_an_edit_that_keeps_the_mask_it_found_is_allowed(remote, source, token):
    source.put("masked.txt", "token = ***\nrest = 1\n")

    edited, _ = remote(token, "write", {"path": "masked.txt", "content": "token = ***\nrest = 2\n"})
    added, _ = remote(token, "write", {"path": "masked.txt", "content": "token = ***\nrest = 2\n***\n"})

    assert edited == 200 and added == 200 and source.get("masked.txt") == b"token = ***\nrest = 2\n***\n"


def test_a_mask_with_the_tail_of_the_line_edited_is_still_caught(remote, source, token, settings):
    status, body = remote(token, "write", {"path": SECRET_FILE,
                                           "content": "name = example\nkey = *** # changed\nmode = fast\n"})

    assert status == 422 and body["error"]["details"]["lines"] == [2]


def test_markdown_emphasis_and_a_bare_rule_line_are_not_masks(remote, source, token):
    source.put("notes.md", "- item\n\ntext\n")

    status, _ = remote(token, "write", {"path": "notes.md", "content": "- ***item***\n\n***\n\ntext\n"})

    assert status == 200


def test_an_intended_mask_needs_the_flag_and_a_reason_and_is_reported(remote, source, token, settings):
    masked = "name = example\nkey = ***\nmode = fast\n"
    flagged = {"path": SECRET_FILE, "content": masked, "allow_mask_substitution": True}

    without_reason, refused = remote(token, "write", flagged)
    blank_reason, _ = remote(token, "write", {**flagged, "reason": "  "})
    allowed, body = remote(token, "write", {**flagged, "reason": "the template wants a literal mask"})

    assert without_reason == 422 and refused["error"]["details"]["reason"] == "override_reason_required"
    assert blank_reason == 422
    assert allowed == 200 and source.get(SECRET_FILE) == masked.encode()
    assert body["content_guard"] == {"overridden": {"masked_substitution_suspect": [2]},
                                     "reason": "the template wants a literal mask"}


def test_text_that_gained_replacement_characters_is_refused_and_can_be_forced(remote, source, token):
    source.put("latin.txt", b"caf\xe9\nplain\n")
    damaged = "caf\ufffd\nplain\n"

    status, body = remote(token, "write", {"path": "latin.txt", "content": damaged})
    refused_bytes = source.get("latin.txt")
    forced, answer = remote(token, "write", {"path": "latin.txt", "content": damaged,
                                             "allow_replacement_char": True, "reason": "the byte is junk"})

    assert status == 422 and body["error"]["details"]["reason"] == "replacement_char_introduced"
    assert body["error"]["details"]["lines"] == [1] and refused_bytes != damaged.encode()
    assert forced == 200 and answer["content_guard"]["overridden"] == {"replacement_char_introduced": [1]}
    assert source.get("latin.txt") == damaged.encode()


def test_a_replacement_character_that_was_already_there_is_not_new(remote, source, token):
    source.put("already.txt", "bad \ufffd char\nrest\n")

    status, _ = remote(token, "write", {"path": "already.txt", "content": "bad \ufffd char\nrest 2\n"})

    assert status == 200


@pytest.mark.parametrize("fields", [
    {"base_sha256": "abc"}, {"base_sha256": 5}, {"base_sha256": "g" * 64},
    {"allow_mask_substitution": "yes", "reason": "x"}, {"allow_replacement_char": 1, "reason": "x"},
    {"reason": 5},
])
def test_guard_fields_of_the_wrong_shape_are_422(remote, source, token, fields):
    status, body = remote(token, "write", {"path": "shared.txt", "content": "x\n", **fields})

    assert status == 422 and body["error"]["code"] == "invalid_request"
    assert source.get("shared.txt") == b"base\n"


def test_the_base_hash_is_accepted_in_capitals(remote, source, token):
    read = remote(token, "read", {"path": "shared.txt"})[1]

    status, _ = remote(token, "write", {"path": "shared.txt", "content": "y\n",
                                        "base_sha256": read["source_sha256"].upper()})

    assert status == 200 and source.get("shared.txt") == b"y\n"


def test_a_missing_file_has_no_current_hash_to_match(remote, token):
    status, body = remote(token, "write", {"path": "ghost.txt", "content": "x", "base_sha256": "0" * 64})

    assert status == 409 and body["error"]["details"]["reason"] == "base_changed"
    assert body["error"]["details"]["current_sha256"] is None


def test_the_syntax_report_of_a_large_file_says_it_was_skipped(remote, source, token):
    big = "x = 1\n" * 400_000

    status, body = remote(token, "write", {"path": "big.py", "content": big})

    assert status == 200 and body["post_write_check"] == {"checker": "python_compile", "status": "skipped",
                                                          "reason": "too_large"}


def test_the_syntax_report_names_the_line_and_the_message(remote, token):
    status, body = remote(token, "write", {"path": "broken.py", "content": "a = 1\ndef (:\n"})
    json_status, json_body = remote(token, "write", {"path": "broken.json", "content": '{"a": 1,}'})

    assert status == 200 and body["post_write_check"]["line"] == 2 and body["post_write_check"]["message"]
    assert json_status == 200 and json_body["post_write_check"]["status"] == "syntax_error"
    assert json_body["post_write_check"]["line"] == 1
