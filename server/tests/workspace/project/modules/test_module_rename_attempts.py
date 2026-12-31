"""Changing a module's identifier with Graph attempt worktrees on disk: those in a Flow's ``attempts/`` move with
it, those in ``graph_attempts`` stay, and a move that fails leaves everything as it was."""
import json
from dataclasses import dataclass
from pathlib import Path

import pytest

from flowgate.flow.graph.run.execution import workspace
from flowgate.infra.storage.paths import project_dir_name
from testkit import git, seed
from testkit.seed import workspace_project as workflows

OLD, NEW = "old", "fresh"


@dataclass
class Attempt:
    attempt_id: str
    directory: Path


class Repository:
    """The base checkout and the Flow worktree of one Flow of ``OLD``, with attempts beside it."""

    def __init__(self, storage_root, project):
        workflows.enable_git(project)
        self.storage_root, self.project = storage_root, project
        self.flow = seed.flows.create_flow(project, module=OLD)
        self.number = self.flow["group_id"].rsplit(".", 1)[-1]
        self.src = storage_root / "src" / project["project_name"]
        self.base = self.src / "branches" / "main"
        self.base.mkdir(parents=True)
        git.run(["init", "-q", "-b", "main"], self.base)
        git.run(["commit", "-q", "--allow-empty", "-m", "init"], self.base)
        self.head = git.run(["rev-parse", "HEAD"], self.base)
        git.run(["worktree", "add", "-q", "-b", f"fg/flow/{OLD}/{self.number}", str(self.flow_tree(OLD))], self.base)

    def flow_tree(self, module):
        return self.src / "flows" / module / self.number / "flow"

    def attempts(self, module):
        return self.src / "flows" / module / self.number / "attempts"

    def attempt(self, attempt_id, *, legacy=False):
        key = workspace.merge_target.workspace_key(attempt_id)
        parent = (self.storage_root / "graph_attempts" / project_dir_name(self.project["project_id"])
                  if legacy else self.attempts(OLD))
        directory = parent / key
        directory.mkdir(parents=True)
        ref = workspace.ATTEMPT_REF_PREFIX + key
        git.run(["update-ref", ref, self.head], self.base)
        git.run(["worktree", "add", "-q", "--detach", str(directory / "tree"), ref], self.base)
        common = git.run(["rev-parse", "--path-format=absolute", "--git-common-dir"], self.base)
        marker = {"owner": "graph_node_attempt", "attempt_id": attempt_id,
                  "project_id": self.project["project_id"], "group_id": self.flow["group_id"], "ref": ref,
                  "input_commit": self.head, "repository": str(self.flow_tree(OLD).resolve()), "common_dir": common}
        (directory / "owner.json").write_text(json.dumps(marker), encoding="utf-8")
        (directory / "tree" / "left.txt").write_text(attempt_id, encoding="utf-8")
        return Attempt(attempt_id, directory)

    def assert_opens(self, attempt_id, group_id, directory):
        """What ``source_root`` checks: the directory, its owner marker and a working Git worktree."""
        row = {"attempt_id": attempt_id, "group_id": group_id}
        found, root, name, marker = workspace._marker(row, self.project["project_id"])
        assert found.resolve() == directory.resolve()
        workspace._validate_tree(root, name, marker)
        assert git.run(["status", "--porcelain"], root) == "?? left.txt"
        return marker


def rename(client, project):
    return client.patch(f"/api/v1/projects/{project['project_id']}/modules/{OLD}", json={"name": NEW})


def test_attempts_still_open_after_the_rename(client, project, storage_root):
    repository = Repository(storage_root, project)
    new = repository.attempt("att_new")
    old = repository.attempt("att_old", legacy=True)
    group_id = repository.flow["group_id"].replace(f".{OLD}.", f".{NEW}.")

    response = rename(client, project)

    assert response.status_code == 200, response.text
    moved = repository.attempts(NEW) / new.directory.name
    assert not repository.attempts(OLD).exists() and old.directory.is_dir()
    for attempt_id, directory in (("att_new", moved), ("att_old", old.directory)):
        marker = repository.assert_opens(attempt_id, group_id, directory)
        assert Path(marker["repository"]) == repository.flow_tree(NEW).resolve()


def test_an_attempt_that_cannot_move_rolls_the_rename_back(client, project, storage_root):
    from flowgate.workspace.project.repository import groups

    repository = Repository(storage_root, project)
    attempts = sorted([repository.attempt("att_a"), repository.attempt("att_b")], key=lambda a: a.directory.name)
    attempts.append(repository.attempt("att_old", legacy=True))
    # the last one moved in order: the one before it has moved by then and has to come back.
    git.run(["worktree", "lock", str(attempts[1].directory / "tree")], repository.base)
    markers = [(a.directory / "owner.json").read_text(encoding="utf-8") for a in attempts]

    response = rename(client, project)

    assert response.status_code == 500 and response.json()["code"] == "module_rename_git_failed", response.text
    assert groups.get_by_id(repository.flow["group_id"])["module"] == OLD
    assert repository.flow_tree(OLD).is_dir() and not repository.attempts(NEW).exists()
    for attempt, marker in zip(attempts, markers):
        assert (attempt.directory / "owner.json").read_text(encoding="utf-8") == marker
        repository.assert_opens(attempt.attempt_id, repository.flow["group_id"], attempt.directory)


def test_an_attempts_folder_of_the_new_name_that_is_taken_is_refused(client, project, storage_root):
    repository = Repository(storage_root, project)
    attempt = repository.attempt("att_new")
    taken = repository.attempts(NEW) / attempt.directory.name
    taken.mkdir(parents=True)

    response = rename(client, project)

    assert response.status_code == 409 and response.json()["code"] == "module_rename_path_exists", response.text
    assert attempt.directory.is_dir() and repository.flow_tree(OLD).is_dir()


def test_rename_of_a_project_with_its_own_storage_root_still_rewrites_the_attempts(client, project, storage_root,
                                                                                   tmp_path, monkeypatch):
    from flowgate.account.settings.repository import system_settings
    from flowgate.workspace.project.repository import projects

    # without the environment variable the project's override applies to its documents, not to Flow folders.
    system_settings.set_value("storage_root", str(storage_root))
    own = tmp_path / "own"
    own.mkdir()
    projects.upsert_settings(project["project_id"], {"storage_root_override": str(own)})
    monkeypatch.delenv("FLOWGATE_STORAGE_DIR")
    repository = Repository(storage_root, project)
    attempt = repository.attempt("att_old", legacy=True)
    group_id = repository.flow["group_id"].replace(f".{OLD}.", f".{NEW}.")

    response = rename(client, project)

    assert response.status_code == 200, response.text
    repository.assert_opens("att_old", group_id, attempt.directory)
