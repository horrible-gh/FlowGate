"""Changes and file diff of a Flow against its own work base, before and after it was merged there."""
import pytest

from testkit import git
from testkit.seed import delivery_gate, flow_workflow

PARENT = "feature/next"


def commit(folder, **files):
    """Commit ``name=content`` for ``name.txt`` files; ``None`` deletes the file."""
    for name, content in files.items():
        path = folder / f"{name}.txt"
        if content is None:
            path.unlink()
        else:
            path.write_text(content, encoding="utf-8")
    git.run(["add", "-A"], folder)
    git.run(["commit", "-m", "change files"], folder)


def on_parent(checkout, action):
    """Run ``action`` with the parent branch checked out in the base checkout."""
    git.run(["checkout", PARENT], checkout)
    action()
    git.run(["checkout", "main"], checkout)


def merge_flow(checkout, flow):
    title = f"Merge branch '{flow['branch']}' into '{PARENT}'"
    on_parent(checkout, lambda: git.run(["merge", "--no-ff", "-m", title, flow["branch"]], checkout))


def get(client, flow, kind, **params):
    return client.get(f"/api/v1/projects/{flow['project_id']}/git/groups/{flow['group_id']}/{kind}", params=params)


def changes(client, flow, **params):
    response = get(client, flow, "changes", **(params or {"against": "work_base"}))
    assert response.status_code == 200, response.text
    return response.json()["data"]


def listed(data):
    return {change["path"]: change["status"] for change in data["changes"]}


def sides(client, flow, path, **params):
    response = get(client, flow, "diff", path=path, against="work_base", **params)
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["base_branch"] == PARENT and data["merged"] is bool(params.get("merged"))
    return data["status"], data["old"]["content"], data["new"]["content"]


@pytest.fixture
def checkout(connected):
    return delivery_gate.base_checkout(connected)


@pytest.fixture
def parent_flow(checkout, worktree_flow):
    """A Flow started from ``feature/next``, which has a commit ``main`` lacks."""
    git.run(["checkout", "-b", PARENT, "main"], checkout)
    commit(checkout, parent="parent\n")
    git.run(["checkout", "main"], checkout)
    git.run(["reset", "--hard", PARENT], worktree_flow["path"])
    flow_workflow.set_work_base(worktree_flow, PARENT)
    return worktree_flow


def test_open_flow_is_compared_with_its_parent_branch_where_they_parted(client, checkout, parent_flow):
    commit(parent_flow["path"], work="work\n")
    (parent_flow["path"] / "shared.txt").write_text("edited\n", encoding="utf-8")
    (parent_flow["path"] / "new.txt").write_text("new\n", encoding="utf-8")
    on_parent(checkout, lambda: commit(checkout, later="later\n"))

    data = changes(client, parent_flow)

    assert listed(data) == {"shared.txt": "M", "work.txt": "A", "new.txt": "?"}
    assert (data["base_branch"], data["merged"]) == (PARENT, False)
    assert sides(client, parent_flow, "shared.txt") == ("M", "base\n", "edited\n")
    assert sides(client, parent_flow, "new.txt") == ("A", None, "new\n")


def test_requests_without_against_answer_as_before(client, parent_flow):
    commit(parent_flow["path"], work="work\n")

    data = changes(client, parent_flow, base="main")
    diff = get(client, parent_flow, "diff", path="work.txt", base="main").json()["data"]

    assert listed(data) == {"parent.txt": "A", "work.txt": "A"}
    assert data["base_branch"] == diff["base_branch"] == "main"
    assert "merged" not in data and "merged" not in diff


def test_flow_merged_once_lists_what_it_brought_in(client, checkout, parent_flow):
    commit(parent_flow["path"], shared="from the flow\n", work="work\n")
    merge_flow(checkout, parent_flow)
    git.run(["branch", "fix/other", "main"], checkout)
    git.run(["checkout", "fix/other"], checkout)
    commit(checkout, other="other\n")
    on_parent(checkout, lambda: (
        git.run(["merge", "--no-ff", "-m", f"Merge branch 'fix/other' into '{PARENT}'", "fix/other"], checkout),
        commit(checkout, shared="changed later\n"),
    ))

    data = changes(client, parent_flow)

    assert (data["base_branch"], data["merged"]) == (PARENT, True)
    assert data["changes"] == [{"path": "shared.txt", "status": "M", "insertions": 1, "deletions": 1},
                               {"path": "work.txt", "status": "A", "insertions": 1, "deletions": 0}]
    assert sides(client, parent_flow, "shared.txt", merged=True) == ("M", "base\n", "from the flow\n")
    assert sides(client, parent_flow, "work.txt", merged=True) == ("A", None, "work\n")
    assert get(client, parent_flow, "diff", path="other.txt", against="work_base", merged=True).status_code == 404


def test_flow_merged_twice_spans_each_file_from_its_first_to_its_last_merge(client, checkout, parent_flow):
    commit(parent_flow["path"], shared="first\n", once="once\n", dropped="dropped\n")
    merge_flow(checkout, parent_flow)
    on_parent(checkout, lambda: commit(checkout, between="between\n"))
    commit(parent_flow["path"], shared="second\n", late="late\n", dropped=None)
    merge_flow(checkout, parent_flow)

    data = changes(client, parent_flow)

    assert data["merged"] is True
    assert listed(data) == {"late.txt": "A", "once.txt": "A", "shared.txt": "M"}
    assert sides(client, parent_flow, "shared.txt", merged=True) == ("M", "base\n", "second\n")
    assert sides(client, parent_flow, "once.txt", merged=True) == ("A", None, "once\n")


@pytest.mark.parametrize("committed", [True, False])
def test_flow_changed_after_its_merge_is_open_again(client, checkout, parent_flow, committed):
    commit(parent_flow["path"], work="work\n")
    merge_flow(checkout, parent_flow)
    if committed:
        commit(parent_flow["path"], more="more\n")
    else:
        (parent_flow["path"] / "more.txt").write_text("more\n", encoding="utf-8")

    data = changes(client, parent_flow)

    assert (listed(data), data["merged"]) == ({"more.txt": "A" if committed else "?"}, False)


def test_flow_without_a_change_or_a_merge_is_not_merged(client, parent_flow):
    data = changes(client, parent_flow)

    assert (data["changes"], data["merged"]) == ([], False)


def test_missing_parent_branch_is_refused(client, parent_flow):
    flow_workflow.set_work_base(parent_flow, "feature/gone")

    response = get(client, parent_flow, "changes", against="work_base")

    assert (response.status_code, response.json()["error"]["code"]) == (404, "base_not_found")


@pytest.mark.parametrize("params", [{"against": "work_base", "base": "main"}, {"against": "main"}, {"against": ""}])
@pytest.mark.parametrize("kind, extra", [("changes", {}), ("diff", {"path": "shared.txt"})])
def test_other_comparison_requests_are_refused(client, parent_flow, params, kind, extra):
    response = get(client, parent_flow, kind, **params, **extra)

    assert (response.status_code, response.json()["error"]["code"]) == (422, "invalid_against")
