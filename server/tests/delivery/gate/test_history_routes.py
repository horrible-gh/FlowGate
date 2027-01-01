"""Commit history of a project: its commits, merges, refs, Flow states, pages and the base it is drawn around."""
import pytest

from flowgate.delivery.gate.merge.review import db_git as git_integration
from testkit import git, seed
from testkit.seed import delivery_gate, flow_workflow, interaction_chat


def commit(folder, name, subject=None):
    (folder / name).write_text(f"{name}\n", encoding="utf-8")
    git.run(["add", "-A"], folder)
    git.run(["commit", "-m", subject or f"add {name}"], folder)
    return git.run(["rev-parse", "HEAD"], folder)


def merge(folder, branch, title):
    git.run(["merge", "--no-ff", "-m", title, branch], folder)
    return git.run(["rev-parse", "HEAD"], folder)


def merge_into(checkout, target, branch):
    """``branch`` merged into ``target``; ``main`` is checked out again."""
    git.run(["checkout", target], checkout)
    sha = merge(checkout, branch, f"Merge branch '{branch}' into '{target}'")
    git.run(["checkout", "main"], checkout)
    return sha


def branch_commit(checkout, branch, name, start="main"):
    """A commit on the new ``branch`` made from ``start``; ``main`` is checked out again."""
    git.run(["checkout", "-b", branch, start], checkout)
    sha = commit(checkout, name)
    git.run(["checkout", "main"], checkout)
    return sha


def history(client, project, **params):
    response = client.get(f"/api/v1/projects/{project['project_id']}/git/history", params=params)
    assert response.status_code == 200, response.text
    return response.json()


def refusal(client, project, **params):
    response = client.get(f"/api/v1/projects/{project['project_id']}/git/history", params=params)
    return response.status_code, response.json()["error"]["code"]


def by_sha(body):
    return {row["sha"]: row for row in body["commits"]}


def ref_row(body, name, kind):
    return next(ref for ref in body["refs"] if (ref["name"], ref["kind"]) == (name, kind))


def compared(ref):
    return ref["compared_to"], ref["ahead"], ref["behind"]


def old_names(body):
    return {ref["name"] for ref in body["refs"] if ref["old"]}


@pytest.fixture
def lines(connected, worktree_flow):
    """``feature/v1`` made from the first commit of ``main`` and ``feature/v2`` made from the second. ``worktree_flow``
    was started from ``feature/v1``; the newest Flow, which is returned, from ``feature/v2``."""
    checkout = delivery_gate.base_checkout(connected)
    branch_commit(checkout, "feature/v1", "v1.txt")
    commit(checkout, "main.txt")
    branch_commit(checkout, "feature/v2", "v2.txt")
    git.run(["reset", "--hard", "feature/v1"], worktree_flow["path"])
    newest = seed.flows.create_flow(connected)
    flow_workflow.set_work_base(worktree_flow, "feature/v1")
    flow_workflow.set_work_base(newest, "feature/v2")
    return newest


def test_plain_commit_and_the_response_shape(client, connected):
    checkout = delivery_gate.base_checkout(connected)
    first = git.run(["rev-parse", "HEAD"], checkout)
    second = commit(checkout, "plain.txt", "plain change")

    body = history(client, connected, base="", limit=500, cursor="")

    assert list(body) == ["ok", "base", "project_base", "default_base", "base_choices", "refs", "flows", "commits",
                          "next_cursor"]
    assert body["ok"] is True and body["flows"] == [] and body["next_cursor"] is None
    assert body["base"] == {"branch": "main", "tip": second, "remote_tip": first, "ahead": 1, "behind": 0}
    assert (body["project_base"], body["default_base"], body["base_choices"]) == (body["base"], "main", ["main"])
    assert body["refs"] == [
        {"name": "main", "kind": "base", "tip": second, "group_id": None, "compared_to": "origin/main", "ahead": 1,
         "behind": 0, "old": False},
        {"name": "main", "kind": "remote", "tip": first, "group_id": None, "compared_to": "main", "ahead": 0,
         "behind": 1, "old": False}]
    assert [row["sha"] for row in body["commits"]] == [second, first]
    assert body["commits"][0] == {
        "sha": second, "parents": [first], "subject": "plain change", "author": "T",
        "committed_at": git.run(["log", "-1", "--format=%cI"], checkout), "kind": "commit", "landed_by": None,
        "group_id": None}


