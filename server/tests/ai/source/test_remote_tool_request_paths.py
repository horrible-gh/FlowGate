"""The ``path`` contract of ``grep`` and ``glob``, refused paths and patterns in the history, and line-range reads."""
import pytest

KOREAN_LINE = "{}\ubc88\uc9f8 \uac00\ub098\ub2e4\ub77c \uc904\n"
SEARCH = [("grep", {"pattern": "TODO"}), ("glob", {"pattern": "**/*.py"})]


@pytest.fixture
def token(source):
    return source.grant(["read", "write", "grep", "remove"])


def numbered(count: int) -> str:
    return "".join(f"line {number}\n" for number in range(1, count + 1))


@pytest.mark.parametrize("operation, fields", SEARCH)
@pytest.mark.parametrize("path", [None, "."], ids=["omitted", "dot"])
def test_search_without_a_path_or_with_a_dot_covers_the_whole_source_root(remote, token, operation, fields, path):
    body = dict(fields) if path is None else {**fields, "path": path}

    status, answer = remote(token, operation, body)

    assert status == 200 and answer["ok"] is True
    assert answer["total"] == (2 if operation == "grep" else 1)


@pytest.mark.parametrize("operation, fields", SEARCH)
def test_search_with_an_empty_path_is_422_and_logged_as_an_error(remote, token, op_log, operation, fields):
    status, body = remote(token, operation, {**fields, "path": ""})

    assert status == 422 and body["error"]["code"] == "invalid_request"
    assert op_log()[-1]["result"] == "error"


@pytest.mark.parametrize("operation, fields", SEARCH)
@pytest.mark.parametrize("path", ["app/main.py", "app/does_not_exist"], ids=["a-file", "missing"])
def test_search_below_a_file_or_a_missing_folder_is_404_not_an_empty_result(remote, token, op_log, operation, fields,
                                                                              path):
    status, body = remote(token, operation, {**fields, "path": path})

    assert status == 404 and body["error"]["code"] == "not_found"
    assert op_log()[-1]["result"] == "not_found"


@pytest.mark.parametrize("operation, fields", SEARCH)
@pytest.mark.parametrize("path", ["/etc", "C:\\Windows", "..", 0])
def test_search_path_that_leaves_the_source_root_or_is_not_text_is_422(remote, token, operation, fields, path):
    status, body = remote(token, operation, {**fields, "path": path})

    assert status == 422 and body["error"]["code"] == "invalid_request"


@pytest.mark.parametrize("operation, body", [
    ("grep", {"pattern": "x", "glob": "../*.py"}), ("glob", {"pattern": "../*.py"}),
    ("glob", {"pattern": "app/../../*.py"}),
])
def test_a_search_pattern_that_climbs_out_of_the_source_root_is_422(remote, token, operation, body):
    status, answer = remote(token, operation, body)

    assert status == 422 and answer["error"]["code"] == "invalid_request"


def test_a_refused_path_is_logged_as_an_error_with_its_path(remote, token, op_log):
    status, body = remote(token, "read", {"path": "../secrets.txt"})

    assert status == 422 and body["error"]["code"] == "invalid_request"
    assert op_log() == [{"op": "read", "result": "error", "error_code": "invalid_request",
                         "target_path": "../secrets.txt", "target_pattern": None, "bytes_processed": None}]


def test_content_the_file_encoding_cannot_hold_is_a_logged_422_that_stores_nothing(remote, source, token, op_log):
    status, body = remote(token, "write", {"path": "docs/x.md", "content": "\ud55c\uae00", "encoding": "ascii"})

    assert status == 422 and body["error"]["code"] == "invalid_request"
    assert op_log()[-1]["result"] == "error" and op_log()[-1]["error_code"] == "invalid_request"
    assert not (source.root / "docs/x.md").exists()


def test_read_by_line_range_of_an_empty_file_is_an_empty_window(remote, source, token):
    source.put("empty.py", "")

    status, body = remote(token, "read", {"path": "empty.py", "start_line": 1, "end_line": 5})

    assert status == 200 and body["content"] == "" and body["total_lines"] == 0 and body["eof"] is True


