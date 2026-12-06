"""``POST /remote/diff``, ``log`` and ``show``: output caps, the ``side`` selector, field checks and read-only use."""
import pytest

from flowgate.ai.source.tools import registry

CAP = 1024 * 1024
BIG_LINES = 20000
BIG_TEXT = ("x" * 79 + "\n") * BIG_LINES      # 1.6 MB: above the 1 MiB response cap


@pytest.fixture
def token(source):
    return source.grant(["read"])


@pytest.fixture
def topic(source):
    """``topic`` is one commit ahead of ``main`` (which has not moved since the first commit)."""
    base = source.git("rev-parse", "HEAD")
    source.git("checkout", "-q", "-b", "topic")
    head = source.commit("topic.txt", "from topic\n", "topic: add the topic file")
    source.git("checkout", "-q", "main")
    return base, head


@pytest.fixture
def big_topic(source):
    """``topic`` holds one commit that adds a file larger than the response cap."""
    source.git("checkout", "-q", "-b", "topic")
    sha = source.commit("big.txt", BIG_TEXT, "topic: add a big file")
    source.git("checkout", "-q", "main")
    return sha


def test_diff_over_the_response_cap_is_cut_and_marked_truncated(remote, token, big_topic, op_log):
    status, body = remote(token, "diff", {"target_ref": "topic"})

    assert status == 200 and body["truncated"] is True
    assert body["returned_bytes"] == CAP and len(body["patch"].encode("utf-8")) == CAP
    assert body["patch"].startswith("diff --git a/big.txt b/big.txt")
    assert op_log()[-1]["bytes_processed"] == CAP


def test_show_over_the_response_cap_cuts_the_patch_but_keeps_the_file_list(remote, token, big_topic):
    status, body = remote(token, "show", {"sha": big_topic})

    assert status == 200 and body["truncated"] is True and body["returned_bytes"] == CAP
    assert len(body["patch"].encode("utf-8")) == CAP
    assert body["files"] == [{"path": "big.txt", "insertions": BIG_LINES, "deletions": 0}]


def test_show_reports_every_file_of_a_commit_with_its_author_and_patch(remote, source, token, op_log):
    base = source.git("rev-parse", "HEAD")
    source.put("shared.txt", "base\nhead-only\n")
    source.put("head.txt", "head file\nsecond line\n")
    source.git("add", "-A")
    source.git("commit", "-m", "head intent")
    sha = source.git("rev-parse", "HEAD")

    status, body = remote(token, "show", {"sha": sha})

    assert status == 200 and body["sha"] == sha and body["parents"] == [base] and body["subject"] == "head intent"
    assert (body["author_name"], body["author_email"]) == ("T", "t@t")
    assert {item["path"]: item for item in body["files"]} == {
        "head.txt": {"path": "head.txt", "insertions": 2, "deletions": 0},
        "shared.txt": {"path": "shared.txt", "insertions": 1, "deletions": 0},
    }
    assert "+head-only" in body["patch"] and "+second line" in body["patch"] and body["truncated"] is False
    assert op_log()[-1]["bytes_processed"] == len(body["patch"].encode("utf-8"))


def test_show_of_the_first_commit_carries_its_whole_patch(remote, source, token):
    first = source.git("rev-parse", "HEAD")
    source.commit("later.txt", "later\n", "second")

    status, body = remote(token, "show", {"sha": first})

    assert status == 200 and body["parents"] == []
    assert "+++ b/shared.txt" in body["patch"] and "+base" in body["patch"] and body["patch"] != ""


@pytest.mark.parametrize("sha", ["--upload-pack=evil", "HEAD~1", "abc/../secret"])
def test_show_with_an_option_or_revision_expression_is_422_before_git_runs(remote, token, topic, sha):
    status, body = remote(token, "show", {"sha": sha})

    assert status == 422 and body["error"]["details"] == {"reason": "invalid_sha"}


def test_log_without_side_is_the_target_side(remote, token, topic):
    default_status, default = remote(token, "log", {"target_ref": "topic"})
    explicit_status, explicit = remote(token, "log", {"target_ref": "topic", "side": "target"})

    assert default_status == explicit_status == 200 and default["side"] == "target"
    for key in ("commits", "side", "merge_base", "total", "truncated"):
        assert explicit[key] == default[key]