def test_flow_merge_brings_in_the_commits_of_its_flow(client, connected, worktree_flow):
    checkout = delivery_gate.base_checkout(connected)
    flow_id, branch = worktree_flow["group_id"], worktree_flow["branch"]
    early = commit(worktree_flow["path"], "early.txt")
    opened = by_sha(history(client, connected))[early]
    first = merge(checkout, branch, f"Merge branch '{branch}' into 'main'")
    late = commit(worktree_flow["path"], "late.txt")
    second = merge(checkout, branch, f"Merge branch '{branch}' into 'main'")

    body = history(client, connected)

    rows = by_sha(body)
    assert (opened["kind"], opened["landed_by"], opened["group_id"]) == ("commit", None, flow_id)
    for sha in (first, second):
        assert (rows[sha]["kind"], rows[sha]["landed_by"], rows[sha]["group_id"]) == ("flow_merge", None, flow_id)
    # the second merge reaches both commits; each one belongs to the merge that brought it in first
    assert (rows[early]["landed_by"], rows[early]["group_id"]) == (first, flow_id)
    assert (rows[late]["landed_by"], rows[late]["group_id"]) == (second, flow_id)
    assert ref_row(body, branch, "flow").items() >= {"tip": late, "group_id": flow_id, "ahead": 0, "behind": 2}.items()
    assert body["flows"] == [{
        "group_id": flow_id, "flow_no": int(flow_id.rsplit(".", 1)[-1]), "title": worktree_flow["title"],
        "branch": branch, "state": "working", "archived": False, "work_base": "main",
        "merged": True, "old": False}]


@pytest.mark.parametrize("stored, shown", [("release/1", "release/1"), (None, "main")])
def test_flow_tells_the_branch_it_was_started_from(client, connected, worktree_flow, stored, shown):
    flow_workflow.set_work_base(worktree_flow, stored)

    body = history(client, connected)

    assert [row["work_base"] for row in body["flows"]] == [shown]
    # "release/1" is no local branch, so it is neither the base nor a choice, and nothing can be counted against it
    assert (body["base"]["branch"], body["default_base"], body["base_choices"]) == ("main", "main", ["main"])
    counted = compared(ref_row(body, worktree_flow["branch"], "flow"))
    assert counted == ((shown, 0, 0) if shown == "main" else (shown, None, None))


def test_merge_of_a_flow_without_a_stored_branch_is_named_from_its_title(client, connected, flow):
    checkout = delivery_gate.base_checkout(connected)
    known = f"fg/flow/{flow['module']}/{flow['group_id'].rsplit('.', 1)[-1]}"
    found = {}
    for number, branch in enumerate((known, "fg/flow/gone/9999", "fg/flow/other-shape")):
        branch_commit(checkout, f"side-{number}", f"side{number}.txt")
        found[branch] = merge(checkout, f"side-{number}", f"Merge branch '{branch}' into 'main'")

    rows = by_sha(history(client, connected))

    assert [rows[sha]["kind"] for sha in found.values()] == ["flow_merge"] * 3
    assert [rows[sha]["group_id"] for sha in found.values()] == [flow["group_id"], None, None]


def test_ordinary_branch_merge(client, connected):
    checkout = delivery_gate.base_checkout(connected)
    fixed = branch_commit(checkout, "fix/login", "fix.txt")
    merged = merge(checkout, "fix/login", "Merge branch 'fix/login' into 'main'")

    body = history(client, connected)

    rows = by_sha(body)
    assert (rows[merged]["kind"], rows[merged]["group_id"]) == ("branch_merge", None)
    assert (rows[fixed]["landed_by"], rows[fixed]["group_id"]) == (merged, None)
    assert ref_row(body, "fix/login", "local").items() >= {"tip": fixed, "group_id": None}.items()


