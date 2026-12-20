"""Flow archive and restore of a Flow with Git integration (``POST /flows/{flow_id}/archive`` / ``.../restore``): the
Git archive preserve pins the work to ``refs/flowgate/archive/...`` and the Flow's folder
(``flows/<module>/<number>/``: ``flow``, ``line/NN``, ``work``) is emptied; the restore brings the branch, its line
branches and the uncommitted work of the Flow and line worktrees back. The Flow is archived only once its preserve job
ended well: a job waiting for a lock leaves the Flow in its archive transition (a restore is refused meanwhile), and a
job that fails later takes the mark back. ``flow_folders`` lists and removes what a Flow leaves beside its worktree."""
from contextlib import contextmanager

import pytest

from flowgate.delivery.gate.merge import review as git_service
from flowgate.delivery.gate.merge import flow_folders
from flowgate.infra.git.locks import manager as locks
from flowgate.infra.git.worktree import service as worktree
from flowgate.workspace.document.inbox import routes_git_archive
from flowgate.workspace.project.repository import projects
from testkit import seed
from testkit.seed import delivery_gate

WORK = "draft.txt"


@pytest.fixture
def repo_flow(project, git_remote, storage_root):
    """A Flow of a project connected to a real repository, its branch and worktree created, gate jobs run here."""
    delivery_gate.connect_git(project, git_remote("main"))
    flow = seed.flows.create_flow(project)
    state = delivery_gate.open_worktree(flow)
    delivery_gate.job_worker()
    path = delivery_gate.worktree_path(flow, state)
    return {**flow, "branch": state["branch"], "path": path, "number": path.parent,
            "base": git_service._base_root_of(flow["project_id"]),
            "project_name": projects.get_by_id(flow["project_id"])["project_name"],
            "segment": routes_git_archive._git_archive_ref_segment(flow["group_id"])}


def git(cwd, *args) -> str:
    proc = git_service._run_git(list(args), cwd=cwd)
    assert proc.returncode == 0, proc.stderr
    return (proc.stdout or "").strip()


def add_line(flow) -> tuple[str, str]:
    """Line 2 of the Flow: its branch with one commit the Flow branch does not hold, in its worktree ``line/02``."""
    name = worktree.line_branch_name(flow["branch"], 2)
    root = flow["number"] / "line" / "02"
    git(flow["base"], "branch", name, flow["branch"])
    git(flow["base"], "worktree", "add", str(root), name)
    (root / "line.txt").write_text("line work\n", encoding="utf-8")
    git(root, "add", "line.txt")
    git(root, "-c", "user.name=Tester", "-c", "user.email=tester@example.com", "commit", "-m", "line work")
    return name, git(flow["base"], "rev-parse", f"refs/heads/{name}")


def archive_refs(flow) -> list[str]:
    listed = git(flow["base"], "for-each-ref", "--format=%(refname)", f"refs/flowgate/archive/{flow['segment']}")
    return sorted(listed.splitlines())


@contextmanager
def holding_m(flow):
    """Another Git operation holds the project's M: the preserve job waits (queued) until it is let go."""
    ctx = locks.new_context("req")
    held = locks.acquire("M", flow["project_id"], holder_kind="worktree_cleanup", ctx=ctx)
    assert held.ok, held
    try:
        yield
    finally:
        locks.release(ctx, held.lock_key)


def archive_state(client, flow) -> dict:
    return client.get(f"/api/v1/flows/{flow['group_id']}/archive").json()


def test_archiving_pins_the_work_to_refs_and_empties_the_flow_folder(client, repo_flow):
    (repo_flow["path"] / WORK).write_text("work in progress\n", encoding="utf-8")
    line, tip = add_line(repo_flow)
    (repo_flow["number"] / "work").mkdir()
    (repo_flow["number"] / "work" / "copy.txt").write_text("copy\n", encoding="utf-8")

    response = client.post(f"/api/v1/flows/{repo_flow['group_id']}/archive")

    assert response.status_code == 200, response.json()
    assert response.json()["archived"] is True
    assert not repo_flow["number"].exists()
    prefix = f"refs/flowgate/archive/{repo_flow['segment']}"
    assert archive_refs(repo_flow) == [f"{prefix}/head", f"{prefix}/lines/02", f"{prefix}/stash"]
    assert git(repo_flow["base"], "rev-parse", f"{prefix}/lines/02") == tip
    assert not git_service._ref_exists(repo_flow["base"], f"refs/heads/{repo_flow['branch']}")
    assert not git_service._ref_exists(repo_flow["base"], f"refs/heads/{line}")


