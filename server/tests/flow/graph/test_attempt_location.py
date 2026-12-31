"""Where an attempt's worktree is: a Flow's ``attempts/`` for a new one, ``graph_attempts`` for one made there before.

Real repositories and a real database; what the Flow clean-up keeps beside an attempt that is still needed."""
import json
import shutil

import pytest

from flowgate.account.settings.repository import system_settings
from flowgate.delivery.gate.merge import flow_folders
from flowgate.flow.graph.ports import graph_source_hooks as port
from flowgate.flow.graph.run.execution import workspace
from flowgate.infra.git.locks import manager as locks
from flowgate.infra.git.worktree import service as worktrees
from flowgate.infra.storage import src_layout_migration
from flowgate.infra.storage.paths import project_dir_name
from flowgate.workspace.project.repository import projects
from testkit import git
from testkit.seed import delivery_gate
from testkit.seed.graph_test_cards import WorktreeWorld, git_slot, graph_cards, world  # noqa: F401 (fixtures)


@pytest.fixture(scope="module", autouse=True)
def pepper_id_is_put_back():
    with pytest.MonkeyPatch.context() as patch:     # imports may mirror it into the environment
        patch.setenv("FLOWGATE_AGENT_PEPPER_ID", "primary")
        yield


def key_of(attempt_id):
    return workspace.merge_target.workspace_key(attempt_id)


def project_name(graph):
    return projects.get_by_id(graph.project_id)["project_name"]


def flow_of(graph):
    _project, module, number = graph.flow_id.split(".")[:3]
    return module, number


def number_folder(storage_root, graph):
    return storage_root.joinpath("src", project_name(graph), "flows", *flow_of(graph))


def legacy_folder(storage_root, graph, attempt_id):
    return storage_root / "graph_attempts" / project_dir_name(graph.project_id) / key_of(attempt_id)


def located(graph, attempt_id):
    return workspace.location(workspace.attempt(attempt_id), graph.project_id)[0]


def to_legacy(world, storage_root, attempt_id, directory, root):
    """The same attempt as one prepared before: its directory in ``graph_attempts``."""
    old = legacy_folder(storage_root, world.graph, attempt_id)
    old.mkdir(parents=True)
    git.run(["worktree", "move", str(root), str(old / "tree")], world.repo)
    (directory / "owner.json").rename(old / "owner.json")
    directory.rmdir()
    directory.parent.rmdir()
    return old, old / "tree"


def test_a_new_attempt_goes_into_the_attempts_folder_of_its_flow(storage_root, world):
    directory, root, _ref = world.prepare("att_new", "ts")
    number = number_folder(storage_root, world.graph)

    assert directory == number / "attempts" / key_of("att_new")
    assert not (storage_root / "graph_attempts").exists()

    assert workspace.cleanup_ended("att_new") is True
    assert not root.exists() and not (number / "attempts").exists()


def test_the_attempt_stays_found_after_the_flow_branch_gets_another_folder_name(storage_root, world):
    from flowgate.delivery.gate.repository import git_integration

    directory, _root, _ref = world.prepare("att_new", "ts")
    module, number = flow_of(world.graph)
    # an older Flow branch name puts the Flow folder elsewhere for the attempts made from now on only.
    git_integration.register_worktree(world.graph.flow_id, world.graph.project_id, f"older_{module}_{number}")
    later, _later_root, _later_ref = world.prepare("att_later", "ts")

    assert located(world.graph, "att_new") == directory
    assert later.parent == storage_root.joinpath(
        "src", project_name(world.graph), "flows", f"older_{module}", number, "attempts")


def test_an_attempt_made_in_graph_attempts_stays_there_and_is_still_cleaned_up(storage_root, world):
    directory, root, _ref = world.prepare("att_old", "ts")
    old, old_tree = to_legacy(world, storage_root, "att_old", directory, root)
    new, new_root, _ref = world.prepare("att_new", "ts")

    assert located(world.graph, "att_old") == old
    assert located(world.graph, "att_new") == new

    workspace.cleanup_finished()

    assert not old_tree.exists() and not new_root.exists()
    assert not (storage_root / "graph_attempts").exists()
    assert not (number_folder(storage_root, world.graph) / "attempts").exists()


def test_two_directories_for_one_attempt_are_refused_and_both_stay(storage_root, world):
    directory, root, _ref = world.prepare("att_ts", "ts")
    old = legacy_folder(storage_root, world.graph, "att_ts")
    old.mkdir(parents=True)
    shutil.copy(directory / "owner.json", old / "owner.json")

    with pytest.raises(port.GraphSourceError) as refused:
        located(world.graph, "att_ts")
    assert refused.value.details["reason"] == "duplicate_location"

    assert workspace.cleanup_ended("att_ts") is False
    workspace.cleanup_finished()
    assert root.is_dir() and (old / "owner.json").is_file()


