"""``POST /remote/read`` and ``/remote/stat``: windows, line ranges, encodings, limits, metadata."""
import hashlib
import re

import pytest

from flowgate.ai.source.tools import registry

LIMIT = 100 * 1024 * 1024
MTIME = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+09:00$")
KOREAN = "가나다라"
REPLACEMENT = chr(0xFFFD)


@pytest.fixture
def token(source):
    return source.grant(["read"])


@pytest.mark.parametrize("window, content, returned, eof", [
    ({"offset": 3, "length": 4}, "3456", 4, False),
    ({"offset": 6, "length": 4096}, "6789", 4, True),
    ({"offset": 7}, "789", 3, True),
    ({"offset": 9999, "length": 100}, "", 0, True),
    ({"length": 3, "max_bytes": 8}, "012", 3, False),
    ({"max_bytes": 5}, "01234", 5, False),
], ids=["slice", "to-end", "offset-only", "past-eof", "smaller-bound", "max-bytes"])
def test_read_byte_window_reports_what_it_returned(remote, source, token, window, content, returned, eof):
    source.put("window.txt", b"0123456789")

    status, body = remote(token, "read", {"path": "window.txt", **window})

    assert status == 200 and body["ok"] is True
    assert body["content"] == content and body["returned_bytes"] == returned
    assert body["size"] == 10 and body["eof"] is eof and body["truncated"] is not eof
    assert body["offset"] == window.get("offset", 0)


def test_read_window_starting_inside_a_character_moves_to_the_next_one(remote, source, token):
    source.put("kor.txt", KOREAN.encode("utf-8"))

    status, body = remote(token, "read", {"path": "kor.txt", "offset": 1, "length": 8})

    assert status == 200
    assert body["offset"] == 3 and body["content"] == "나다" and body["returned_bytes"] == 6
    assert REPLACEMENT not in body["content"] and body["transformed"] is False


def test_read_walk_in_small_slices_reassembles_a_multibyte_file(remote, source, token):
    text = KOREAN * 3
    source.put("kor.txt", text.encode("utf-8"))
    chunks, offset = [], 0

    for _ in range(100):
        status, body = remote(token, "read", {"path": "kor.txt", "offset": offset, "length": 5})
        assert status == 200
        chunks.append(body["content"])
        offset = body["offset"] + body["returned_bytes"]
        if body["eof"]:
            break

    assert "".join(chunks) == text


def test_read_window_ending_at_a_cut_sequence_keeps_it_at_the_end_of_the_file(remote, source, token):
    source.put("cut.txt", "가".encode("utf-8")[:2])

    status, body = remote(token, "read", {"path": "cut.txt", "length": 64})

    assert status == 200 and body["returned_bytes"] == 2 and body["eof"] is True and body["transformed"] is True


@pytest.mark.parametrize("lines, content, first, last, eof", [
    ({"start_line": 2, "end_line": 3}, "# TODO: validate\nprint('hi')\n", 2, 3, True),
    ({"start_line": 1, "end_line": 2}, "import sys\n# TODO: validate\n", 1, 2, False),
    ({"start_line": 3, "end_line": 99}, "print('hi')\n", 3, 3, True),
    ({"start_line": 10, "end_line": 12}, "", 10, 9, True),
])
def test_read_line_range_returns_whole_lines(remote, source, token, lines, content, first, last, eof):
    status, body = remote(token, "read", {"path": "app/main.py", **lines})

    assert status == 200
    assert body["content"] == content and body["total_lines"] == 3
    assert (body["returned_start_line"], body["returned_end_line"], body["eof"]) == (first, last, eof)
    assert body["truncated"] is not eof


@pytest.mark.parametrize("selector, reason", [
    ({"start_line": 3, "end_line": 2}, "invalid_line_range"),
    ({"start_line": 0, "end_line": 2}, "invalid_line_range"),
    ({"start_line": 2}, "invalid_line_range"),
    ({"end_line": 2}, "invalid_line_range"),
    ({"start_line": True, "end_line": 2}, "invalid_line_range"),
    ({"start_line": 1, "end_line": 2, "offset": 0}, "line_and_byte_selector"),
    ({"start_line": 1, "end_line": 2, "length": 5}, "line_and_byte_selector"),
    ({"start_line": 1, "end_line": 2, "max_bytes": 5}, "line_and_byte_selector"),
])
def test_read_bad_line_selector_is_422_with_its_reason(remote, token, selector, reason):
    status, body = remote(token, "read", {"path": "app/main.py", **selector})

    assert status == 422
    assert body["error"]["code"] == "invalid_request" and body["error"]["details"]["reason"] == reason


