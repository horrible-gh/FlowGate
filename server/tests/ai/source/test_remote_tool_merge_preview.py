"""``POST /remote/merge_preview``: conflict list and its cap, the readable merge tree, and the read-only promise."""
import pytest

CONFLICT_CAP = 200


@pytest.fixture
def token(source):
    return source.grant(["read", "grep"])


@pytest.fixture
def conflicting(source):
    """``main`` and ``topic`` rewrite ``shared.txt`` differently; each also adds a file of its own."""
    source.git("checkout", "-q", "-b", "topic")
    source.put("target.txt", "target file\n")
    source.commit("shared.txt", "topic\n", "topic: change shared")
    source.git("checkout", "-q", "main")
    source.put("head.txt", "head file\n")
    source.commit("shared.txt", "main\n", "main: change shared")


def conflict_files(source, count):
    """``main`` and ``topic`` both rewrite ``count`` files of ``conf/``: every one of them conflicts."""
    names = [f"conf/c{number:03d}.txt" for number in range(count)]
    for name in names:
        source.put(name, "base\n")
    source.git("add", "-A")
    source.git("commit", "-m", "base files")
    source.git("checkout", "-q", "-b", "topic")
    for name in names:
        source.put(name, "topic\n")
    source.git("commit", "-q", "-am", "topic rewrites")
    source.git("checkout", "-q", "main")
    for name in names:
        source.put(name, "main\n")
    source.git("commit", "-q", "-am", "main rewrites")
    return set(names)


def test_a_conflict_lists_only_the_files_both_sides_changed(remote, source, token, conflicting):
    status, body = remote(token, "merge_preview", {"target_ref": "topic"})

    assert status == 200 and body["clean"] is False and body["conflicts"] == ["shared.txt"]
    assert body["truncated"] is False and body["target_ref"] == "topic"
    assert body["head"] == source.git("rev-parse", "main") and body["target_sha"] == source.git("rev-parse", "topic")


def test_conflicts_over_the_cap_are_cut_and_marked_truncated(remote, source, token):
    names = conflict_files(source, CONFLICT_CAP + 1)

    status, body = remote(token, "merge_preview", {"target_ref": "topic"})

    assert status == 200 and body["clean"] is False and body["truncated"] is True
    assert len(body["conflicts"]) == CONFLICT_CAP and set(body["conflicts"]) <= names


def test_a_few_conflicts_are_all_listed_and_not_marked_truncated(remote, source, token):
    names = conflict_files(source, 3)

    status, body = remote(token, "merge_preview", {"target_ref": "topic"})

    assert status == 200 and set(body["conflicts"]) == names and body["truncated"] is False


def test_the_merge_tree_shows_conflict_markers_and_each_side_is_readable_by_its_sha(remote, token, conflicting):
    preview = remote(token, "merge_preview", {"target_ref": "topic"})[1]

    views = {
        "merge_tree": preview["merge_tree"], "head": preview["head"], "target": preview["target_sha"],
        "base": preview["merge_base"],
    }
    answers = {name: remote(token, "read", {"path": "shared.txt", "ref": ref}) for name, ref in views.items()}

    assert all(status == 200 for status, _ in answers.values())
    merged = answers["merge_tree"][1]["content"]
    assert "<<<<<<<" in merged and "=======" in merged and ">>>>>>>" in merged
    assert answers["head"][1]["content"] == "main\n" and answers["target"][1]["content"] == "topic\n"
    assert answers["base"][1]["content"] == "base\n"


def test_the_merge_tree_of_a_conflict_can_be_searched_and_listed(remote, token, conflicting):
    tree = remote(token, "merge_preview", {"target_ref": "topic"})[1]["merge_tree"]

    grep_status, grep = remote(token, "grep", {"pattern": "^<<<<<<<", "ref": tree})
    glob_status, glob = remote(token, "glob", {"pattern": "*.txt", "ref": tree})

    assert grep_status == glob_status == 200
    assert [hit["file"] for hit in grep["matches"]] == ["shared.txt"]
    assert glob["paths"] == ["head.txt", "shared.txt", "target.txt"]


def test_a_preview_changes_nothing_in_the_checkout(remote, source, token, conflicting, op_log):
    head = source.git("rev-parse", "HEAD")

    status, body = remote(token, "merge_preview", {"target_ref": "topic"})

    assert status == 200 and "continuation" not in body
    assert source.git("rev-parse", "HEAD") == head and source.git("status", "--porcelain") == ""
    assert source.git("branch", "--show-current") == "main" and source.get("shared.txt") == b"main\n"
    assert not (source.root / ".git" / "MERGE_HEAD").exists()
    assert not (source.root / "target.txt").exists()
    assert op_log()[-1]["op"] == "merge_preview" and op_log()[-1]["result"] == "success"
