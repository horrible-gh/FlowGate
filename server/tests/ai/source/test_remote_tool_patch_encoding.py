"""``patch`` and ``stat`` details: byte order mark, line endings, encodings, history and the stat -> read -> patch walk."""
import pytest

BOM = b"\xef\xbb\xbf"
KOREAN = "\ud55c\uae00"


@pytest.fixture
def token(source):
    return source.grant(["read", "write", "grep", "remove"])


@pytest.mark.parametrize("old, new, expected", [
    ("beta", "gamma", BOM + b"alpha\ngamma\n"),
    ("alpha", "omega", BOM + b"omega\nbeta\n"),
    ("alpha\n", "", BOM + b"beta\n"),
])
def test_patch_keeps_a_leading_byte_order_mark_and_every_other_byte(remote, source, token, old, new, expected):
    raw = BOM + b"alpha\nbeta\n"
    source.put("bom.txt", raw)

    status, body = remote(token, "patch", {"path": "bom.txt", "old_string": old, "new_string": new})

    assert status == 200 and body["size_before"] == len(raw) and body["eol"] == "lf"
    assert source.get("bom.txt") == expected and body["size_after"] == len(expected)


def test_patch_matches_lf_text_in_a_crlf_file_that_starts_with_a_byte_order_mark(remote, source, token):
    source.put("bom-win.txt", BOM + b"a\r\nb\r\nc\r\n")

    status, body = remote(token, "patch", {"path": "bom-win.txt", "old_string": "a\nb", "new_string": "a\nz"})

    assert status == 200 and body["eol"] == "crlf" and body["eol_normalized"] is True
    assert source.get("bom-win.txt") == BOM + b"a\r\nz\r\nc\r\n"


@pytest.mark.parametrize("old, new, normalized, expected", [
    ("a\nb", "a\nx\ny", True, b"a\r\nx\r\ny\r\nc\r\n"),
    ("a\r\nb", "a\r\nz", False, b"a\r\nz\r\nc\r\n"),
])
def test_patch_in_a_crlf_file_keeps_crlf_for_what_it_inserts(remote, source, token, old, new, normalized, expected):
    source.put("win.txt", b"a\r\nb\r\nc\r\n")

    status, body = remote(token, "patch", {"path": "win.txt", "old_string": old, "new_string": new})

    assert status == 200 and body["eol"] == "crlf" and body["eol_normalized"] is normalized
    assert source.get("win.txt") == expected


def test_patch_replace_all_in_a_crlf_file_converts_every_match(remote, source, token):
    source.put("win.txt", b"a\r\nb\r\na\r\nb\r\n")

    status, body = remote(token, "patch", {"path": "win.txt", "old_string": "a\nb", "new_string": "x\ny",
                                           "replace_all": True})

    assert status == 200 and body["replacements"] == 2 and body["eol_normalized"] is True
    assert source.get("win.txt") == b"x\r\ny\r\nx\r\ny\r\n"


def test_patch_in_a_mixed_line_ending_file_does_not_guess_which_newline_was_meant(remote, source, token):
    source.put("mixed.txt", b"a\r\nb\nc\r\n")

    status, body = remote(token, "patch", {"path": "mixed.txt", "old_string": "a\nb", "new_string": "a\nz"})

    assert status == 404 and body["error"]["details"]["reason"] == "no_match"
    assert source.get("mixed.txt") == b"a\r\nb\nc\r\n"


def test_patch_of_one_line_in_a_mixed_file_leaves_the_other_endings_alone(remote, source, token):
    source.put("mixed.txt", b"a\r\nb\nc\r\n")

    status, body = remote(token, "patch", {"path": "mixed.txt", "old_string": "c", "new_string": "d"})

    assert status == 200 and body["eol"] == "mixed" and body["eol_normalized"] is False
    assert source.get("mixed.txt") == b"a\r\nb\nd\r\n"


def test_patch_reads_and_writes_the_asked_encoding(remote, source, token):
    source.put("legacy.txt", (KOREAN + " one\n").encode("cp949"))

    status, body = remote(token, "patch", {"path": "legacy.txt", "old_string": "one", "new_string": "two",
                                           "encoding": "cp949"})

    assert status == 200 and body["encoding"] == "cp949"
    assert source.get("legacy.txt") == (KOREAN + " two\n").encode("cp949")


