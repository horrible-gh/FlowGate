"""``POST /remote/move``: its history row, the two-path ownership check in a Flow worktree, the promotion guard, the catalog."""
from dataclasses import dataclass

import pytest

from flowgate.ai.source import source_common
from flowgate.ai.source.tools import api_server, registry
from testkit import seed
from testkit.seed import ai_source, infra_git


@pytest.fixture
def token(source):
    return source.grant(["read", "write", "grep", "remove"])


@pytest.mark.parametrize("target", ["app/renamed.py", "docs/main.py", "new/deep/renamed.py"])
def test_move_is_logged_with_the_source_as_path_and_the_target_as_pattern(remote, source, token, op_log, target):
    size = len(source.get("app/main.py"))

    status, body = remote(token, "move", {"source_path": "app/main.py", "target_path": target})

    assert status == 200 and body["size"] == size
    assert op_log() == [{"op": "move", "result": "success", "error_code": None, "target_path": "app/main.py",
                         "target_pattern": target, "bytes_processed": size}]


def test_move_of_an_empty_file_keeps_it_empty(remote, source, token):
    source.put("empty.bin", b"")

    status, body = remote(token, "move", {"source_path": "empty.bin", "target_path": "dest/empty.bin"})

    assert status == 200 and body["size"] == 0
    assert source.get("dest/empty.bin") == b"" and not (source.root / "empty.bin").exists()


def test_move_without_the_write_scope_is_403_before_either_path_is_judged(remote, source, op_log):
    token = source.grant(["read", "grep"])

    status, body = remote(token, "move", {"source_path": "../bad", "target_path": "../bad"})

    assert status == 403 and body["error"]["code"] == "forbidden"
    assert op_log() == [{"op": "move", "result": "denied", "error_code": "forbidden", "target_path": "../bad",
                         "target_pattern": "../bad", "bytes_processed": None}]


@dataclass
class Managed:
    """A git-integrated Flow with its own worktree, and the edit token of a TR document of that Flow."""
    slot: object
    owner: dict
    document: dict
    raw_token: str


@pytest.fixture
def managed(git_remote, store):
    from flowgate.account.identity.tokens import service as tokens

    slot = infra_git.provision(infra_git.integrated_slot(git_remote("main")))
    owner = seed.users.create_admin()
    document = seed.documents.create_document(slot.group, owner, type_code="TR", status="open")
    issued = tokens.issue(project=slot.project_id, group_id=slot.group_id, action_scope="edit",
                          doc_ref=document["doc_id"], issued_to=owner["user_id"])
    return Managed(slot, owner, document, issued["raw_token"])


def own(managed: Managed, *paths: str) -> None:
    """Make an approved TR2 document of the Flow the owner of ``paths``."""
    ai_source.tr2_owned_paths(managed.slot.group_id, managed.document, managed.owner, *paths)


def test_move_in_a_flow_worktree_touches_neither_the_git_index_nor_the_base_checkout(remote, managed):
    slot = managed.slot
    ai_source.write_worktree(slot.path, {"notes/a.txt": b"raw\x00bytes", "unrelated.txt": b"staged"})
    slot.work("add", "unrelated.txt")
    index, head = slot.work("ls-files", "--stage"), slot.work("rev-parse", "HEAD")

    status, body = remote(managed.raw_token, "move", {"source_path": "notes/a.txt", "target_path": "notes/b.txt"})

    assert status == 200 and body["moved"] is True and body["size"] == 9
    assert not (slot.path / "notes/a.txt").exists() and (slot.path / "notes/b.txt").read_bytes() == b"raw\x00bytes"
    assert slot.work("ls-files", "--stage") == index and slot.work("rev-parse", "HEAD") == head
    changes = slot.work("status", "--porcelain", "--untracked-files=all")
    assert "?? notes/b.txt" in changes and "notes/a.txt" not in changes and "A  unrelated.txt" in changes
    assert not (slot.base_root / "notes").exists()


