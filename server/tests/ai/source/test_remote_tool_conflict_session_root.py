"""The source root of a worker that resolves a merge conflict: the checkout the conflict lives in."""
import pytest

from flowgate.account.identity.tokens import service as tokens
from flowgate.delivery.gate.repository import git_integration
from flowgate.workspace.project.repository import projects
from testkit import seed
from testkit.seed import infra_git

FINALIZE_VALUE = "finalize working value"
REVERT_VALUE = "tr working value"
COMMITTED = "base"


@pytest.fixture
def slot(git_remote, store):
    """A git-integrated Flow with a worktree; the base checkout and the worktree hold different edits."""
    made = infra_git.provision(infra_git.integrated_slot(git_remote("main")))
    (made.base_root / "shared.txt").write_text(FINALIZE_VALUE + "\n", encoding="utf-8")
    (made.path / "shared.txt").write_text(REVERT_VALUE + "\n", encoding="utf-8")
    return made


@pytest.fixture
def conflict_token(admin_user):
    """``conflict_token(slot, merge_id, group=None)``: the raw token of an AI run resolving that session."""
    def issue(slot, merge_id, group=None):
        return tokens.issue(project=slot.project_id, group_id=(group or slot.group)["group_id"],
                            action_scope="resolve_conflict", doc_ref=None, issued_to=admin_user["user_id"],
                            merge_id=merge_id)["raw_token"]
    return issue


def read_four(remote, token, value):
    """The answers of read, grep, glob and stat on ``shared.txt``, each checked against ``value``."""
    read = remote(token, "read", {"path": "shared.txt"})
    grep = remote(token, "grep", {"pattern": value})
    glob = remote(token, "glob", {"pattern": "*.txt"})
    stat = remote(token, "stat", {"path": "shared.txt"})
    assert read[0] == grep[0] == glob[0] == stat[0] == 200
    assert read[1]["content"] == value + "\n"
    assert grep[1]["matches"] == [{"file": "shared.txt", "line": 1, "text": value}]
    assert glob[1]["paths"] == ["shared.txt"]
    assert stat[1]["exists"] is True and stat[1]["type"] == "file" and stat[1]["size"] == len(value) + 1


@pytest.mark.parametrize("kind, value", [("tr_revert", REVERT_VALUE), ("merge", FINALIZE_VALUE)])
def test_every_source_tool_reads_the_dirty_checkout_the_conflict_session_lives_in(
        remote, slot, conflict_token, kind, value):
    merge_id = infra_git.open_session(slot, kind=kind)

    read_four(remote, conflict_token(slot, merge_id), value)


def test_a_finalize_conflict_follows_the_git_base_branch_not_the_project_setting(remote, slot, conflict_token):
    projects.upsert_settings(slot.project_id, {"branch": "wrong-settings-branch"})
    merge_id = infra_git.open_session(slot)

    read_four(remote, conflict_token(slot, merge_id), FINALIZE_VALUE)


@pytest.mark.parametrize("ref", ["HEAD", "origin/main"])
@pytest.mark.parametrize("kind, value", [("tr_revert", REVERT_VALUE), ("merge", FINALIZE_VALUE)])
def test_an_explicit_ref_reads_the_committed_tree_of_the_session_checkout(
        remote, slot, conflict_token, kind, value, ref):
    token = conflict_token(slot, infra_git.open_session(slot, kind=kind))
    read_four(remote, token, value)

    read = remote(token, "read", {"path": "shared.txt", "ref": ref})
    grep = remote(token, "grep", {"pattern": COMMITTED, "ref": ref})
    glob = remote(token, "glob", {"pattern": "*.txt", "ref": ref})
    stat = remote(token, "stat", {"path": "shared.txt", "ref": ref})

    assert read[1]["content"] == COMMITTED + "\n" and read[1]["mode"] == "committed_tree"
    assert grep[1]["matches"] == [{"file": "shared.txt", "line": 1, "text": COMMITTED}]
    assert glob[1]["paths"] == ["shared.txt"]
    assert (stat[1]["exists"], stat[1]["type"], stat[1]["size"]) == (True, "file", len(COMMITTED) + 1)


def test_a_conflict_token_reads_but_never_writes(remote, slot, conflict_token):
    token = conflict_token(slot, infra_git.open_session(slot, kind="tr_revert"))

    status, body = remote(token, "write", {"path": "new.txt", "content": "x", "mode": "create"})

    assert status == 403 and body["error"]["code"] == "forbidden"
    assert not (slot.path / "new.txt").exists() and not (slot.base_root / "new.txt").exists()


def test_a_closed_or_unknown_session_leaves_the_worker_without_a_source_root(remote, slot, conflict_token):
    closed = infra_git.open_session(slot, kind="tr_revert")
    git_integration.close_session(closed, "done")

    for merge_id in (closed, closed + 1000):
        status, body = remote(conflict_token(slot, merge_id), "read", {"path": "shared.txt"})

        assert status == 404 and body["error"]["details"] == {"reason": "conflict_session_not_found"}


def test_a_session_of_another_flow_is_not_reachable_with_this_flows_token(remote, slot, conflict_token):
    merge_id = infra_git.open_session(slot, kind="tr_revert")
    other = seed.flows.create_flow(slot.project, module=infra_git.MODULE)

    status, body = remote(conflict_token(slot, merge_id, other), "read", {"path": "shared.txt"})

    assert status == 404 and body["error"]["details"] == {"reason": "conflict_session_not_found"}
