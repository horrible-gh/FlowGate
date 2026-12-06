"""``POST /remote/diff``, ``log``, ``show``, ``merge_preview`` and the committed-tree ``ref`` reads."""
import re
from types import SimpleNamespace

import pytest

HEX40 = re.compile(r"^[0-9a-f]{40}$")


@pytest.fixture
def token(source):
    return source.grant(["read", "grep"])


@pytest.fixture
def branches(source):
    """``main`` (checked out) and ``topic`` have each added one file since the first commit."""
    base = source.git("rev-parse", "HEAD")
    source.git("checkout", "-q", "-b", "topic")
    topic = source.commit("topic.txt", "from topic\n", "topic: add the topic file")
    source.git("checkout", "-q", "main")
    main = source.commit("main.txt", "from main\n", "main: add the main file")
    return SimpleNamespace(base=base, topic=topic, main=main)


@pytest.fixture
def conflicting(source):
    """``main`` and ``topic`` both rewrote ``shared.txt``."""
    source.git("checkout", "-q", "-b", "topic")
    source.commit("shared.txt", "topic\n", "topic: change shared")
    source.git("checkout", "-q", "main")
    source.commit("shared.txt", "main\n", "main: change shared")


def test_diff_shows_what_target_changed_since_the_merge_base(remote, token, branches):
    status, body = remote(token, "diff", {"target_ref": "topic"})

    assert status == 200 and body["op"] == "diff"
    assert body["merge_base"] == branches.base and body["target_ref"] == "topic" and body["truncated"] is False
    assert "+++ b/topic.txt" in body["patch"] and "+from topic" in body["patch"] and "main.txt" not in body["patch"]
    assert body["returned_bytes"] == len(body["patch"].encode("utf-8"))


def test_diff_can_be_limited_to_one_path(remote, token, branches):
    status, body = remote(token, "diff", {"target_ref": "topic", "path": "shared.txt"})

    assert status == 200 and body["patch"] == ""


def test_log_lists_the_commits_of_the_target_side_and_of_head_separately(remote, token, branches):
    target_status, target = remote(token, "log", {"target_ref": "topic"})
    head_status, head = remote(token, "log", {"target_ref": "topic", "side": "head"})

    assert target_status == head_status == 200
    assert target["commits"] == [{"sha": branches.topic, "subject": "topic: add the topic file"}]
    assert head["commits"] == [{"sha": branches.main, "subject": "main: add the main file"}]
    assert (target["side"], head["side"], target["total"]) == ("target", "head", 1)


def test_log_stops_at_max_count_and_says_so(remote, source, token, branches):
    source.git("checkout", "-q", "topic")
    second = source.commit("topic2.txt", "again\n", "topic: second")
    source.git("checkout", "-q", "main")

    status, body = remote(token, "log", {"target_ref": "topic", "max_count": 1})
    path_status, by_path = remote(token, "log", {"target_ref": "topic", "path": "topic.txt"})

    assert status == 200 and [c["sha"] for c in body["commits"]] == [second] and body["truncated"] is True
    assert path_status == 200 and [c["sha"] for c in by_path["commits"]] == [branches.topic]


def test_diff_and_log_without_a_target_ref_need_a_remote_base_the_repository_lacks(remote, token, branches):
    for operation in ("diff", "log", "merge_preview"):
        status, body = remote(token, operation, {})

        assert status == 503 and body["error"]["code"] == "unavailable"
        assert body["error"]["details"]["reason"] == "git_error"


@pytest.mark.parametrize("fields", [
    {"target_ref": "-x"}, {"target_ref": "a..b"}, {"target_ref": "a@{1}"}, {"target_ref": "has space"},
    {"target_ref": 5}, {"target_ref": ""},
])
def test_a_target_ref_that_could_be_an_option_or_expression_is_422(remote, token, branches, fields):
    for operation in ("diff", "log", "merge_preview"):
        status, body = remote(token, operation, fields)

        assert status == 422 and body["error"]["code"] == "invalid_request"


def test_a_path_that_is_not_text_is_422(remote, token, branches):
    for operation in ("diff", "log"):
        status, body = remote(token, operation, {"target_ref": "topic", "path": 5})

        assert status == 422 and body["error"]["code"] == "invalid_request"


@pytest.mark.parametrize("fields, reason", [
    ({"max_count": 0}, None), ({"max_count": -1}, None), ({"max_count": True}, None), ({"max_count": "3"}, None),
    ({"side": "both"}, "invalid_side"),
])
def test_log_with_a_bad_limit_or_side_is_422(remote, token, branches, fields, reason):
    status, body = remote(token, "log", {"target_ref": "topic", **fields})

    assert status == 422
    if reason:
        assert body["error"]["details"]["reason"] == reason


