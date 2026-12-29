"""Log lines of the server start's sweeps: routine results are counted per reason, faults keep a line of their own."""
import json
import logging

import pytest

from flowgate.delivery.gate.merge import review as git_service
from flowgate.flow.graph.run.execution import lines, workspace
from flowgate.infra.git import config
from testkit import seed
from testkit.seed.graph_test_cards import graph_cards, make_graph, world  # noqa: F401 (fixtures)

UNREGISTERED = git_service.SRC_ROOT_UNREGISTERED


@pytest.fixture
def warnings(caplog):
    """``warnings("text")``: the warnings logged so far that hold the text."""
    caplog.set_level(logging.WARNING)
    return lambda text: [entry.getMessage() for entry in caplog.records
                         if entry.levelno == logging.WARNING and text in entry.getMessage()]


@pytest.fixture
def released_flows(graph_cards, project, admin_user, store):  # noqa: F811
    """Two Flows whose run is completed and whose worktree was released, in a project with git on."""
    config.save_config(project["project_id"], {"repo_url": "https://git.invalid/repo.git", "provider": "generic",
                                               "base_branch": "main", "enabled": True})
    flow_ids = [graph_cards.flow_id, make_graph(seed.flows.create_flow(project), admin_user, store).flow_id]
    for number, flow_id in enumerate(flow_ids):
        git_service.db_git.register_worktree(flow_id, project["project_id"], f"fg/flow/none/{number}")
        git_service.db_git.unregister_worktree(flow_id)
    return flow_ids


def test_the_line_sweep_counts_flows_with_a_released_worktree(released_flows, warnings):
    assert sorted(lines.recover()) == sorted(released_flows)

    status = git_service.db_git.get_state(released_flows[0])["status"]
    assert warnings("effective_src_root") == [
        f"effective_src_root: base tree for 2 completed Flow(s) at the server start ({UNREGISTERED}, status={status})"]


def test_checks_after_the_sweep_name_their_flow_once(released_flows, project, warnings):
    lines.recover()

    found = [git_service.effective_src_root_ex(project["project_id"], released_flows[0]) for _read in range(3)]

    assert found == [(None, UNREGISTERED)] * 3
    assert len(warnings(f"effective_src_root: base tree for {released_flows[0]} ({UNREGISTERED}")) == 1


def test_a_missing_worktree_folder_keeps_its_own_line_in_the_sweep(released_flows, project, warnings):
    git_service.db_git.register_worktree(released_flows[0], project["project_id"], "fg/flow/none/0")

    lines.recover()

    logged = warnings("effective_src_root")
    assert len(logged) == 2
    assert any(f"base tree for {released_flows[0]} ({git_service.SRC_ROOT_DIR_MISSING}" in line for line in logged)
    assert any("base tree for 1 completed Flow(s)" in line for line in logged)


def test_the_workspace_sweep_counts_dirty_trees_and_records_each(world, warnings):  # noqa: F811
    for attempt_id in ("att_one", "att_two"):
        _directory, root, _ref = world.prepare(attempt_id, "ts")
        (root / "scenario.log").write_text("left\n", encoding="utf-8")

    workspace.cleanup_finished()

    assert warnings("preserved") == ["Graph attempt workspaces preserved by the clean-up of ended attempts: "
                                     "2 reason=dirty detail=status"]
    assert world.preserved("att_one") == world.preserved("att_two") == ["dirty"]


def test_a_workspace_that_cannot_be_checked_keeps_its_own_line(world, warnings):  # noqa: F811
    directory, _root, _ref = world.prepare("att_odd", "ts")
    path = directory / workspace.merge_target.OWNER_MARKER
    path.write_text(json.dumps({**json.loads(path.read_text(encoding="utf-8")), "group_id": "other"}), encoding="utf-8")

    workspace.cleanup_finished()

    logged = warnings("preserved")
    assert len(logged) == 1 and logged[0].startswith(
        "Graph attempt workspace preserved: att_odd reason=unverifiable")


def test_a_single_cleanup_names_its_attempt(world, warnings):  # noqa: F811
    _directory, root, _ref = world.prepare("att_one", "ts")
    (root / "scenario.log").write_text("left\n", encoding="utf-8")

    workspace.cleanup_ended("att_one")

    assert warnings("preserved") == ["Graph attempt workspace preserved: att_one reason=dirty detail=status"]
