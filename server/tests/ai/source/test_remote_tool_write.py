"""``POST /remote/write`` and ``/remote/patch``: what is stored, what is reported and what is refused."""
import hashlib
import os

import pytest


@pytest.fixture
def token(source):
    return source.grant(["read", "write", "grep", "remove"])


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def test_write_creates_a_file_with_its_folders_and_reports_the_hash(remote, source, token):
    status, body = remote(token, "write", {"path": "new/deep/file.txt", "content": "hello\n", "mode": "create"})

    assert status == 200 and body["ok"] is True and body["op"] == "write"
    assert (body["path"], body["bytes_written"], body["created"]) == ("new/deep/file.txt", 6, True)
    assert body["sha256"] == sha(b"hello\n") and source.get("new/deep/file.txt") == b"hello\n"


@pytest.mark.parametrize("mode, expected", [(None, b"new\n"), ("overwrite", b"new\n"), ("append", b"base\nnew\n")])
def test_write_to_an_existing_file_replaces_or_appends(remote, source, token, mode, expected):
    body = {"path": "shared.txt", "content": "new\n", **({"mode": mode} if mode else {})}

    status, answer = remote(token, "write", body)

    assert status == 200 and answer["created"] is False
    assert source.get("shared.txt") == expected and answer["sha256"] == sha(expected)


def test_write_in_create_mode_never_replaces_an_existing_file(remote, source, token, op_log):
    status, body = remote(token, "write", {"path": "shared.txt", "content": "x", "mode": "create"})

    assert status == 409 and body["error"]["code"] == "conflict"
    assert source.get("shared.txt") == b"base\n" and op_log()[-1]["result"] == "conflict"


@pytest.mark.parametrize("path, content, check", [
    ("ok.py", "x = 1\n", {"checker": "python_compile", "status": "ok"}),
    ("bad.py", "def (:\n", {"checker": "python_compile", "status": "syntax_error"}),
    ("ok.json", "{}", {"checker": "json_parse", "status": "ok"}),
    ("bad.json", "{", {"checker": "json_parse", "status": "syntax_error"}),
    ("note.txt", "def (:", None),
])
def test_write_reports_the_syntax_of_python_and_json_and_stores_it_anyway(remote, source, token, path, content, check):
    status, body = remote(token, "write", {"path": path, "content": content})

    assert status == 200 and source.get(path) == content.encode("utf-8")
    reported = body.get("post_write_check")
    assert (reported and {key: reported[key] for key in check}) == check


def test_write_with_the_hash_of_what_was_read_succeeds_and_a_stale_hash_is_409(remote, source, token):
    read = remote(token, "read", {"path": "shared.txt"})[1]
    first_status, first = remote(token, "write", {"path": "shared.txt", "content": "one\n",
                                                  "base_sha256": read["source_sha256"]})
    stale_status, stale = remote(token, "write", {"path": "shared.txt", "content": "two\n",
                                                  "base_sha256": read["source_sha256"]})
    chained_status, _ = remote(token, "write", {"path": "shared.txt", "content": "two\n",
                                                "base_sha256": first["sha256"]})

    assert first_status == 200 and chained_status == 200
    assert stale_status == 409 and stale["error"]["code"] == "conflict"
    assert stale["error"]["details"]["reason"] == "base_changed"
    assert stale["error"]["details"]["current_sha256"] == first["sha256"]
    assert source.get("shared.txt") == b"two\n"


def test_write_in_create_mode_has_no_base_to_compare_with(remote, source, token):
    status, body = remote(token, "write", {"path": "fresh.txt", "content": "x", "mode": "create",
                                           "base_sha256": sha(b"x")})

    assert status == 422 and body["error"]["details"]["reason"] == "base_sha256_not_applicable"
    assert not (source.root / "fresh.txt").exists()


def test_write_stores_in_the_asked_encoding_and_refuses_text_it_cannot_hold(remote, source, token):
    stored, _ = remote(token, "write", {"path": "korean.txt", "content": "한글", "encoding": "cp949"})
    refused, body = remote(token, "write", {"path": "ascii.txt", "content": "한글", "encoding": "ascii"})

    assert stored == 200 and source.get("korean.txt") == "한글".encode("cp949")
    assert refused == 422 and body["error"]["code"] == "invalid_request"
    assert not (source.root / "ascii.txt").exists()


