"""Which checkout ``POST /remote/{operation}`` reaches for a worker bound to a Flow: its own git worktree,
the self-heal of a missing one, and the base checkout as the quiet fallback."""
import logging

import pytest

from flowgate.account.identity.tokens import service as tokens
from flowgate.delivery.gate.repository import git_concurrency
from testkit import seed
from testkit.seed import infra_git
from testkit.seed.infra_git import Slot


@pytest.fixture
def slot(git_remote, store):
    """A git-integrated project whose Flow has its own worktree (and the base checkout) in place."""
    return infra_git.provision(infra_git.integrated_slot(git_remote("main")))


@pytest.fixture
def issue(admin_user):
    """``issue(slot, group, doc_type, action_scope)``: the raw token of a worker of ``group``."""
    def make(slot, group=None, doc_type="TR", action_scope="edit"):
        group = group or slot.group
        document = seed.documents.create_document(group, admin_user, type_code=doc_type, status="open")
        return tokens.issue(project=slot.project_id, group_id=group["group_id"], action_scope=action_scope,
                            doc_ref=document["doc_id"], issued_to=admin_user["user_id"])["raw_token"]
    return make


@pytest.fixture
def second(slot):
    """A second Flow of the project with its own provisioned worktree."""
    group = seed.flows.create_flow(slot.project, module=infra_git.MODULE)
    return infra_git.provision(Slot(slot.remote, slot.project, group, slot.base_branch))


def occupy(flow_slot):
    """Leave plain files where the Flow's worktree would be: git cannot make a worktree there."""
    flow_slot.path.mkdir(parents=True)
    (flow_slot.path / "stray.txt").write_text("not a worktree\n", encoding="utf-8")


def test_a_flow_worker_reads_searches_and_lists_its_own_worktree_not_the_base_checkout(remote, slot, issue):
    (slot.path / "notes").mkdir()
    (slot.path / "notes" / "wt.txt").write_text("only in worktree\n", encoding="utf-8")
    (slot.path / "shared.txt").write_text("worktree edit\n", encoding="utf-8")
    (slot.base_root / "shared.txt").write_text("base edit\n", encoding="utf-8")
    token = issue(slot)

    read = remote(token, "read", {"path": "shared.txt"})
    stat = remote(token, "stat", {"path": "notes/wt.txt"})
    grep = remote(token, "grep", {"pattern": "only in worktree"})
    glob = remote(token, "glob", {"pattern": "notes/*.txt"})

    assert read[0] == 200 and read[1]["content"] == "worktree edit\n"
    assert stat[0] == 200 and stat[1]["exists"] is True
    assert [hit["file"] for hit in grep[1]["matches"]] == ["notes/wt.txt"]
    assert glob[1]["paths"] == ["notes/wt.txt"]
    assert not (slot.base_root / "notes").exists()


def test_two_flows_write_only_into_their_own_worktrees(remote, slot, second, issue):
    first_token, second_token = issue(slot), issue(second, second.group)

    for number in range(3):
        for tag, token in (("one", first_token), ("two", second_token)):
            status, body = remote(token, "write", {"path": f"{tag}_{number}.txt", "content": tag, "mode": "create"})
            assert status == 200, body

    for tag, own, other in (("one", slot, second), ("two", second, slot)):
        assert sorted(path.name for path in own.path.glob(f"{tag}_*.txt")) == [f"{tag}_{n}.txt" for n in range(3)]
        assert list(other.path.glob(f"{tag}_*.txt")) == [] and list(own.base_root.glob(f"{tag}_*.txt")) == []
    assert remote(first_token, "read", {"path": "two_0.txt"})[0] == 404
    assert remote(second_token, "read", {"path": "two_0.txt"})[1]["content"] == "two"
    assert git_concurrency.list_locks_in_scope(slot.project_id) == []


def test_a_write_is_refused_and_not_sent_to_the_base_checkout_when_the_worktree_cannot_be_restored(
        remote, slot, issue):
    token = issue(slot)
    assert remote(token, "read", {"path": "README.md"})[0] == 200
    infra_git.directory_deleted_and_pruned(slot)
    occupy(slot)

    status, body = remote(token, "write", {"path": "should_not_land.txt", "content": "x", "mode": "create"})

    assert status == 409 and body["error"]["code"] == "conflict"
    assert body["error"]["details"]["cause"] == "provision_failed"
    assert body["error"]["details"]["group_id"] == slot.group_id
    assert not (slot.base_root / "should_not_land.txt").exists()
    assert not (slot.path / "should_not_land.txt").exists()


def test_a_read_before_the_worktree_exists_makes_it_and_is_answered_from_it(remote, git_remote, store, issue):
    fresh = infra_git.integrated_slot(git_remote("main"))
    token = issue(fresh, action_scope="review")
    assert not fresh.path.exists() and not fresh.base_root.exists()

    status, body = remote(token, "stat", {"path": "README.md"})

    assert status == 200 and body["exists"] is True
    assert fresh.path.is_dir() and fresh.ledger()["worktree_registered"]
    (fresh.path / "marker.txt").write_text("in the worktree\n", encoding="utf-8")
    assert remote(token, "read", {"path": "marker.txt"})[1]["content"] == "in the worktree\n"
    assert not (fresh.base_root / "marker.txt").exists()


def test_a_read_whose_worktree_cannot_be_made_still_serves_the_base_checkout_and_warns(
        remote, slot, issue, caplog):
    group = seed.flows.create_flow(slot.project, module=infra_git.MODULE)
    stuck = Slot(slot.remote, slot.project, group, slot.base_branch)
    occupy(stuck)
    token = issue(stuck, group, action_scope="review")

    with caplog.at_level(logging.WARNING):
        status, body = remote(token, "read", {"path": "README.md"})

    assert status == 200 and body["content"] == (slot.base_root / "README.md").read_text(encoding="utf-8")
    assert any("remote read fell back to base tree" in record.getMessage() and group["group_id"] in record.getMessage()
               for record in caplog.records)
    assert (stuck.path / "stray.txt").read_text(encoding="utf-8") == "not a worktree\n"


def test_a_flow_worker_of_a_project_without_git_integration_reads_the_base_folder_quietly(
        remote, source, caplog):
    token = source.worker_token("N", action_scope="review")["raw_token"]

    with caplog.at_level(logging.WARNING):
        status, body = remote(token, "read", {"path": "app/main.py"})

    assert status == 200 and body["content"] == source.get("app/main.py").decode("utf-8")
    assert [folder.name for folder in source.root.parent.iterdir()] == ["main"]          # src/<name>/branches/
    assert [folder.name for folder in source.root.parent.parent.iterdir()] == ["branches"]  # no flows/ folder
    assert not [record for record in caplog.records if "fell back to base tree" in record.getMessage()]


def test_git_inspection_of_a_flow_worker_starts_from_the_work_base_of_its_flow(remote, slot, issue):
    head = infra_git.commit_file(slot, "mine.txt")
    token = issue(slot)

    log_status, log = remote(token, "log", {"side": "head"})
    diff_status, diff = remote(token, "diff", {})
    preview_status, preview = remote(token, "merge_preview", {})

    assert log_status == diff_status == preview_status == 200
    assert log["commits"] == [{"sha": head, "subject": "add mine.txt"}]
    assert diff["patch"] == "" and preview["clean"] is True and preview["head"] == head
