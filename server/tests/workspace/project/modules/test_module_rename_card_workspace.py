"""Changing a module identifier keeps the card workspaces of a project that has its own storage folder usable."""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from testkit import seed
from testkit.fakes import module_rename as faults
from testkit.seed.graph_test_cards import make_graph
from testkit.seed.module_rename import NEW, OLD, group_number, rename, renamed


@pytest.fixture
def split_storage(client, project, storage_root, tmp_path, monkeypatch):
    """The default storage is ``storage_root`` (the saved system setting, no environment variable) and the project
    keeps its own storage in another folder."""
    from flowgate.account.settings.repository import system_settings
    from flowgate.infra.storage import paths
    from flowgate.workspace.project.repository import projects

    system_settings.set_value("storage_root", str(storage_root))       # before the variable goes: never ./storage
    monkeypatch.delenv("FLOWGATE_STORAGE_DIR", raising=False)
    other = tmp_path / "project-storage"
    other.mkdir()
    pid = project["project_id"]
    projects.upsert_settings(pid, {**(projects.get_settings(pid) or {}), "storage_root_override": str(other)})
    assert paths.get_storage_root() == storage_root
    assert paths.get_storage_root(pid) == other
    return other


@pytest.fixture
def card_workspace(split_storage, project, admin_user, store, git_remote):
    """A Flow of the module with an active card attempt whose workspace is prepared, its run waiting."""
    from flowgate.flow.graph.run.execution import workspace
    from flowgate.infra.git import config
    from flowgate.infra.git.worktree import service

    pid = project["project_id"]
    flow = seed.flows.create_flow(project, module=OLD)
    graph = make_graph(flow, admin_user, store)
    config.save_config(pid, {"repo_url": git_remote().bare.as_uri(), "provider": "generic",
                             "base_branch": "main", "enabled": True})
    assert service.ensure_worktree(pid, OLD, flow["group_id"]) == "ok"
    attempt_id = graph.attempt("ts", input_commit=None, prepared=False)
    graph.run_status("running")
    workspace.prepare_attempt(attempt_id, project_id=pid, group_id=flow["group_id"])
    store._execute("UPDATE graph_runs SET status = 'idle', idle_reason = 'waiting' WHERE run_id = ?", [graph.run_id])
    directory = workspace.location(workspace.attempt(attempt_id), pid)[0]
    return SimpleNamespace(flow=flow, attempt_id=attempt_id, marker=directory / "owner.json",
                           root=workspace.source_root(attempt_id))


def test_a_card_workspace_is_still_used_after_the_rename_of_a_project_with_its_own_storage(
        client, project, storage_root, card_workspace):
    from flowgate.flow.graph.run.execution import workspace

    flow = card_workspace.flow

    response = rename(client, project)

    assert response.status_code == 200, response.text
    owner = json.loads(card_workspace.marker.read_text(encoding="utf-8"))
    assert owner["group_id"] == renamed(flow)
    tree = storage_root / "src" / project["project_name"] / "flows" / NEW / group_number(flow) / "flow"
    assert Path(owner["repository"]) == tree.resolve() and tree.is_dir()
    assert workspace.source_root(card_workspace.attempt_id) == card_workspace.root


def test_a_failed_rename_puts_the_owner_marker_back(project, card_workspace, monkeypatch):
    from flowgate.workspace.document.core import module_rename

    original = card_workspace.marker.read_bytes()
    seen = {}
    faults.database_write_fails(
        monkeypatch, lambda: seen.update(json.loads(card_workspace.marker.read_text(encoding="utf-8"))))

    with pytest.raises(RuntimeError, match="database write failed"):
        module_rename.rename_module(project["project_id"], OLD, NEW)

    assert seen["group_id"] == renamed(card_workspace.flow)          # it was rewritten before the failure
    assert card_workspace.marker.read_bytes() == original


def test_an_owner_marker_keeps_a_repository_that_did_not_move(project, storage_root, tmp_path):
    from flowgate.infra.storage import paths
    from flowgate.workspace.document.core import module_rename
    from flowgate.workspace.project.repository.module_rename import KeyRewriter

    flow = seed.flows.create_flow(project, module=OLD)
    name = paths.project_dir_name(project["project_id"])
    rw = KeyRewriter(project["project_id"], OLD, NEW, name)
    elsewhere = str(tmp_path / flow["group_id"] / "repository")       # the old Flow id in it, no worktree of the rename
    assert rw.text(elsewhere) != elsewhere
    marker = paths.get_storage_root() / "graph_attempts" / name / "attempt" / "owner.json"
    marker.parent.mkdir(parents=True)
    marker.write_text(json.dumps({"group_id": flow["group_id"], "repository": elsewhere}), encoding="utf-8")

    module_rename._rewrite_attempt_markers(project["project_id"], rw, [flow["group_id"]], [], [])

    assert json.loads(marker.read_text(encoding="utf-8")) == {"group_id": renamed(flow), "repository": elsewhere}