def test_patch_replaces_one_match_and_reports_sizes_and_hash(remote, source, token):
    status, body = remote(token, "patch", {"path": "app/main.py", "old_string": "validate", "new_string": "check"})

    assert status == 200 and body["op"] == "patch"
    assert (body["replacements"], body["size_before"], body["bytes_written"]) == (1, 40, 37)
    assert source.get("app/main.py") == b"import sys\n# TODO: check\nprint('hi')\n"
    assert body["sha256"] == sha(source.get("app/main.py")) and body["eol"] == "lf" and body["eol_normalized"] is False


def test_patch_replace_all_changes_every_match(remote, source, token):
    source.put("many.txt", "a b a b a\n")

    status, body = remote(token, "patch", {"path": "many.txt", "old_string": "a", "new_string": "z",
                                           "replace_all": True})

    assert status == 200 and body["replacements"] == 3 and source.get("many.txt") == b"z b z b z\n"


def test_patch_with_several_matches_and_no_replace_all_is_409_and_writes_nothing(remote, source, token):
    source.put("many.txt", "a b a\n")

    status, body = remote(token, "patch", {"path": "many.txt", "old_string": "a", "new_string": "z"})

    assert status == 409 and body["error"]["details"] == {"reason": "multiple_matches", "match_count": 2,
                                                          "path": "many.txt"}
    assert source.get("many.txt") == b"a b a\n"


@pytest.mark.parametrize("path, reason", [
    ("app/main.py", "no_match"), ("app/absent.py", "file_not_found"), ("app", "not_a_file")])
def test_patch_without_a_target_is_404_with_its_reason(remote, source, token, path, reason):
    status, body = remote(token, "patch", {"path": path, "old_string": "nothing-like-this", "new_string": "x"})

    assert status == 404 and body["error"]["code"] == "not_found" and body["error"]["details"]["reason"] == reason


def test_patch_that_changes_nothing_is_422(remote, token):
    status, body = remote(token, "patch", {"path": "app/main.py", "old_string": "hi", "new_string": "hi"})

    assert status == 422 and body["error"]["details"]["reason"] == "no_op_edit"


def test_patch_matches_lf_text_in_a_crlf_file_and_keeps_its_line_endings(remote, source, token):
    source.put("win.txt", b"a\r\nb\r\nc\r\n")

    status, body = remote(token, "patch", {"path": "win.txt", "old_string": "a\nb\n", "new_string": "a\nx\n"})

    assert status == 200 and body["eol"] == "crlf" and body["eol_normalized"] is True
    assert source.get("win.txt") == b"a\r\nx\r\nc\r\n"


def test_patch_keeps_the_permission_bits_of_the_file(remote, source, token):
    script = source.put("run.sh", "echo one\n")
    script.chmod(0o755)

    status, _ = remote(token, "patch", {"path": "run.sh", "old_string": "one", "new_string": "two"})

    assert status == 200 and source.get("run.sh") == b"echo two\n"
    assert os.stat(script).st_mode & 0o777 == 0o755


def test_patch_refuses_a_file_that_is_not_text_in_the_given_encoding(remote, source, token):
    source.put("blob.bin", b"\xff\xfe\x00 data")

    status, body = remote(token, "patch", {"path": "blob.bin", "old_string": "data", "new_string": "text"})

    assert status == 422 and body["error"]["details"]["reason"] == "not_text"
    assert source.get("blob.bin") == b"\xff\xfe\x00 data"


def test_patch_with_a_stale_base_hash_is_409_and_writes_nothing(remote, source, token):
    status, body = remote(token, "patch", {"path": "app/main.py", "old_string": "hi", "new_string": "yo",
                                           "base_sha256": sha(b"something else")})

    assert status == 409 and body["error"]["details"]["reason"] == "base_changed"
    assert b"'hi'" in source.get("app/main.py")