def test_internal_merges_of_an_open_and_a_merged_flow(client, connected, worktree_flow):
    checkout, path, branch = delivery_gate.base_checkout(connected), worktree_flow["path"], worktree_flow["branch"]
    base = commit(checkout, "base.txt")
    commit(path, "work.txt")
    update = merge(path, "main", f"Merge base 'main' into '{branch}'")
    git.run(["checkout", "-b", "line-work"], path)
    commit(path, "line.txt")
    git.run(["checkout", branch], path)
    line = merge(path, "line-work", f"Merge line branch 'fg/line/none/0001/02' into {branch}")
    git.run(["branch", "-D", "line-work"], path)

    opened = by_sha(history(client, connected))
    landed = merge(checkout, branch, f"Merge branch '{branch}' into 'main'")
    merged = by_sha(history(client, connected))

    for sha in (update, line):
        assert opened[sha]["kind"] == merged[sha]["kind"] == "internal_merge"
        assert opened[sha]["group_id"] == merged[sha]["group_id"] == worktree_flow["group_id"]
        assert (opened[sha]["landed_by"], merged[sha]["landed_by"]) == (None, landed)
    # the base commit the Flow took in stays the base's own
    assert (merged[base]["landed_by"], merged[base]["group_id"]) == (None, None)


def test_remote_only_branch_is_listed_and_run_branches_are_not(client, connected, remote):
    remote.git("push", "origin", "main:release")
    pushed = delivery_gate.remote_commit(remote, "release", "release.txt", "release\n")
    assert client.post(f"/api/v1/projects/{connected['project_id']}/git/fetch-refs", json={}).status_code == 200
    checkout = delivery_gate.base_checkout(connected)
    for hidden in ("fg/line/none/0001/02", "graph_attempt_abc"):
        git.run(["branch", hidden, "main"], checkout)

    body = history(client, connected)

    assert [(ref["name"], ref["kind"]) for ref in body["refs"]] == [
        ("main", "base"), ("main", "remote"), ("release", "remote")]
    assert body["refs"][2]["tip"] == pushed and by_sha(body)[pushed]["landed_by"] is None


def test_base_ahead_and_behind_its_remote(client, connected, remote):
    theirs = delivery_gate.remote_commit(remote, "main", "theirs.txt", "theirs\n")
    assert client.post(f"/api/v1/projects/{connected['project_id']}/git/fetch-refs", json={}).status_code == 200
    checkout = delivery_gate.base_checkout(connected)
    commit(checkout, "one.txt")
    ours = commit(checkout, "two.txt")

    body = history(client, connected)

    assert body["base"] == {"branch": "main", "tip": ours, "remote_tip": theirs, "ahead": 2, "behind": 1}


def test_base_without_a_remote_branch_is_not_measured(client, connected):
    git.run(["update-ref", "-d", "refs/remotes/origin/main"], delivery_gate.base_checkout(connected))

    base = history(client, connected)["base"]

    assert (base["remote_tip"], base["ahead"], base["behind"]) == (None, None, None)


def test_pages_join_to_the_full_history(client, connected, worktree_flow):
    checkout, branch = delivery_gate.base_checkout(connected), worktree_flow["branch"]
    for name in ("a.txt", "b.txt", "c.txt"):
        commit(worktree_flow["path"], name)
    merge(checkout, branch, f"Merge branch '{branch}' into 'main'")
    full = history(client, connected)

    first = history(client, connected, limit=2)
    second = history(client, connected, limit=500, cursor=first["next_cursor"])

    assert len(first["commits"]) == 2 and first["next_cursor"] and second["next_cursor"] is None
    assert first["commits"] + second["commits"] == full["commits"]
    assert any(row["landed_by"] for row in second["commits"])
    order = [row["sha"] for row in full["commits"]]
    assert all(order.index(row["sha"]) < order.index(parent) for row in full["commits"] for parent in row["parents"])


def test_cursor_of_a_moved_history_is_refused(client, connected):
    checkout = delivery_gate.base_checkout(connected)
    commit(checkout, "one.txt")
    cursor = history(client, connected, limit=1)["next_cursor"]
    commit(checkout, "two.txt")

    assert refusal(client, connected, cursor=cursor) == (409, "history_moved")


def test_cursor_of_another_base_is_refused(client, connected, lines):
    cursor = history(client, connected, limit=1)["next_cursor"]

    assert refusal(client, connected, base="main", cursor=cursor) == (409, "history_moved")
    assert history(client, connected, base="feature/v2", cursor=cursor)["commits"]


