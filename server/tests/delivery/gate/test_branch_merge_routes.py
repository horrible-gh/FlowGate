"""Branch merges between project branches: clean merge, conflict attempt, its reads and abort, and refusals."""
import uuid

import pytest

from testkit import git
from testkit.seed import delivery_gate, infra_git

APPROVE = {"attempt_id": str(uuid.uuid4()), "review_fingerprint": "f" * 64}
REJECT = {"reason": "Keep the older wording", "provider_id": "p1", "provider_pinned": True}
MESSAGE = {"message": "Explain the change", "provider_id": "p1", "provider_pinned": True}
PLAN = {"schema_version": "1", "base_fingerprint": "f" * 64}


def remote_branch(remote, branch, name, text, start="main"):
    """Push ``branch`` (from ``start``) with ``name`` set to ``text``."""
    remote.git("checkout", "-B", branch, f"origin/{start}" if branch != start else start)
    (remote.seed / name).write_text(text, encoding="utf-8")
    remote.git("add", "-A")
    remote.git("commit", "-m", f"{branch}: {name}")
    remote.git("push", "origin", branch)


def bring_in(client, project, branch):
    assert client.post(f"/api/v1/projects/{project['project_id']}/git/fetch").status_code == 200
    assert client.post(f"/api/v1/projects/{project['project_id']}/git/branches/import", json={"name": branch}).status_code == 200


def merge(client, project, source, target="main", **extra):
    return client.post(f"/api/v1/projects/{project['project_id']}/git/branches/merge",
                       json={"source_branch": source, "target_branch": target, "push": False, **extra})


@pytest.fixture
def conflict(client, connected, remote):
    """An open conflict attempt: ``feature`` and ``main`` both changed ``shared.txt``."""
    remote_branch(remote, "feature", "shared.txt", "feature side\n")
    bring_in(client, connected, "feature")
    remote.git("checkout", "main")
    remote_branch(remote, "main", "shared.txt", "main side\n")
    assert client.post(f"/api/v1/projects/{connected['project_id']}/git/fetch").status_code == 200
    response = merge(client, connected, "feature")
    assert response.status_code == 202, response.json()
    return response.json()


def test_clean_merge_lands_on_the_target_branch(client, connected, remote):
    remote_branch(remote, "feature", "feature.txt", "feature\n")
    bring_in(client, connected, "feature")

    response = merge(client, connected, "feature")

    assert response.status_code == 200, response.json()
    checkout = delivery_gate.base_checkout(connected)
    assert git.run(["show", "main:feature.txt"], checkout) == "feature"
    assert client.get(f"/api/v1/projects/{connected['project_id']}/git/merge").json()["ok"] is True


def test_conflicting_merge_opens_an_attempt(client, connected, conflict):
    project_id = connected["project_id"]
    merge_id = conflict["merge_id"]

    listed = client.get(f"/api/v1/projects/{project_id}/git/merge")
    attempt = client.get(f"/api/v1/projects/{project_id}/git/merge/{merge_id}")
    conflicts = client.get(f"/api/v1/projects/{project_id}/git/merge/{merge_id}/conflicts")

    assert conflict["status"] == "conflict" and conflict["remaining_conflicts"]
    assert listed.status_code == 200 and merge_id in [row["merge_id"] for row in listed.json()["result"]["attempts"]]
    assert attempt.status_code == 200 and attempt.json()["result"]["state"] == "conflict"
    assert conflicts.status_code == 200 and "shared.txt" in str(conflicts.json())


def test_aborted_attempt_leaves_the_target_untouched(client, connected, conflict):
    project_id = connected["project_id"]
    checkout = delivery_gate.base_checkout(connected)
    before = git.run(["rev-parse", "main"], checkout)

    response = client.post(f"/api/v1/projects/{project_id}/git/merge/{conflict['merge_id']}/abort")

    assert response.status_code == 200, response.json()
    assert git.run(["rev-parse", "main"], checkout) == before
    attempt = client.get(f"/api/v1/projects/{project_id}/git/merge/{conflict['merge_id']}").json()["result"]
    assert attempt["state"] != "conflict" and attempt["closed_at"]


def test_resolved_conflict_waits_for_review(client, connected, conflict):
    project_id = connected["project_id"]
    path = f"/api/v1/projects/{project_id}/git/merge/{conflict['merge_id']}"

    resolved = client.post(f"/api/v1/projects/{project_id}/git/merge/{conflict['merge_id']}/resolve", json={
        "files": [{"path": "shared.txt", "content": "both sides\n"}], "complete": True})

    assert resolved.status_code == 200, resolved.json()
    review = client.get(f"/api/v1/projects/{project_id}/git/merge/{conflict['merge_id']}/review")
    assert review.status_code == 200, review.json()
    diff = client.get(f"/api/v1/projects/{project_id}/git/merge/{conflict['merge_id']}/review-diff", params={"path": "shared.txt"})
    assert diff.status_code == 200 and "both sides" in str(diff.json())