def test_read_by_line_range_keeps_multibyte_lines_whole(remote, source, token):
    source.put("kor.txt", "".join(KOREAN_LINE.format(number) for number in range(1, 21)))

    status, body = remote(token, "read", {"path": "kor.txt", "start_line": 5, "end_line": 7})

    assert status == 200 and body["content"] == "".join(KOREAN_LINE.format(number) for number in range(5, 8))
    assert body["returned_bytes"] == len(body["content"].encode("utf-8"))


def test_read_by_line_range_of_a_large_file_returns_only_that_window(remote, source, token, op_log):
    text = numbered(20000)
    source.put("huge.txt", text)

    status, body = remote(token, "read", {"path": "huge.txt", "start_line": 10000, "end_line": 10050})

    assert status == 200 and body["size"] == len(text.encode("utf-8")) and body["total_lines"] == 20000
    assert body["content"].count("\n") == 51 and body["content"].startswith("line 10000\n")
    assert body["returned_bytes"] < body["size"] // 100
    assert op_log()[-1]["bytes_processed"] == body["returned_bytes"]


@pytest.mark.parametrize("fields", [{"start_lin": 1, "end_lin": 5}, {"start_line": 1, "bogus": True}])
def test_a_misspelled_selector_is_422_and_never_a_whole_file_read(remote, source, token, fields):
    source.put("big.txt", numbered(50))

    status, body = remote(token, "read", {"path": "big.txt", **fields})

    assert status == 422 and body["error"]["details"]["reason"] == "unknown_field"
    assert body["error"]["details"]["fields"] == sorted(set(fields) - {"start_line"})


def test_read_accepts_every_documented_field_together(remote, token):
    status, body = remote(token, "read", {"path": "app/main.py", "max_bytes": 10, "offset": 0, "length": 5,
                                          "encoding": "utf-8"})

    assert status == 200 and body["returned_bytes"] == 5


@pytest.fixture
def committed(source):
    """``big.py`` committed with 100 lines, then edited in the working tree (so the two disagree)."""
    source.commit("big.py", numbered(100), "add big")
    source.put("big.py", "edited\n" + numbered(100))


@pytest.mark.parametrize("lines, content, first, last, eof", [
    ({"start_line": 10, "end_line": 12}, "line 10\nline 11\nline 12\n", 10, 12, False),
    ({"start_line": 99, "end_line": 500}, "line 99\nline 100\n", 99, 100, True),
    ({"start_line": 200, "end_line": 210}, "", 200, 199, True),
])
def test_read_of_a_commit_by_line_range_returns_the_committed_lines(remote, token, committed, op_log, lines, content,
                                                                    first, last, eof):
    status, body = remote(token, "read", {"path": "big.py", "ref": "HEAD", **lines})

    assert status == 200 and body["content"] == content and body["total_lines"] == 100
    assert (body["returned_start_line"], body["returned_end_line"], body["eof"]) == (first, last, eof)
    assert body["truncated"] is not eof and body["ref"] == "HEAD" and body["mode"] == "committed_tree"
    assert op_log()[-1]["bytes_processed"] == len(content.encode("utf-8"))


def test_the_same_line_range_without_a_ref_reads_the_working_tree(remote, token, committed):
    status, body = remote(token, "read", {"path": "big.py", "start_line": 1, "end_line": 2})

    assert status == 200 and body["content"] == "edited\nline 1\n" and "ref" not in body


@pytest.mark.parametrize("selector, reason", [
    ({"start_line": 3, "end_line": 2}, "invalid_line_range"), ({"start_line": 3}, "invalid_line_range"),
    ({"start_line": 1, "end_line": 2, "offset": 0}, "line_and_byte_selector"),
])
def test_a_bad_line_selector_of_a_commit_read_is_422(remote, token, committed, selector, reason):
    status, body = remote(token, "read", {"path": "big.py", "ref": "HEAD", **selector})

    assert status == 422 and body["error"]["details"]["reason"] == reason