def test_unknown_base_and_unreadable_cursor_and_limit_are_refused(client, connected):
    commit(delivery_gate.base_checkout(connected), "one.txt")
    past_the_end = "999" + history(client, connected, limit=1)["next_cursor"]

    assert refusal(client, connected, base="nowhere") == (404, "branch_not_found")
    for cursor in ("nonsense", "1.abc", past_the_end):
        assert refusal(client, connected, cursor=cursor) == (422, "invalid_cursor")
    for limit in (0, 1001):
        assert client.get(f"/api/v1/projects/{connected['project_id']}/git/history",
                          params={"limit": limit}).status_code == 422


def test_text_that_looks_like_a_credential_does_not_damage_other_records(client, connected):
    checkout = delivery_gate.base_checkout(connected)
    made = [commit(checkout, f"file{index}.txt", subject)
            for index, subject in enumerate(("refresh token", "cookie: keep it", "token:", "last"))]
    git.run(["branch", "fix/refresh-token"], checkout)

    body = history(client, connected)

    assert [row["sha"] for row in body["commits"]][:4] == made[::-1]
    assert body["commits"][0]["subject"] == "last" and body["commits"][3]["subject"] == "refresh token"
    assert ref_row(body, "fix/refresh-token", "local")["tip"] == made[-1]


def test_history_of_an_unconnected_project_is_refused_like_the_branch_list(client, project):
    response = client.get(f"/api/v1/projects/{project['project_id']}/git/history")
    branches = client.get(f"/api/v1/projects/{project['project_id']}/git/branches")

    assert response.status_code == branches.status_code == 409
    assert response.json() == branches.json()


def test_history_refuses_a_user_without_a_project_role(outsider_client, project):
    assert outsider_client.get(f"/api/v1/projects/{project['project_id']}/git/history").status_code == 403


@pytest.mark.parametrize("status, state", [
    ("none", "working"), ("awaiting_choice", "waiting"), ("waiting", "waiting"), ("merging", "merging"),
    ("conflict", "conflict"), ("merged", "merged"), ("pushed", "merged")])
def test_flow_state_is_the_stored_one_and_stays_unchanged(client, connected, worktree_flow, status, state):
    git_integration.set_status(worktree_flow["group_id"], status)
    before = git_integration.get_state(worktree_flow["group_id"])

    body = history(client, connected)

    assert [flow["state"] for flow in body["flows"]] == [state]
    assert git_integration.get_state(worktree_flow["group_id"]) == before


def test_open_update_conflict_shows_as_a_conflict(client, connected, worktree_flow):
    git_integration.create_session(worktree_flow["group_id"], ["shared.txt"], kind="group_update")

    body = history(client, connected)

    assert [flow["state"] for flow in body["flows"]] == ["conflict"]
    assert git_integration.get_state(worktree_flow["group_id"])["status"] == "none"


def test_failed_flow_is_listed_until_it_is_disposed(client, connected, flow):
    git_integration.upsert_provision_failure(flow["group_id"], connected["project_id"], "", "git_busy")
    failed = history(client, connected)["flows"]
    interaction_chat.dispose_flow(flow)

    assert [(row["group_id"], row["state"]) for row in failed] == [(flow["group_id"], "failed")]
    assert history(client, connected)["flows"] == []


def test_the_base_is_the_newest_work_base_unless_one_is_chosen(client, connected, lines):
    first = history(client, connected)
    chosen = history(client, connected, base="main")

    tip = git.run(["rev-parse", "feature/v2"], delivery_gate.base_checkout(connected))
    assert first["base"] == {"branch": "feature/v2", "tip": tip, "remote_tip": None, "ahead": None, "behind": None}
    assert (chosen["base"]["branch"], chosen["base"]["ahead"], chosen["base"]["behind"]) == ("main", 1, 0)
    for body in (first, chosen):
        assert body["project_base"] == chosen["base"] and body["default_base"] == "feature/v2"
        assert body["base_choices"] == ["main", "feature/v2", "feature/v1"]   # feature/v1 is old, so it is last
        assert (body["refs"][0]["name"], body["refs"][0]["kind"]) == (body["base"]["branch"], "base")