def test_branch_merge_request_refusals(client, connected):
    project_id = connected["project_id"]

    missing = client.post(f"/api/v1/projects/{project_id}/git/branches/merge", json={"push": False})
    same = merge(client, connected, "main", "main")
    unknown = merge(client, connected, "nowhere")

    assert missing.status_code == 422 and missing.json()["error"]["code"] == "branch_merge_missing_branch"
    assert same.status_code == 409 and same.json()["error"]["code"] == "branch_merge_same_branch"
    assert unknown.status_code == 404 and unknown.json()["error"]["code"] == "branch_merge_source_not_found"
    assert merge(client, connected, "main", "x", source_kind="tag").status_code == 422


def test_branch_merge_routes_refuse_a_user_without_a_project_role(outsider_client, project):
    assert outsider_client.post(f"/api/v1/projects/{project['project_id']}/git/branches/merge", json={"source_branch": "a"}).status_code == 403
    assert outsider_client.get(f"/api/v1/projects/{project['project_id']}/git/merge").status_code == 403
    assert outsider_client.get(f"/api/v1/projects/{project['project_id']}/git/merge/1").status_code == 403
    assert outsider_client.get(f"/api/v1/projects/{project['project_id']}/git/merge/1/conflicts").status_code == 403
    assert outsider_client.post(f"/api/v1/projects/{project['project_id']}/git/merge/1/resolve", json={}).status_code == 403
    assert outsider_client.post(f"/api/v1/projects/{project['project_id']}/git/merge/1/ai-resolve", json={}).status_code == 403
    assert outsider_client.post(f"/api/v1/projects/{project['project_id']}/git/merge/1/abort").status_code == 403
    assert outsider_client.get(f"/api/v1/projects/{project['project_id']}/git/merge/1/review").status_code == 403
    assert outsider_client.get(f"/api/v1/projects/{project['project_id']}/git/merge/1/review-diff", params={"path": "a"}).status_code == 403
    assert outsider_client.post(f"/api/v1/projects/{project['project_id']}/git/merge/1/approve", json=APPROVE).status_code == 403
    assert outsider_client.post(f"/api/v1/projects/{project['project_id']}/git/merge/1/reject", json=REJECT).status_code == 403
    assert outsider_client.post(f"/api/v1/projects/{project['project_id']}/git/merge/1/review-message", json=MESSAGE).status_code == 403


def test_branch_merge_worker_routes_refuse_a_person_session(client, project):
    resolve = client.post(f"/api/v1/projects/{project['project_id']}/git/merge/1/resolve-token", json={})
    plan = client.post(f"/api/v1/projects/{project['project_id']}/git/merge/1/write-plan-token", json=PLAN)

    assert resolve.status_code == 403
    assert resolve.json()["error"]["code"] == "conflict_token_required"
    assert plan.status_code == 403
    assert plan.json()["error"]["code"] == "conflict_token_required"


def test_branch_merge_review_checks(client, project):
    bad_attempt = client.post(f"/api/v1/projects/{project['project_id']}/git/merge/1/approve", json={**APPROVE, "attempt_id": "x"})
    empty_reason = client.post(f"/api/v1/projects/{project['project_id']}/git/merge/1/reject", json={**REJECT, "reason": ""})
    unpinned = client.post(f"/api/v1/projects/{project['project_id']}/git/merge/1/review-message", json={**MESSAGE, "provider_pinned": False})
    long_message = client.post(f"/api/v1/projects/{project['project_id']}/git/merge/1/ai-resolve", json={"message": "m" * 4001})

    assert bad_attempt.status_code == 400 and bad_attempt.json()["error"]["code"] == "invalid_attempt_id"
    assert empty_reason.status_code == 400 and empty_reason.json()["error"]["code"] == "invalid_reason"
    assert unpinned.status_code == 422 and unpinned.json()["error"]["code"] == "provider_not_pinned"
    assert long_message.status_code == 400 and long_message.json()["error"]["code"] == "invalid_message"


def test_unknown_branch_merge_attempt_is_not_found(client, connected):
    attempt = client.get(f"/api/v1/projects/{connected['project_id']}/git/merge/987654")
    conflicts = client.get(f"/api/v1/projects/{connected['project_id']}/git/merge/987654/conflicts")
    abort = client.post(f"/api/v1/projects/{connected['project_id']}/git/merge/987654/abort")

    assert attempt.status_code == 404, attempt.json()
    assert attempt.json()["ok"] is False
    assert conflicts.status_code == 404, conflicts.json()
    assert conflicts.json()["ok"] is False
    assert abort.status_code == 404, abort.json()
    assert abort.json()["ok"] is False
    assert client.get(f"/api/v1/projects/{connected['project_id']}/git/merge/abc").status_code == 422