def test_restoring_brings_the_branch_its_lines_and_the_uncommitted_work_back(client, repo_flow):
    (repo_flow["path"] / WORK).write_text("work in progress\n", encoding="utf-8")
    line, tip = add_line(repo_flow)
    client.post(f"/api/v1/flows/{repo_flow['group_id']}/archive")

    response = client.post(f"/api/v1/flows/{repo_flow['group_id']}/restore")

    assert response.status_code == 200, response.json()
    assert response.json()["archived"] is False
    assert (repo_flow["path"] / WORK).read_text(encoding="utf-8") == "work in progress\n"
    assert git(repo_flow["base"], "rev-parse", f"refs/heads/{line}") == tip
    assert archive_refs(repo_flow) == []
    assert git_service.db_git.get_state(repo_flow["group_id"])["worktree_registered"]
    assert routes_git_archive._git_archive_record(repo_flow["group_id"]) is None


def test_a_refused_git_archive_leaves_the_flow_unarchived_and_its_folders_in_place(client, repo_flow):
    # A partial archive stash left by an interrupted preserve plus newer uncommitted work: the preserve refuses.
    head = git(repo_flow["base"], "rev-parse", f"refs/heads/{repo_flow['branch']}")
    git(repo_flow["base"], "update-ref", f"refs/flowgate/archive/{repo_flow['segment']}/stash", head)
    (repo_flow["path"] / WORK).write_text("newer work\n", encoding="utf-8")
    (repo_flow["number"] / "work").mkdir()

    response = client.post(f"/api/v1/flows/{repo_flow['group_id']}/archive")

    assert response.status_code == 409, response.json()
    assert response.json()["error"]["code"] == "archive_retry_conflict"
    assert client.get(f"/api/v1/flows/{repo_flow['group_id']}/archive").json()["archived"] is False
    assert (repo_flow["path"] / WORK).is_file() and (repo_flow["number"] / "work").is_dir()


def test_a_flow_without_a_worktree_changes_only_its_mark(client, project, git_remote, storage_root):
    delivery_gate.connect_git(project, git_remote("main"))
    flow = seed.flows.create_flow(project)

    archived = client.post(f"/api/v1/flows/{flow['group_id']}/archive")
    restored = client.post(f"/api/v1/flows/{flow['group_id']}/restore")

    assert archived.status_code == 200 and archived.json()["archived"] is True, archived.json()
    assert restored.status_code == 200 and restored.json()["archived"] is False, restored.json()
    assert routes_git_archive._git_archive_record(flow["group_id"]) is None


def test_the_uncommitted_work_of_a_line_worktree_is_archived_and_comes_back(client, repo_flow):
    line, tip = add_line(repo_flow)
    line_root = repo_flow["number"] / "line" / "02"
    (line_root / "line.txt").write_text("line changed\n", encoding="utf-8")
    (line_root / "new.txt").write_text("line untracked\n", encoding="utf-8")
    prefix = f"refs/flowgate/archive/{repo_flow['segment']}"

    archived = client.post(f"/api/v1/flows/{repo_flow['group_id']}/archive")
    refs = archive_refs(repo_flow)
    gone = not repo_flow["number"].exists()
    restored = client.post(f"/api/v1/flows/{repo_flow['group_id']}/restore")

    assert archived.status_code == 200 and archived.json()["archived"] is True, archived.json()
    assert refs == [f"{prefix}/head", f"{prefix}/line-stash/02", f"{prefix}/lines/02"] and gone
    assert restored.status_code == 200 and restored.json()["archived"] is False, restored.json()
    assert (line_root / "line.txt").read_text(encoding="utf-8") == "line changed\n"
    assert (line_root / "new.txt").read_text(encoding="utf-8") == "line untracked\n"
    assert git(repo_flow["base"], "rev-parse", f"refs/heads/{line}") == tip
    assert archive_refs(repo_flow) == []