def test_merges_are_read_along_the_chosen_base(client, connected, lines):
    fixed = branch_commit(delivery_gate.base_checkout(connected), "fix/login", "fix.txt")
    merged = merge_into(delivery_gate.base_checkout(connected), "feature/v2", "fix/login")

    around_feature, around_main = (by_sha(history(client, connected, base=base)) for base in ("feature/v2", "main"))

    assert (around_feature[merged]["kind"], around_feature[fixed]["landed_by"]) == ("branch_merge", merged)
    assert (around_main[merged]["kind"], around_main[fixed]["landed_by"]) == ("internal_merge", None)


def test_only_ordinary_branches_are_counted_against_the_chosen_base(client, connected, worktree_flow, lines):
    commit(worktree_flow["path"], "work.txt")

    for base, other in (("feature/v2", ("feature/v2", 1, 2)), ("main", ("main", 1, 1))):
        body = history(client, connected, base=base)
        assert compared(ref_row(body, worktree_flow["branch"], "flow")) == ("feature/v1", 1, 0)
        assert compared(ref_row(body, "feature/v1", "local")) == other
        assert compared(ref_row(body, "main", "base" if base == "main" else "local")) == ("origin/main", 1, 0)


def test_a_flow_is_merged_once_its_work_base_holds_its_commits(client, connected, worktree_flow, lines):
    def merged():
        return [flow["merged"] for flow in history(client, connected)["flows"]]

    checkout, branch = delivery_gate.base_checkout(connected), worktree_flow["branch"]
    assert merged() == [False]   # a new Flow has no commit of its own
    commit(worktree_flow["path"], "work.txt")
    assert merged() == [False]
    merge_into(checkout, "feature/v1", branch)
    assert merged() == [True]
    git.run(["update-ref", "-d", f"refs/heads/{branch}"], checkout)
    assert merged() == [False]
    git_integration.set_status(worktree_flow["group_id"], "merged")
    assert merged() == [True]


def test_old_branches_left_the_default_base_before_the_tip_of_the_project_base(client, connected, worktree_flow, lines):
    checkout, branch = delivery_gate.base_checkout(connected), worktree_flow["branch"]
    branch_commit(checkout, "fix/old", "old.txt", "main~1")
    branch_commit(checkout, "fix/same", "same.txt")
    git.run(["branch", "fix/inside", "main~1"], checkout)

    for base in ("feature/v2", "main"):
        body = history(client, connected, base=base)
        assert old_names(body) == {"feature/v1", "fix/old", branch} and body["flows"][0]["old"] is True
    # origin is further than the local project base, so a branch made from the local tip left before it
    git.run(["update-ref", "refs/remotes/origin/main", branch_commit(checkout, "next", "next.txt")], checkout)
    assert "fix/same" in old_names(history(client, connected))
    flow_workflow.set_work_base(worktree_flow, "feature/v2")
    body = history(client, connected)
    assert branch not in old_names(body) and body["flows"][0]["old"] is False


def test_nothing_is_old_while_the_default_base_is_the_project_base(client, connected, lines):
    flow_workflow.set_work_base(lines, "main")
    body = history(client, connected)
    assert body["default_base"] == "main" and body["base_choices"] == ["main", "feature/v1", "feature/v2"]
    assert old_names(body) == set() and [flow["old"] for flow in body["flows"]] == [False]


def test_every_ordinary_local_branch_is_a_choice_and_the_old_ones_are_last(client, connected, worktree_flow, lines):
    checkout, flow_branch = delivery_gate.base_checkout(connected), worktree_flow["branch"]
    git_integration.upsert_provision_failure("gone", connected["project_id"], "legacy/flow", "git_busy")
    for name in ("stg", "alpha", "fg/other", "legacy/flow", "legacy/flow_02", f"{flow_branch}_02"):
        git.run(["branch", name, "main"], checkout)
    branch_commit(checkout, "fix/old", "old.txt", "main~1")
    git.run(["update-ref", "refs/remotes/origin/only-remote", "main"], checkout)

    body = history(client, connected)

    # forked from, then the other ordinary ones, then the old ones; each part by name
    assert body["base_choices"] == ["main", "feature/v2", "alpha", "stg", "feature/v1", "fix/old"]