def test_an_attempts_folder_that_links_elsewhere_is_refused(storage_root, world, tmp_path):
    world.graph.attempt("ts", status="ended", attempt_id="att_ts")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    number = number_folder(storage_root, world.graph)
    number.mkdir(parents=True, exist_ok=True)
    (number / "attempts").symlink_to(elsewhere, target_is_directory=True)

    with pytest.raises(port.GraphSourceError) as refused:
        located(world.graph, "att_ts")

    assert refused.value.details["reason"] == "unsafe_path"


@pytest.mark.parametrize("held", ["running", "pending", "unsaveable"])
def test_the_flow_clean_up_keeps_an_attempt_that_is_still_needed(storage_root, world, held):
    directory, root, _ref = world.prepare("att_x", "work" if held == "pending" else "ts",
                                          integration_status="pending" if held == "pending" else None)
    if held == "running":
        world.start_execution("att_x")
    if held == "unsaveable":        # a repository inside the tree cannot be snapshotted
        (root / "nested").mkdir()
        git.run(["init", "-q"], root / "nested")
        git.run(["commit", "-q", "--allow-empty", "-m", "inner"], root / "nested")
    assert workspace.cleanup_ended("att_x") is False
    name, (module, number) = project_name(world.graph), flow_of(world.graph)
    branch = f"fg/flow/{module}/{number}"
    folder = number_folder(storage_root, world.graph)
    (folder / "work").mkdir(exist_ok=True)      # a snapshot attempt has already made its run folder there

    assert folder not in flow_folders.leftovers(name, branch)
    removed = flow_folders.remove(name, branch, world.repo)

    assert not (folder / "work").exists()
    assert root.is_dir() and directory.is_dir() and removed["kept"] == [str(folder)]


def test_an_empty_attempts_folder_goes_with_the_flow_folder(storage_root, world):
    name, (module, number) = project_name(world.graph), flow_of(world.graph)
    folder = number_folder(storage_root, world.graph)
    (folder / "attempts").mkdir(parents=True)
    branch = f"fg/flow/{module}/{number}"

    listed = flow_folders.leftovers(name, branch)
    flow_folders.remove(name, branch, world.repo)

    assert listed == [folder / "attempts", folder]
    assert not folder.exists()


def test_releasing_the_flow_worktree_keeps_the_uncommitted_work_of_an_attempt(storage_root, graph_cards, git_remote):
    slot = git_slot(graph_cards, git_remote)
    held = WorktreeWorld(graph_cards, slot.base_root, slot.work("rev-parse", "HEAD"))
    directory, root, _ref = held.prepare("att_work", "work")
    (root / "left.txt").write_text("not committed\n", encoding="utf-8")
    flow_tree = slot.path
    assert directory.parent.parent == flow_tree.parent

    assert worktrees._cleanup_group_slot(slot.project_id, slot.group_id, force_discard=True) is True

    assert not flow_tree.exists()
    assert (root / "left.txt").read_text(encoding="utf-8") == "not committed\n"
    git.run(["status", "--porcelain"], root)


def test_a_work_folder_set_onto_attempts_is_never_deleted(storage_root, flow):
    number = storage_root / "src" / "p" / "flows" / "m" / "0001"
    attempts = number / "attempts"
    for work in (attempts, attempts / "key" / "tree", number, storage_root / "graph_attempts",
                 storage_root / "graph_attempts" / "p" / "key"):
        assert worktrees.flow_work_collision(work, number / "flow", None) is not None, work
    assert worktrees.flow_work_collision(number / "work", number / "flow", None) is None

    base = "${FLOWGATE_STORAGE_ROOT}/${FLOWGATE_FLOWS_BASE}/${FLOWGATE_GROUP}/${FLOWGATE_FLOW_NUMBER}"
    system_settings.set_value("flow_work_dir", base + "/attempts")
    assert worktrees.flow_work_target("p", "fg/flow/m/0001") is None
    system_settings.set_value("flow_work_dir", base + "/work")
    assert worktrees.flow_work_target("p", "fg/flow/m/0001") == number / "work"


@pytest.fixture
def stored_world(graph_cards, storage_root):
    """``world`` with its repository where the server keeps a base checkout: ``src/<project>/branches/main``."""
    repo = storage_root / "src" / project_name(graph_cards) / "branches" / "main"
    repo.mkdir(parents=True)
    git.run(["init", "-q", "-b", "main"], repo)
    git.run(["commit", "-q", "--allow-empty", "-m", "base"], repo)
    return WorktreeWorld(graph_cards, repo, git.run(["rev-parse", "HEAD"], repo))


def opened(graph, attempt_id):
    """What opening an attempt checks: its directory, its owner marker and its Git worktree."""
    _directory, root, branch, marker = workspace._marker(workspace.attempt(attempt_id), graph.project_id)
    workspace._validate_tree(root, branch, marker)
    return root