@pytest.mark.parametrize("bad", [{"offset": -1}, {"length": -5}, {"offset": True}, {"length": 1.5},
                                 {"max_bytes": "5"}, {"encoding": "no-such-encoding"}, {"encoding": 8}])
def test_read_bad_window_or_encoding_is_422(remote, source, token, op_log, bad):
    status, body = remote(token, "read", {"path": "app/main.py", **bad})

    assert status == 422 and body["error"]["code"] == "invalid_request"
    assert op_log()[-1]["result"] == "error"


def test_read_reports_the_hash_of_the_file_and_whether_decoding_changed_it(remote, source, token):
    raw = b"a\xffb\n"
    source.put("latin.txt", raw)

    status, body = remote(token, "read", {"path": "latin.txt"})

    assert status == 200
    assert body["content"] == f"a{REPLACEMENT}b\n" and body["transformed"] is True
    assert body["source_sha256"] == hashlib.sha256(raw).hexdigest()


def test_read_with_another_encoding_decodes_with_it(remote, source, token):
    source.put("legacy.txt", "한글\n".encode("cp949"))

    status, body = remote(token, "read", {"path": "legacy.txt", "encoding": "cp949"})

    assert status == 200 and body["content"] == "한글\n" and body["encoding"] == "cp949"


@pytest.mark.parametrize("path", ["app/missing.py", "app", "nodir/x.py"])
def test_read_of_a_missing_path_or_a_directory_is_404(remote, token, op_log, path):
    status, body = remote(token, "read", {"path": path})

    assert status == 404 and body["error"]["code"] == "not_found"
    assert op_log()[-1]["result"] == "not_found"


def test_read_of_a_file_over_the_limit_is_413_unless_a_small_window_is_asked(remote, source, token, op_log):
    with open(source.root / "big.bin", "wb") as handle:
        handle.truncate(LIMIT + 1)

    whole_status, whole = remote(token, "read", {"path": "big.bin"})
    wide_status, _ = remote(token, "read", {"path": "big.bin", "length": LIMIT + 1})
    small_status, small = remote(token, "read", {"path": "big.bin", "offset": 0, "length": 4})

    assert whole_status == 413 and whole["error"]["code"] == "too_large"
    assert wide_status == 413
    assert small_status == 200 and small["returned_bytes"] == 4 and small["size"] == LIMIT + 1
    assert small["source_sha256"] is None
    assert [row["result"] for row in op_log()] == ["too_large", "too_large", "success"]


def test_stat_of_a_file_reports_metadata_without_content(api_client, source, token):
    reader_client = api_client(token=token)

    response = reader_client.post("/api/v1/remote/stat", json={"path": "app/main.py"})

    body = response.json()
    assert response.status_code == 200 and body["op"] == "stat" and body["path"] == "app/main.py"
    assert (body["exists"], body["type"], body["eol"], body["binary"]) == (True, "file", "lf", False)
    assert body["size"] == len(source.get("app/main.py")) and MTIME.match(body["mtime"])
    assert "content" not in body


def test_stat_of_a_directory_and_of_nothing(remote, token):
    folder_status, folder = remote(token, "stat", {"path": "app"})
    absent_status, absent = remote(token, "stat", {"path": "app/missing.py"})

    assert folder_status == 200 and (folder["exists"], folder["type"], folder["size"]) == (True, "dir", None)
    assert absent_status == 200 and absent["exists"] is False and absent["type"] is None


@pytest.mark.parametrize("blob, eol, binary", [
    (b"a\nb\n", "lf", False), (b"a\r\nb\r\n", "crlf", False), (b"a\r\nb\n", "mixed", False),
    (b"no newline", "none", False), (b"\x00\x01\x02", None, True),
])
def test_stat_tells_line_endings_and_binary_files(remote, source, token, blob, eol, binary):
    source.put("blob.dat", blob)

    status, body = remote(token, "stat", {"path": "blob.dat"})

    assert status == 200 and body["eol"] == eol and body["binary"] is binary and body["size"] == len(blob)


@pytest.mark.parametrize("operation", ["read", "grep", "glob", "stat"])
def test_example_bodies_of_the_help_catalog_are_accepted_as_they_are(remote, source, operation):
    body = registry.build_tool_detail(operation, "en", "http://localhost/flowgate/api/v1")["example_request"]["body"]

    status, payload = remote(source.grant(["read", "grep"]), operation, body)

    assert status == 200, payload