def test_an_archive_waiting_for_a_lock_is_archived_only_when_its_job_ends(client, repo_flow):
    (repo_flow["path"] / WORK).write_text("work in progress\n", encoding="utf-8")
    flow_id = repo_flow["group_id"]

    with holding_m(repo_flow):
        queued = client.post(f"/api/v1/flows/{flow_id}/archive")
        # before the job wrote any archive record: the restore must not take the mark back under it
        restore = client.post(f"/api/v1/flows/{flow_id}/restore")
        waiting = archive_state(client, repo_flow)
    kept = (repo_flow["path"] / WORK).is_file() and routes_git_archive._git_archive_record(flow_id) is None
    done = delivery_gate.run_job(queued.json()["error"]["params"]["job_id"])

    assert queued.status_code == 409, queued.json()
    error = queued.json()["error"]
    assert error["code"] == "git_busy" and error["params"]["queued"] is True
    assert error["params"]["transition"]["op"] == "archive"
    assert restore.status_code == 409 and restore.json()["error"]["code"] == "archive_in_progress", restore.json()
    assert waiting["archived"] is False and waiting["transition"]["op"] == "archive"
    assert waiting["eligible"] is False and waiting["reason"] == "archive_in_progress"
    assert kept
    assert done["status"] == "succeeded", done
    state = archive_state(client, repo_flow)
    assert state["archived"] is True and state["transition"] is None, state
    assert not repo_flow["number"].exists()
    prefix = f"refs/flowgate/archive/{repo_flow['segment']}"
    assert archive_refs(repo_flow) == [f"{prefix}/head", f"{prefix}/stash"]


def test_an_archive_that_fails_after_waiting_takes_the_mark_back_and_deletes_nothing(client, repo_flow):
    (repo_flow["path"] / WORK).write_text("newer work\n", encoding="utf-8")
    (repo_flow["number"] / "work").mkdir()

    with holding_m(repo_flow):
        queued = client.post(f"/api/v1/flows/{repo_flow['group_id']}/archive")
        # meanwhile a partial archive stash appears: the job refuses when it finally runs
        head = git(repo_flow["base"], "rev-parse", f"refs/heads/{repo_flow['branch']}")
        git(repo_flow["base"], "update-ref", f"refs/flowgate/archive/{repo_flow['segment']}/stash", head)
    done = delivery_gate.run_job(queued.json()["error"]["params"]["job_id"])

    assert queued.status_code == 409 and queued.json()["error"]["params"]["queued"] is True, queued.json()
    assert done["status"] == "failed" and done["last_error_code"] == "archive_retry_conflict", done
    state = archive_state(client, repo_flow)
    assert state["archived"] is False and state["transition"] is None and state["eligible"] is True, state
    assert (repo_flow["path"] / WORK).is_file() and (repo_flow["number"] / "work").is_dir()
    assert git_service.db_git.get_state(repo_flow["group_id"])["worktree_registered"]


def test_asking_again_drives_a_waiting_archive_and_sweeps_what_an_archived_flow_left(client, repo_flow):
    flow_id = repo_flow["group_id"]
    with holding_m(repo_flow):
        queued = client.post(f"/api/v1/flows/{flow_id}/archive")

    again = client.post(f"/api/v1/flows/{flow_id}/archive")
    (repo_flow["number"] / "line" / "05").mkdir(parents=True)
    (repo_flow["number"] / "line" / "05" / "left.txt").write_text("left\n", encoding="utf-8")
    swept = client.post(f"/api/v1/flows/{flow_id}/archive")

    assert queued.status_code == 409, queued.json()
    assert again.status_code == 200 and again.json()["archived"] is True, again.json()
    assert swept.status_code == 200 and swept.json()["archived"] is True, swept.json()
    assert not repo_flow["number"].exists()


def test_flow_folders_lists_without_deleting_then_removes_all_but_the_flow_worktree(repo_flow):
    number = repo_flow["number"]
    (number / "line" / "03").mkdir(parents=True)
    (number / "line" / "03" / "left.txt").write_text("left\n", encoding="utf-8")
    (number / "work").mkdir()

    listed = flow_folders.leftovers(repo_flow["project_name"], repo_flow["branch"], repo_flow["base"])
    still = (number / "line" / "03").is_dir() and (number / "work").is_dir()
    removed = flow_folders.remove(repo_flow["project_name"], repo_flow["branch"], repo_flow["base"])

    assert [p.name for p in listed] == ["03", "work", "line"] and still
    assert not (number / "line").exists() and not (number / "work").exists()
    assert repo_flow["path"].is_dir() and number.is_dir()
    assert removed["kept"] == [str(number)]
