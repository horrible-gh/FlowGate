"""The 413 ``too_large`` answer of ``write``, ``patch`` and the line-range ``read``: nothing is stored or returned."""
import pytest

LIMIT = 100 * 1024 * 1024
TOO_LARGE = {"result": "too_large", "error_code": "too_large", "bytes_processed": None}


@pytest.fixture
def token(source):
    return source.grant(["read", "write", "grep", "remove"])


@pytest.mark.parametrize("mode, path, before", [
    ("overwrite", "shared.txt", b"base\n"),
    ("append", "shared.txt", b"base\n"),
    ("create", "docs/big.md", None),
])
def test_write_over_the_limit_is_413_and_stores_nothing(remote, source, token, op_log, mode, path, before):
    status, body = remote(token, "write", {"path": path, "content": "a" * (LIMIT + 1), "mode": mode})

    assert status == 413 and body["ok"] is False and body["op"] == "write"
    assert body["error"]["code"] == "too_large" and "continuation" not in body
    if before is None:
        assert not (source.root / path).exists()
    else:
        assert source.get(path) == before
    assert op_log() == [{"op": "write", "target_path": path, "target_pattern": None, **TOO_LARGE}]


def test_patch_whose_result_is_over_the_limit_is_413_and_writes_nothing(remote, source, token, op_log):
    source.put("grow.txt", "a" * 60_000)

    status, body = remote(token, "patch", {"path": "grow.txt", "old_string": "a", "new_string": "b" * 1_800,
                                           "replace_all": True})

    assert status == 413 and body["ok"] is False and body["op"] == "patch"
    assert body["error"]["code"] == "too_large" and "continuation" not in body
    assert source.get("grow.txt") == b"a" * 60_000
    assert not (source.root / "grow.txt.flowgate-patch.tmp").exists()
    assert op_log() == [{"op": "patch", "target_path": "grow.txt", "target_pattern": None, **TOO_LARGE}]


def test_read_by_line_range_of_a_file_over_the_limit_is_413(remote, source, token, op_log):
    with open(source.root / "big.txt", "wb") as handle:
        handle.truncate(LIMIT + 1)

    status, body = remote(token, "read", {"path": "big.txt", "start_line": 1, "end_line": 2})

    assert status == 413 and body["error"]["code"] == "too_large" and "content" not in body
    assert op_log() == [{"op": "read", "target_path": "big.txt", "target_pattern": None, **TOO_LARGE}]


def test_read_window_over_the_limit_is_413_whatever_the_file_size(remote, token, op_log):
    status, body = remote(token, "read", {"path": "app/main.py", "length": LIMIT + 1})

    assert status == 413 and body["error"]["code"] == "too_large"
    assert op_log()[-1]["result"] == "too_large"
