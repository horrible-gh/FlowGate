"""``read``, ``stat``, ``grep`` and ``glob`` with ``ref``: the committed tree, whatever the working tree holds."""
import pytest


@pytest.fixture
def token(source):
    return source.grant(["read", "grep"])


@pytest.mark.parametrize("ref", ["HEAD", "origin/main"])
def test_every_search_and_read_with_a_ref_sees_the_committed_tree_and_not_the_edit(remote, source, token, ref):
    source.git("update-ref", "refs/remotes/origin/main", "HEAD")
    source.put("shared.txt", "dirty working value\n")

    working = [remote(token, "read", {"path": "shared.txt"})[1]["content"],
               remote(token, "grep", {"pattern": "dirty working"})[1]["matches"]]
    read = remote(token, "read", {"path": "shared.txt", "ref": ref})
    grep = remote(token, "grep", {"pattern": "base", "ref": ref})
    glob = remote(token, "glob", {"pattern": "*.txt", "ref": ref})
    stat = remote(token, "stat", {"path": "shared.txt", "ref": ref})

    assert working[0] == "dirty working value\n" and len(working[1]) == 1
    assert read[0] == 200 and read[1]["content"] == "base\n" and read[1]["mode"] == "committed_tree"
    assert grep[1]["matches"] == [{"file": "shared.txt", "line": 1, "text": "base"}]
    assert glob[1]["paths"] == ["shared.txt"] and glob[1]["mode"] == "committed_tree"
    assert (stat[1]["exists"], stat[1]["type"], stat[1]["size"]) == (True, "file", len(b"base\n"))


@pytest.mark.parametrize("pattern, expected", [
    ("--totally-bogus-flag-xyz", []),
    ("-zzz", []),
    ("--flag-x", [{"file": "notes.txt", "line": 2, "text": "use --flag-x here"}]),
    ("-i", [{"file": "notes.txt", "line": 1, "text": "run with -i first"}]),
])
def test_a_ref_grep_pattern_that_starts_with_a_dash_is_a_pattern_and_never_a_git_option(
        remote, source, token, pattern, expected):
    source.commit("notes.txt", "run with -i first\nuse --flag-x here\n", "notes with dashes")

    status, body = remote(token, "grep", {"pattern": pattern, "ref": "HEAD"})

    assert status == 200 and body["matches"] == expected and body["truncated"] is False


def test_a_ref_grep_can_ignore_case_and_stops_at_max_results(remote, source, token):
    folded = remote(token, "grep", {"pattern": "todo", "ref": "HEAD", "ignore_case": True})
    exact = remote(token, "grep", {"pattern": "todo", "ref": "HEAD"})
    limited = remote(token, "grep", {"pattern": "TODO", "ref": "HEAD", "max_results": 1})

    assert folded[0] == exact[0] == limited[0] == 200
    assert len(folded[1]["matches"]) == 2 and exact[1]["matches"] == []
    assert len(limited[1]["matches"]) == 1 and limited[1]["truncated"] is True and limited[1]["total"] == 2


def test_a_ref_search_can_be_limited_to_a_folder_and_a_glob(remote, source, token):
    inside = remote(token, "grep", {"pattern": "TODO", "ref": "HEAD", "path": "docs"})
    globbed = remote(token, "grep", {"pattern": "TODO", "ref": "HEAD", "glob": "*.py"})
    listed = remote(token, "glob", {"pattern": "*.md", "ref": "HEAD", "path": "docs"})

    assert [hit["file"] for hit in inside[1]["matches"]] == ["docs/readme.md"]
    assert [hit["file"] for hit in globbed[1]["matches"]] == ["app/main.py"]
    assert listed[1]["paths"] == ["docs/readme.md"]


def test_a_ref_read_needs_the_same_scope_as_the_working_tree_read(remote, source):
    only_grep = source.grant(["grep"])

    read = remote(only_grep, "read", {"path": "shared.txt", "ref": "HEAD"})
    grep = remote(only_grep, "grep", {"pattern": "base", "ref": "HEAD"})

    assert read[0] == 403 and grep[0] == 200
