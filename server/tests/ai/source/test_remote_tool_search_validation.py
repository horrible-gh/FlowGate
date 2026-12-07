"""``grep`` and ``glob`` over the working tree, the request shapes every operation refuses, and the tool-debris rule."""
import pytest

from flowgate.ai.source import path_exclusion_rules as rules


@pytest.fixture
def token(source):
    return source.grant(["read", "write", "grep", "remove"])


def test_grep_finds_lines_with_file_line_and_text(api_client, source, token):
    response = api_client(token=token).post("/api/v1/remote/grep", json={"pattern": "TODO"})

    body = response.json()
    assert response.status_code == 200 and body["op"] == "grep" and body["truncated"] is False
    assert sorted((hit["file"], hit["line"], hit["text"]) for hit in body["matches"]) == [
        ("app/main.py", 2, "# TODO: validate"), ("docs/readme.md", 2, "TODO later")]


def test_grep_can_ignore_case_and_stay_inside_a_folder_and_glob(remote, source, token):
    folded = remote(token, "grep", {"pattern": "todo", "ignore_case": True})[1]
    exact = remote(token, "grep", {"pattern": "todo"})[1]
    inside = remote(token, "grep", {"pattern": "TODO", "path": "docs"})[1]
    globbed = remote(token, "grep", {"pattern": "TODO", "glob": "**/*.py"})[1]

    assert len(folded["matches"]) == 2 and exact["matches"] == []
    assert [hit["file"] for hit in inside["matches"]] == ["docs/readme.md"]
    assert [hit["file"] for hit in globbed["matches"]] == ["app/main.py"]


def test_grep_stops_at_max_results_and_says_so(remote, source, token):
    status, body = remote(token, "grep", {"pattern": "TODO", "max_results": 1})

    assert status == 200 and len(body["matches"]) == 1 and body["truncated"] is True


def test_grep_does_not_look_into_tool_folders_or_the_repository_data(remote, source, token):
    source.put("node_modules/pkg/index.js", "TODO in debris\n")
    source.put("__pycache__/x.txt", "TODO in cache\n")

    body = remote(token, "grep", {"pattern": "TODO"})[1]

    assert {hit["file"] for hit in body["matches"]} == {"app/main.py", "docs/readme.md"}


def test_glob_lists_matching_paths_in_order_and_below_a_folder(api_client, source, token):
    response = api_client(token=token).post("/api/v1/remote/glob", json={"pattern": "**/*.md"})
    inside = api_client(token=token).post("/api/v1/remote/glob", json={"pattern": "*.py", "path": "app"})

    assert response.status_code == 200 and response.json()["paths"] == ["docs/readme.md"]
    assert inside.status_code == 200 and inside.json()["paths"] == ["app/main.py"]


def test_glob_skips_tool_folders(remote, source, token):
    source.put("node_modules/pkg/index.js", "x")

    status, body = remote(token, "glob", {"pattern": "**/*.js"})

    assert status == 200 and body["paths"] == []


def test_stat_reports_a_file_a_folder_and_a_missing_path(api_client, source, token):
    caller = api_client(token=token)

    file_answer = caller.post("/api/v1/remote/stat", json={"path": "shared.txt"})
    folder_answer = caller.post("/api/v1/remote/stat", json={"path": "docs"})
    missing_answer = caller.post("/api/v1/remote/stat", json={"path": "nothing.txt"})

    assert file_answer.status_code == 200 and file_answer.json()["type"] == "file"
    assert file_answer.json()["size"] == 5 and file_answer.json()["exists"] is True
    assert folder_answer.json()["type"] == "dir"
    assert missing_answer.status_code == 200 and missing_answer.json()["exists"] is False


@pytest.mark.parametrize("operation, body", [
    ("read", {}), ("read", {"path": 5}), ("read", {"path": ""}), ("read", {"path": "a", "max_bytes": -1}),
    ("read", {"path": "a", "offset": True}), ("read", {"path": "a", "encoding": "no-such-codec"}),
    ("grep", {}), ("grep", {"pattern": "("}), ("grep", {"pattern": "a", "ignore_case": "yes"}),
    ("grep", {"pattern": "a", "max_results": -2}), ("glob", {}), ("glob", {"pattern": 5}),
    ("stat", {}), ("write", {}), ("write", {"path": "a"}), ("write", {"path": "a", "content": "x", "mode": "other"}),
    ("patch", {"path": "a", "old_string": "", "new_string": "x"}), ("patch", {"path": "a", "old_string": "x"}),
    ("patch", {"path": "a", "old_string": "x", "new_string": "y", "replace_all": "all"}),
])
def test_a_request_with_a_missing_or_mistyped_field_is_422(remote, token, operation, body):
    status, answer = remote(token, operation, body)

    assert status == 422 and answer["error"]["code"] == "invalid_request"


def test_a_field_the_operation_does_not_know_is_422_and_names_it(remote, token):
    status, body = remote(token, "read", {"path": "shared.txt", "bogus": 1})

    assert status == 422 and body["error"]["details"] == {"reason": "unknown_field", "fields": ["bogus"]}


def test_an_unknown_operation_is_refused(remote, token):
    status, body = remote(token, "format_disk", {})

    assert status == 422 and body["error"]["code"] == "invalid_request"


def test_a_call_without_a_token_is_401(api_client):
    response = api_client().post("/api/v1/remote/read", json={"path": "shared.txt"})

    assert response.status_code == 401


@pytest.mark.parametrize("path, reason", [
    ("src/app.py", None), ("README.md", None), (".gitignore", None), (".github/workflows/ci.yml", None),
    (".git/config", "dot_toplevel"), (".env", "dot_toplevel"), ("", "empty_path"), ("./", "empty_path"),
    ("server/.test-tmp-0313/x.py", "dot_directory"), ("client/src/.eslintrc.json", None),
    ("node_modules/a/b.js", "tool_directory"), ("pkg/__pycache__/x.py", "tool_directory"),
    ("pytest-cache-files-ab/x", "tool_directory"), ("data/app.db", "generated_file"),
    ("x/y.PYC", "generated_file"), ("logs/run.log", "generated_file"),
])
def test_tool_debris_is_told_from_work_by_one_rule(path, reason):
    assert rules.exclusion_reason(path) == reason
    assert rules.is_excluded_path(path) is (reason is not None)


def test_paths_are_compared_without_empty_and_current_folder_segments():
    assert rules.normalize_repo_path("./a//b/./c") == "a/b/c"
    assert rules.normalize_repo_path("a\\b") == "a/b"
    assert rules.partition_paths(["a.py", "x/node_modules/y.js", "b.log", "c.md"]) == (
        ["a.py", "c.md"], ["x/node_modules/y.js", "b.log"])