@pytest.mark.parametrize("side, from_path, to_path, owned", [
    ("source", "owned/source.txt", "notes/c.txt", "owned/source.txt"),
    ("target", "notes/a.txt", "owned/target.txt", "owned/target.txt"),
])
def test_move_naming_a_path_owned_by_tr2_on_either_side_is_409_and_moves_nothing(remote, managed, op_log, side,
                                                                                  from_path, to_path, owned):
    slot = managed.slot
    ai_source.write_worktree(slot.path, {"owned/source.txt": b"s", "notes/a.txt": b"a"})
    own(managed, "owned/source.txt", "owned/target.txt")

    status, body = remote(managed.raw_token, "move", {"source_path": from_path, "target_path": to_path})

    assert status == 409 and body["error"]["code"] == "TR2_MANAGED_FILE"
    assert body["error"]["details"]["path"] == owned
    assert (slot.path / from_path).is_file() and not (slot.path / to_path).exists()
    assert op_log()[-1]["result"] == "conflict"


def test_move_of_paths_nobody_owns_still_works_while_other_paths_are_owned(remote, managed):
    slot = managed.slot
    ai_source.write_worktree(slot.path, {"notes/a.txt": b"a"})
    own(managed, "owned/target.txt")

    status, _ = remote(managed.raw_token, "move", {"source_path": "notes/a.txt", "target_path": "notes/b.txt"})

    assert status == 200 and (slot.path / "notes/b.txt").read_bytes() == b"a"


@pytest.mark.parametrize("from_path, to_path", [("alias/a.txt", "notes/x.txt"), ("notes/a.txt", "alias/x.txt")],
                         ids=["source", "target"])
def test_move_through_a_folder_alias_of_the_worktree_is_422_on_either_side(remote, managed, from_path, to_path):
    slot = managed.slot
    ai_source.write_worktree(slot.path, {"notes/a.txt": b"a"})
    (slot.path / "alias").symlink_to(slot.path / "notes", target_is_directory=True)

    status, body = remote(managed.raw_token, "move", {"source_path": from_path, "target_path": to_path})

    assert status == 422 and body["error"]["code"] == "SOURCE_PATH_ALIAS_NOT_ALLOWED"
    assert (slot.path / "notes/a.txt").is_file() and not (slot.path / "notes/x.txt").exists()


@pytest.mark.parametrize("tool, body", [
    ("move_source_file", {"source_path": "source-snapshots/snap_123/copy.py", "target_path": "b.py"}),
    ("move_source_file", {"source_path": "a.py", "target_path": "source-snapshots/snap_123/copy.py"}),
    ("move_source_file", {"source_path": "a.py", "target_path": "x\\source-snapshots\\snap_9\\copy.py"}),
    ("write_source_file", {"path": "work/source-snapshots/snap_1/source/app.py", "content": "x"}),
    ("patch_source_file", {"path": "source-snapshots/snap_1", "old_string": "a", "new_string": "b"}),
    ("remove_source_file", {"path": "source-snapshots/snap_1/source/app.py"}),
])
def test_the_promotion_guard_refuses_a_mutation_that_names_a_snapshot_copy(tool, body):
    with pytest.raises(source_common.PromotionBlocked) as refused:
        source_common.guard_artifact_promotion(tool, body)

    assert refused.value.status == 403 and refused.value.code == "snapshot_promotion_blocked"
    assert refused.value.payload("move") == {"ok": False, "op": "move", "error": {
        "code": "snapshot_promotion_blocked", "message": refused.value.message}}


@pytest.mark.parametrize("tool, body", [
    ("move_source_file", {"source_path": "app/a.py", "target_path": "app/b.py"}),
    ("move_source_file", {"source_path": "docs/source-snapshots.md", "target_path": "docs/snapshots/list.md"}),
    ("write_source_file", {"path": "source-snapshots/readme.md", "content": "x"}),
    ("read_source_file", {"path": "source-snapshots/snap_1/source/app.py"}),
])
def test_the_promotion_guard_lets_other_paths_and_other_tools_through(tool, body):
    source_common.guard_artifact_promotion(tool, body)


@pytest.mark.parametrize("locale", ["ko", "ja", "en"])
def test_the_catalog_and_the_api_schema_offer_move_as_a_write_tool(locale):
    detail = registry.build_tool_detail("move", locale, "http://localhost/flowgate/api/v1")

    assert detail["path"] == "/remote/move" and detail["scope"] == "write"
    assert [field["name"] for field in detail["request_fields"]] == ["source_path", "target_path"]
    assert "move" in registry.tool_names("read_write") and "move" not in registry.tool_names("read")
    assert api_server.SCHEMAS["move_source_file"]["required"] == ["source_path", "target_path"]
    assert "move_source_file" in api_server.SOURCE_NAMES