def test_patch_text_the_file_encoding_cannot_hold_is_422_and_changes_nothing(remote, source, token, op_log):
    source.put("plain.txt", b"plain\n")

    status, body = remote(token, "patch", {"path": "plain.txt", "old_string": "plain", "new_string": KOREAN,
                                           "encoding": "ascii"})

    assert status == 422 and body["error"]["code"] == "invalid_request"
    assert source.get("plain.txt") == b"plain\n" and not (source.root / "plain.txt.flowgate-patch.tmp").exists()
    assert op_log()[-1]["result"] == "error"


@pytest.mark.parametrize("fields", [
    {"old_string": "import sys", "new_string": 1}, {"old_string": "import sys", "new_string": None},
    {"old_string": "import sys", "new_string": "x", "encoding": "no-such-encoding"},
    {"old_string": "import sys", "new_string": "x", "encoding": 8},
])
def test_patch_with_a_bad_field_is_422_and_changes_nothing(remote, source, token, fields):
    before = source.get("app/main.py")

    status, body = remote(token, "patch", {"path": "app/main.py", **fields})

    assert status == 422 and body["error"]["code"] == "invalid_request"
    assert source.get("app/main.py") == before


def test_patch_without_a_path_is_422(remote, token):
    status, body = remote(token, "patch", {"old_string": "import sys", "new_string": "x"})

    assert status == 422 and body["error"]["code"] == "invalid_request"


def test_a_patch_is_logged_names_the_report_and_tells_explorer_screens_to_refresh(remote, source, op_log, event_sink):
    event_sink.subscribe(source.owner["user_id"])
    token = source.grant(["write"], report_doc_id="flow.none.0001.0099-TR")

    status, body = remote(token, "patch", {"path": "app/main.py", "old_string": "print('hi')",
                                           "new_string": "print('yo')"})

    assert status == 200
    assert body["continuation"]["next_action"] == "write_report"
    assert body["continuation"]["report_doc_id"] == "flow.none.0001.0099-TR"
    assert op_log() == [{"op": "patch", "result": "success", "error_code": None, "target_path": "app/main.py",
                         "target_pattern": None, "bytes_processed": body["size_after"]}]
    refreshes = [event for event in event_sink.drain() if event.event_type == "file_explorer_refresh"]
    assert [event.payload for event in refreshes] == [{"operation": "patch", "source": "remote_worker"}]


def test_a_failed_patch_has_no_completion_note_and_no_screen_refresh(remote, source, op_log, event_sink):
    event_sink.subscribe(source.owner["user_id"])
    token = source.grant(["write"], report_doc_id="flow.none.0001.0099-TR")

    status, body = remote(token, "patch", {"path": "app/main.py", "old_string": "nowhere at all", "new_string": "x"})

    assert status == 404 and "continuation" not in body
    assert op_log()[-1]["result"] == "not_found"
    assert "file_explorer_refresh" not in event_sink.types()


def test_stat_changes_nothing_and_adds_no_completion_note(remote, source, token, event_sink):
    event_sink.subscribe(source.owner["user_id"])

    status, body = remote(token, "stat", {"path": "app/main.py"})

    assert status == 200 and "continuation" not in body
    assert "file_explorer_refresh" not in event_sink.types()


def test_stat_then_a_read_of_the_tail_then_a_patch_of_it(remote, source, token):
    source.put("app/big.py", "# header\n" + "filler\n" * 50 + "TARGET = 1\n")

    _, meta = remote(token, "stat", {"path": "app/big.py"})
    _, window = remote(token, "read", {"path": "app/big.py", "offset": meta["size"] - 11, "length": 11})
    status, patched = remote(token, "patch", {"path": "app/big.py", "old_string": window["content"].strip(),
                                              "new_string": "TARGET = 2", "base_sha256": window["source_sha256"]})

    assert meta["exists"] is True and meta["binary"] is False
    assert window["content"] == "TARGET = 1\n" and window["eof"] is True
    assert status == 200 and patched["replacements"] == 1 and patched["size_before"] == meta["size"]
    assert source.get("app/big.py").endswith(b"TARGET = 2\n")