def test_two_merges_into_a_branch_reuse_its_dedicated_worktree(client, connected, remote, merge_workspace_steps):
    project_id = connected["project_id"]
    from flowgate.delivery.gate.merge.finalize import target as merge_target
    assert client.post(f"/api/v1/projects/{project_id}/git/branches",
                       json={"name": "develop", "source_branch": "main"}).status_code == 200
    tree = merge_target.merge_tree_dir(project_id, "develop")
    wdir = merge_target.marker_dir(project_id, "develop")
    admin = git.run(["rev-parse", "--absolute-git-dir"], tree)
    steps = merge_workspace_steps
    for branch in ("feature", "feature2"):
        remote_branch(remote, branch, f"{branch}.txt", f"{branch}\n")
        bring_in(client, connected, branch)
        steps.clear()

        response = merge(client, connected, branch, "develop")

        assert response.status_code == 200, response.json()
        # the folder made when the branch was created is reset and kept, never removed or added again
        assert "prepare.reset" in steps and "release.reset" in steps, steps
        assert "prepare.add" not in steps and "remove.worktree_remove" not in steps, steps
        assert git.run(["rev-parse", "--absolute-git-dir"], tree) == admin
        assert git.run(["symbolic-ref", "HEAD"], tree) == "refs/heads/develop"
        assert not (wdir / merge_target.OWNER_MARKER).exists() and not wdir.exists()
    assert git.run(["show", "develop:feature.txt"], tree) == "feature"
    assert git.run(["show", "develop:feature2.txt"], tree) == "feature2"


def test_merge_keeps_a_target_folder_that_is_not_its_worktree(client, connected, remote):
    project_id = connected["project_id"]
    from flowgate.delivery.gate.merge.finalize import target as merge_target
    remote_branch(remote, "feature", "feature.txt", "feature\n")
    bring_in(client, connected, "feature")
    git.run(["branch", "loose", "main"], delivery_gate.base_checkout(connected))
    tree = merge_target.merge_tree_dir(project_id, "loose")
    tree.mkdir(parents=True)
    (tree / "keep.txt").write_text("keep\n", encoding="utf-8")

    response = merge(client, connected, "feature", "loose")

    assert response.status_code == 409, response.json()
    assert response.json()["error"]["code"] == "merge_target_path_conflict"
    assert sorted(path.name for path in tree.iterdir()) == ["keep.txt"]
    assert not (merge_target.marker_dir(project_id, "loose") / merge_target.OWNER_MARKER).exists()


def base_state(checkout):
    """What a merge that leaves the base checkout alone must not change: its HEAD, base ref, status and files."""
    git_state = [git.run(args, checkout) for args in (
        ["symbolic-ref", "HEAD"], ["rev-parse", "HEAD", "main"], ["status", "--porcelain"])]
    return git_state, {path.name: path.read_text(encoding="utf-8") for path in checkout.iterdir() if path.is_file()}


def test_pushed_merge_into_the_base_moves_the_remote_and_the_local_base(client, connected, remote):
    remote_branch(remote, "feature", "feature.txt", "feature\n")
    bring_in(client, connected, "feature")
    checkout = delivery_gate.base_checkout(connected)
    (checkout / "local.txt").write_text("not pushed yet\n", encoding="utf-8")
    git.run(["add", "local.txt"], checkout)
    git.run(["commit", "-m", "local work"], checkout)

    response = merge(client, connected, "feature", push=True)

    assert response.status_code == 200, response.json()
    head = response.json()["target_head"]
    assert response.json()["pushed"] is True
    assert git.run(["rev-parse", "main"], remote.bare) == head
    assert git.run(["rev-parse", "main", "HEAD"], checkout).split() == [head, head]
    assert git.run(["status", "--porcelain"], checkout) == ""
    assert (checkout / "feature.txt").read_text(encoding="utf-8") == "feature\n"


def write_file(checkout, name):
    (checkout / name).write_text("mine\n", encoding="utf-8")


def stop_in_another_merge(checkout, name):
    infra_git.diverge(checkout)
    infra_git.stop_on_conflict(checkout)


def switch_branch(checkout, name):
    git.run(["checkout", "-b", "elsewhere"], checkout)