def test_show_returns_metadata_changed_files_and_patch_of_one_commit(remote, token, branches):
    full_status, full = remote(token, "show", {"sha": branches.topic})
    short_status, short = remote(token, "show", {"sha": branches.topic[:8]})

    assert full_status == short_status == 200 and short["sha"] == full["sha"] == branches.topic
    assert full["parents"] == [branches.base] and full["subject"] == "topic: add the topic file"
    assert full["files"] == [{"path": "topic.txt", "insertions": 1, "deletions": 0}]
    assert "+from topic" in full["patch"] and full["truncated"] is False
    assert full["author_name"] and full["author_email"] and full["author_date"]


def test_show_of_the_first_commit_has_no_parents(remote, token, branches):
    status, body = remote(token, "show", {"sha": branches.base})

    assert status == 200 and body["parents"] == [] and body["subject"] == "init"
    assert sorted(item["path"] for item in body["files"]) == ["app/main.py", "docs/readme.md", "shared.txt"]


def test_show_of_a_commit_that_does_not_exist_is_404(remote, token, branches):
    status, body = remote(token, "show", {"sha": "deadbeef" * 5})

    assert status == 404 and body["error"]["code"] == "not_found"
    assert body["error"]["details"]["reason"] == "not_found"


@pytest.mark.parametrize("sha", [None, 5, "", "xyz", "abc", "HEAD", "-p", "main^", "a" * 65])
def test_show_with_something_that_is_not_a_commit_id_is_422(remote, token, branches, sha):
    status, body = remote(token, "show", {"sha": sha})

    assert status == 422 and body["error"]["details"]["reason"] == "invalid_sha"


def test_merge_preview_of_independent_changes_is_clean_and_changes_nothing(remote, source, token, branches):
    status, body = remote(token, "merge_preview", {"target_ref": "topic"})

    assert status == 200 and body["clean"] is True and body["conflicts"] == []
    assert body["head"] == branches.main and body["target_sha"] == branches.topic
    assert body["merge_base"] == branches.base and HEX40.match(body["merge_tree"])
    assert source.git("rev-parse", "HEAD") == branches.main and source.git("status", "--porcelain") == ""
    assert not (source.root / "topic.txt").exists()


def test_merge_preview_names_the_files_that_conflict(remote, token, conflicting):
    status, body = remote(token, "merge_preview", {"target_ref": "topic"})

    assert status == 200 and body["clean"] is False and body["conflicts"] == ["shared.txt"]
    assert body["truncated"] is False


def test_the_merge_tree_of_a_preview_can_be_read_as_a_committed_tree(remote, token, branches):
    tree = remote(token, "merge_preview", {"target_ref": "topic"})[1]["merge_tree"]

    both, body = remote(token, "glob", {"pattern": "*.txt", "ref": tree})
    read_status, read = remote(token, "read", {"path": "topic.txt", "ref": tree})

    assert both == 200 and body["paths"] == ["main.txt", "shared.txt", "topic.txt"] and body["mode"] == "committed_tree"
    assert read_status == 200 and read["content"] == "from topic\n" and read["mode"] == "committed_tree"


def test_ref_reads_show_the_committed_tree_and_not_the_working_tree(remote, source, token, branches):
    source.put("main.txt", "edited but not committed\n")

    read_status, read = remote(token, "read", {"path": "main.txt", "ref": "HEAD"})
    stat_status, stat = remote(token, "stat", {"path": "topic.txt", "ref": "topic"})
    absent_status, absent = remote(token, "stat", {"path": "topic.txt", "ref": "HEAD"})
    grep_status, grep = remote(token, "grep", {"pattern": "from", "ref": "topic"})

    assert read_status == 200 and read["content"] == "from main\n" and read["ref"] == "HEAD"
    assert (stat_status, stat["exists"], stat["type"], stat["size"]) == (200, True, "file", 11)
    assert absent_status == 200 and absent["exists"] is False
    assert grep_status == 200 and {hit["file"] for hit in grep["matches"]} == {"topic.txt"}


def test_ref_reads_of_a_missing_file_or_ref_are_refused(remote, token, branches):
    missing_file, _ = remote(token, "read", {"path": "absent.txt", "ref": "topic"})
    missing_ref, _ = remote(token, "read", {"path": "shared.txt", "ref": "nosuchbranch"})
    glob_ref, glob = remote(token, "glob", {"pattern": "*", "ref": "nosuchbranch"})

    assert missing_file == 404 and missing_ref == 404
    assert glob_ref == 503 and glob["error"]["code"] == "unavailable"


@pytest.mark.parametrize("ref", ["-p", "a..b", "x@{1}", "two words", 5])
def test_a_ref_that_could_be_an_option_is_422(remote, token, ref):
    status, body = remote(token, "read", {"path": "shared.txt", "ref": ref})

    assert status == 422 and body["error"]["code"] == "invalid_request"