def test_the_server_start_leaves_an_attempt_with_a_branch_checked_out_where_it_is(storage_root, stored_world):
    graph = stored_world.graph
    # a branch-layout attempt has its own branch checked out
    directory, root, _ref = stored_world.prepare("att_branch", "ts")
    branch = workspace.merge_target.GRAPH_ATTEMPT_BRANCH_PREFIX + key_of("att_branch")
    git.run(["switch", "-q", "-c", branch], root)
    marker = json.loads((directory / "owner.json").read_text(encoding="utf-8"))
    del marker["ref"]
    (directory / "owner.json").write_text(json.dumps({**marker, "branch": branch}), encoding="utf-8")
    # a ref-layout attempt in which a branch was made by hand
    _other, other_root, _ref = stored_world.prepare("att_side", "ts_other")
    git.run(["switch", "-q", "-c", "side"], other_root)
    (other_root / "left.txt").write_text("not committed\n", encoding="utf-8")

    summary = src_layout_migration.run()

    assert (summary["moved"], summary["failed"]) == (0, 0), summary
    assert git.run(["symbolic-ref", "--short", "HEAD"], root) == branch
    assert git.run(["symbolic-ref", "--short", "HEAD"], other_root) == "side"
    assert (other_root / "left.txt").read_text(encoding="utf-8") == "not committed\n"
    assert not (stored_world.repo.parent / branch).exists() and not (stored_world.repo.parent / "side").exists()
    assert opened(graph, "att_branch") == root.resolve()
    git.run(["switch", "-q", "--detach"], other_root)       # a ref-layout attempt is opened detached only
    assert opened(graph, "att_side") == other_root.resolve()


def test_the_server_start_accepts_a_project_folder_that_holds_only_attempts(storage_root, world):
    _directory, root, _ref = world.prepare("att_new", "ts")      # its repository is outside this storage root

    summary = src_layout_migration.run()

    assert (summary["moved"], summary["failed"]) == (0, 0), summary
    assert opened(world.graph, "att_new") == root.resolve()


@pytest.fixture
def archivable(graph_cards, git_remote):
    """A Flow with a real Git worktree whose run is over, and the world its attempts are prepared in."""
    slot = git_slot(graph_cards, git_remote)
    graph_cards.run_status("idle")
    delivery_gate.job_worker()
    return slot, WorktreeWorld(graph_cards, slot.base_root, slot.work("rev-parse", "HEAD"))


def prepared_with_work(held_world):
    directory, root, ref = held_world.prepare("att_x", "work")
    (root / "left.txt").write_text("not committed\n", encoding="utf-8")
    return directory, root, ref


def assert_kept(held_world, directory, root, ref):
    assert (root / "left.txt").read_text(encoding="utf-8") == "not committed\n"
    assert git.run(["status", "--porcelain"], root) == "?? left.txt"
    assert git.run(["rev-parse", ref], held_world.repo) == held_world.base
    assert located(held_world.graph, "att_x") == directory


def assert_archived_beside_the_attempt(client, slot, directory):
    state = client.get(f"/api/v1/flows/{slot.group_id}/archive").json()
    assert state["archived"] is True and state["transition"] is None, state
    assert not slot.path.exists()
    assert [path.name for path in directory.parent.parent.iterdir()] == ["attempts"]


@pytest.mark.parametrize("held", ["dirty", "pending"])
def test_archiving_a_flow_keeps_an_attempt_that_is_still_needed(client, archivable, held):
    slot, held_world = archivable
    directory, root, ref = prepared_with_work(held_world)
    if held == "pending":       # its result is not in the Flow branch yet; this does not hold the archive back
        held_world.graph.set_result("att_x", "pending")

    response = client.post(f"/api/v1/flows/{slot.group_id}/archive")

    assert response.status_code == 200, response.json()
    assert_archived_beside_the_attempt(client, slot, directory)
    assert_kept(held_world, directory, root, ref)


def test_a_flow_with_a_running_attempt_is_not_archived(client, archivable):
    slot, held_world = archivable
    directory, root, ref = prepared_with_work(held_world)
    held_world.start_execution("att_x")

    response = client.post(f"/api/v1/flows/{slot.group_id}/archive")

    assert response.status_code == 409, response.json()
    assert slot.path.is_dir()
    assert_kept(held_world, directory, root, ref)


def test_an_archive_job_keeps_an_attempt_that_started_running_while_it_waited(client, archivable):
    slot, held_world = archivable
    directory, root, ref = prepared_with_work(held_world)
    ctx = locks.new_context("req")
    other = locks.acquire("M", slot.project_id, holder_kind="worktree_cleanup", ctx=ctx)
    assert other.ok, other
    try:
        queued = client.post(f"/api/v1/flows/{slot.group_id}/archive")
    finally:
        locks.release(ctx, other.lock_key)
    assert queued.status_code == 409, queued.json()
    held_world.start_execution("att_x")

    done = delivery_gate.run_job(queued.json()["error"]["params"]["job_id"])

    assert done["status"] == "succeeded", done
    assert_archived_beside_the_attempt(client, slot, directory)
    assert_kept(held_world, directory, root, ref)