@pytest.mark.parametrize("name, block", [
    pytest.param("shared.txt", write_file, id="uncommitted-change"),
    pytest.param("feature.txt", write_file, id="untracked-file"),
    pytest.param("feature.txt", stop_in_another_merge, id="another-merge"),
    pytest.param("feature.txt", switch_branch, id="another-branch"),
])
def test_pushed_merge_succeeds_and_leaves_a_blocked_base_checkout_alone(client, connected, remote, name, block):
    remote_branch(remote, "feature", name, "feature\n")
    bring_in(client, connected, "feature")
    checkout = delivery_gate.base_checkout(connected)
    block(checkout, name)
    before = base_state(checkout)

    response = merge(client, connected, "feature", push=True)

    assert response.status_code == 200, response.json()
    assert response.json()["status"] == "merged" and response.json()["pushed"] is True
    assert git.run(["rev-parse", "main"], remote.bare) == response.json()["target_head"]
    assert base_state(checkout) == before


def test_merge_whose_push_is_refused_fails_and_leaves_both_bases(client, connected, remote):
    remote_branch(remote, "feature", "feature.txt", "feature\n")
    bring_in(client, connected, "feature")
    hook = remote.bare / "hooks" / "pre-receive"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    hook.chmod(0o755)
    checkout = delivery_gate.base_checkout(connected)
    before = base_state(checkout), git.run(["rev-parse", "main"], remote.bare)

    response = merge(client, connected, "feature", push=True)

    assert response.status_code == 500 and response.json()["error"]["code"] == "branch_merge_push_failed"
    assert (base_state(checkout), git.run(["rev-parse", "main"], remote.bare)) == before


# Git output is masked after these words, so a list split at blanks or line ends loses what follows such a name.
CREDENTIAL_LIKE = ["fix/refresh-token", "fix/refresh-token-next", "test/basic", "test/bearer"]


@pytest.fixture
def credential_like(client, connected):
    """Local branches named like ``CREDENTIAL_LIKE``, each with its own worktree."""
    for name in CREDENTIAL_LIKE:
        created = client.post(f"/api/v1/projects/{connected['project_id']}/git/branches",
                              json={"name": name, "source_branch": "main"})
        assert created.status_code == 200 and created.json()["workspace_created"] is True, created.json()
    return CREDENTIAL_LIKE


def test_branches_named_like_a_credential_are_listed_merged_and_deleted(client, connected, remote, credential_like):
    project_id = connected["project_id"]
    remote_branch(remote, "feature", "feature.txt", "feature\n")
    bring_in(client, connected, "feature")
    checkout = delivery_gate.base_checkout(connected)

    rows = client.get(f"/api/v1/projects/{project_id}/git/branches").json()["branches"]
    assert {row["name"]: row["kind"] for row in rows if row["name"] not in ("main", "feature")} == dict.fromkeys(
        credential_like, "local")

    into_token = merge(client, connected, "feature", "fix/refresh-token")
    assert into_token.status_code == 200, into_token.json()
    assert git.run(["show", "fix/refresh-token:feature.txt"], checkout) == "feature"

    for source, target in (("feature", "test/basic"), ("test/basic", "main")):
        merged = merge(client, connected, source, target)
        assert merged.status_code == 200, merged.json()
    deleted = client.delete(f"/api/v1/projects/{project_id}/git/branches/test/basic")
    assert deleted.status_code == 200, deleted.json()
    left = git.run(["for-each-ref", "--format=%(refname:short)", "refs/heads/fix", "refs/heads/test"], checkout)
    assert left.split() == ["fix/refresh-token", "fix/refresh-token-next", "test/bearer"]


def test_branches_named_like_a_credential_are_offered_as_work_base_and_merge_target(
        client, connected, credential_like, worktree_flow):
    checkout = delivery_gate.base_checkout(connected)
    remote_only = ["release/basic", "release/bearer", "release/token", "release/zebra"]
    for name in ["fix/refresh-token", *remote_only]:
        git.run(["update-ref", f"refs/remotes/origin/{name}", "main"], checkout)

    bases = client.get(f"/api/v1/projects/{connected['project_id']}/git/work-base-options")
    targets = client.get(f"/api/v1/groups/{worktree_flow['group_id']}/git/manual-merge")

    assert bases.status_code == 200, bases.json()
    assert {row["name"]: row["remote_only"] for row in bases.json()["branches"]} == {
        "main": False, **dict.fromkeys(credential_like, False), **dict.fromkeys(remote_only, True)}
    reasons = {row["name"]: row["blocked_reason"] for row in targets.json()["result"]["targets"]}
    assert reasons == {"main": None, worktree_flow["branch"]: "internal_slot",
                       **dict.fromkeys(credential_like), **dict.fromkeys(remote_only, "remote_only")}