def test_diff_and_log_can_be_limited_to_a_path_among_several_changed_files(remote, source, token):
    source.git("checkout", "-q", "-b", "topic")
    source.commit("one.txt", "one\n", "topic: one")
    source.commit("two.txt", "two\n", "topic: two")
    source.git("checkout", "-q", "main")

    diff_status, diff = remote(token, "diff", {"target_ref": "topic", "path": "one.txt"})
    log_status, log = remote(token, "log", {"target_ref": "topic", "path": "two.txt"})

    assert diff_status == log_status == 200
    assert "+++ b/one.txt" in diff["patch"] and "two.txt" not in diff["patch"]
    assert [c["subject"] for c in log["commits"]] == ["topic: two"]


@pytest.mark.parametrize("operation, body, fields", [
    ("diff", {"target_ref": "topic", "side": "head"}, ["side"]),
    ("log", {"target_ref": "topic", "bogus": 1}, ["bogus"]),
    ("merge_preview", {"target_ref": "topic", "path": "shared.txt"}, ["path"]),
    ("show", {"sha": "abcd1234", "side": "head"}, ["side"]),
])
def test_a_field_the_git_operation_does_not_take_is_422_and_named(remote, token, topic, operation, body, fields):
    status, answer = remote(token, operation, body)

    assert status == 422 and answer["error"]["details"] == {"reason": "unknown_field", "fields": fields}


@pytest.mark.parametrize("operation", ["diff", "log", "merge_preview"])
def test_a_target_ref_that_does_not_exist_is_503_git_error(remote, token, topic, operation):
    status, body = remote(token, operation, {"target_ref": "nosuchbranch"})

    assert status == 503 and body["error"]["code"] == "unavailable"
    assert body["error"]["details"]["reason"] == "git_error"


@pytest.mark.parametrize("operation", ["diff", "log"])
@pytest.mark.parametrize("escape", ["../secret", "/abs/secret"])
def test_a_path_outside_the_source_root_is_422_for_diff_and_log(remote, token, topic, operation, escape):
    status, body = remote(token, operation, {"target_ref": "topic", "path": escape})

    assert status == 422 and body["error"]["code"] == "invalid_request"


@pytest.mark.parametrize("operation, body", [
    ("read", {"path": "shared.txt", "encoding": "not-a-real-codec"}),
    ("write", {"path": "shared.txt", "content": "x", "encoding": "not-a-real-codec"}),
])
def test_an_unknown_encoding_is_422_for_read_and_write(remote, source, operation, body):
    status, answer = remote(source.grant(["read", "write"]), operation, body)

    assert status == 422 and answer["error"]["code"] == "invalid_request"
    assert source.get("shared.txt") == b"base\n"


def test_inspecting_history_leaves_head_index_and_worktree_untouched(remote, source, token, topic):
    head_before = source.git("rev-parse", "HEAD")

    for operation, body in [("diff", {"target_ref": "topic"}), ("log", {"target_ref": "topic", "side": "head"}),
                            ("log", {"target_ref": "topic"}), ("show", {"sha": topic[1]})]:
        assert remote(token, operation, body)[0] == 200

    assert source.git("rev-parse", "HEAD") == head_before
    assert source.git("status", "--porcelain") == ""
    assert source.git("branch", "--show-current") == "main"


@pytest.mark.parametrize("operation", ["diff", "log", "show"])
def test_a_history_answer_never_carries_a_continuation(remote, token, topic, operation):
    body = {"sha": topic[1]} if operation == "show" else {"target_ref": "topic"}

    status, answer = remote(token, operation, body)

    assert status == 200 and "continuation" not in answer


def test_the_help_catalog_lists_side_for_log_only_and_sha_for_show(source):
    def names(operation):
        detail = registry.build_tool_detail(operation, "en", "http://localhost/flowgate/api/v1")
        return {item["name"] for item in detail["request_fields"]}

    assert "side" in names("log") and "side" not in names("diff")
    assert "sha" in names("show") and "side" not in names("show")
