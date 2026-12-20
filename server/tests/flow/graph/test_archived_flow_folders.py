"""Archived Flows whose folders were left behind (``GET /projects/{project_id}/archived-flow-folders``) and their
explicit cleanup (``POST .../archived-flow-folders/cleanup``). The listing changes nothing. The cleanup pins the work
with the Git archive preserve before any folder goes and keeps the Flow archived; a Flow with work in progress, or one
whose preserve fails, keeps every folder, and so does a sweep for the ``flow`` worktree no preserve would pin."""
from pathlib import Path

import pytest

from flowgate.delivery.gate.merge import review as git_service
from flowgate.delivery.gate.repository import git_integration
from flowgate.flow.graph.canvas import flow_archive
from flowgate.infra.git.worktree import service as worktree
from flowgate.workspace.document.inbox import routes_git_archive
from flowgate.workspace.project.repository import groups
from testkit import seed
from testkit.seed import delivery_gate

WORK = "draft.txt"


def git(cwd, *args) -> str:
    proc = git_service._run_git(list(args), cwd=cwd)
    assert proc.returncode == 0, proc.stderr
    return (proc.stdout or "").strip()


@pytest.fixture
def git_flow(project, git_remote, storage_root):
    """A Flow of a project connected to a real repository, its branch and worktree created."""
    delivery_gate.connect_git(project, git_remote("main"))
    flow = seed.flows.create_flow(project)
    state = delivery_gate.open_worktree(flow)
    delivery_gate.job_worker()
    path = delivery_gate.worktree_path(flow, state)
    return {**flow, "branch": state["branch"], "path": path, "number": path.parent,
            "base": git_service._base_root_of(flow["project_id"]),
            "segment": routes_git_archive._git_archive_ref_segment(flow["group_id"])}


@pytest.fixture
def legacy_flow(git_flow, admin_user):
    """A Flow archived before the archive cleaned up its source: only the mark changed. Its worktree holds
    uncommitted work, line 2 has a worktree with a commit the Flow branch does not hold, and ``work`` is there."""
    flow = git_flow
    (flow["path"] / WORK).write_text("work in progress\n", encoding="utf-8")
    name = worktree.line_branch_name(flow["branch"], 2)
    line_root = flow["number"] / "line" / "02"
    git(flow["base"], "branch", name, flow["branch"])
    git(flow["base"], "worktree", "add", str(line_root), name)
    (line_root / "line.txt").write_text("line work\n", encoding="utf-8")
    git(line_root, "add", "line.txt")
    git(line_root, "-c", "user.name=Tester", "-c", "user.email=tester@example.com", "commit", "-m", "line work")
    (flow["number"] / "work").mkdir()
    (flow["number"] / "work" / "copy.txt").write_text("copy\n", encoding="utf-8")
    assert groups.set_archive(flow["group_id"], True, admin_user["user_id"])
    return {**flow, "line": name, "line_root": line_root}


def listing(client, flow) -> dict:
    response = client.get(f"/api/v1/projects/{flow['project_id']}/archived-flow-folders")
    assert response.status_code == 200, response.json()
    return {item["flow_id"]: item for item in response.json()["flows"]}


def cleanup(client, flow, body=None):
    body = {"confirm": True, "flow_ids": [flow["group_id"]]} if body is None else body
    return client.post(f"/api/v1/projects/{flow['project_id']}/archived-flow-folders/cleanup", json=body)


def archive_refs(flow) -> list[str]:
    listed = git(flow["base"], "for-each-ref", "--format=%(refname)", f"refs/flowgate/archive/{flow['segment']}")
    return sorted(listed.splitlines())


def untouched(flow) -> bool:
    return ((flow["path"] / WORK).is_file() and (flow["line_root"] / "line.txt").is_file()
            and (flow["number"] / "work" / "copy.txt").is_file() and archive_refs(flow) == []
            and routes_git_archive._git_archive_record(flow["group_id"]) is None
            and bool(git_service.db_git.get_state(flow["group_id"])["worktree_registered"]))


def test_the_listing_names_every_folder_that_would_go_and_changes_nothing(client, legacy_flow):
    entry = listing(client, legacy_flow)[legacy_flow["group_id"]]

    assert entry["mode"] == "preserve" and entry["skipped"] is False and entry["reason"] is None, entry
    assert entry["branch"] == legacy_flow["branch"]
    assert [Path(p).name for p in entry["folders"]] == ["flow", "02", "work", "line", legacy_flow["number"].name]
    assert untouched(legacy_flow)
    assert flow_archive._transition(legacy_flow["group_id"]) is None
    assert groups.is_archived(legacy_flow["group_id"])


def test_the_cleanup_pins_the_work_removes_the_folders_and_keeps_the_flow_archived(client, legacy_flow):
    flow_id = legacy_flow["group_id"]

    response = cleanup(client, legacy_flow)

    assert response.status_code == 200, response.json()
    [result] = response.json()["flows"]
    assert result["flow_id"] == flow_id and result["outcome"] == "cleaned" and result["left"] == [], result
    assert not legacy_flow["number"].exists()
    prefix = f"refs/flowgate/archive/{legacy_flow['segment']}"
    assert archive_refs(legacy_flow) == [f"{prefix}/head", f"{prefix}/lines/02", f"{prefix}/stash"]
    state = client.get(f"/api/v1/flows/{flow_id}/archive").json()
    assert state["archived"] is True and state["transition"] is None, state
    assert flow_id not in listing(client, legacy_flow)

    restored = client.post(f"/api/v1/flows/{flow_id}/restore")

    assert restored.status_code == 200 and restored.json()["archived"] is False, restored.json()
    assert (legacy_flow["path"] / WORK).read_text(encoding="utf-8") == "work in progress\n"
    assert git_service._ref_exists(legacy_flow["base"], f"refs/heads/{legacy_flow['line']}")


def test_the_cleanup_runs_only_when_explicitly_confirmed(client, legacy_flow):
    unconfirmed = cleanup(client, legacy_flow, {"flow_ids": [legacy_flow["group_id"]]})
    malformed = cleanup(client, legacy_flow, {"confirm": True, "flow_ids": "all"})
    nulled = cleanup(client, legacy_flow, {"confirm": True, "flow_ids": None})

    assert unconfirmed.status_code == 422, unconfirmed.json()
    fields = [item["field"] for item in unconfirmed.json()["error"]["params"]["errors"]]
    assert fields == ["confirm"]
    assert malformed.status_code == 422, malformed.json()
    assert nulled.status_code == 422, nulled.json()           # null is not "every Flow"
    assert [item["field"] for item in nulled.json()["error"]["params"]["errors"]] == ["flow_ids"]
    assert untouched(legacy_flow) and legacy_flow["number"].is_dir()


def test_a_flow_with_work_in_progress_is_listed_as_skipped_and_left_alone(client, legacy_flow):
    git_integration.create_session(legacy_flow["group_id"], ["shared.txt"], kind="merge")

    entry = listing(client, legacy_flow)[legacy_flow["group_id"]]
    response = cleanup(client, legacy_flow)

    assert entry["skipped"] is True and entry["reason"] == "merge_session_open", entry
    assert response.status_code == 200, response.json()
    [result] = response.json()["flows"]
    assert result["outcome"] == "skipped" and result["reason"] == "merge_session_open", result
    assert untouched(legacy_flow)
    assert groups.is_archived(legacy_flow["group_id"])


def test_a_failed_preserve_deletes_nothing_and_keeps_the_flow_archived(client, legacy_flow):
    # A partial archive stash of an interrupted preserve plus newer uncommitted work: the preserve refuses.
    head = git(legacy_flow["base"], "rev-parse", f"refs/heads/{legacy_flow['branch']}")
    stash = f"refs/flowgate/archive/{legacy_flow['segment']}/stash"
    git(legacy_flow["base"], "update-ref", stash, head)

    response = cleanup(client, legacy_flow)

    assert response.status_code == 200, response.json()
    [result] = response.json()["flows"]
    assert result["outcome"] == "failed" and result["reason"] == "archive_retry_conflict", result
    assert (legacy_flow["path"] / WORK).is_file() and (legacy_flow["number"] / "work" / "copy.txt").is_file()
    assert (legacy_flow["line_root"] / "line.txt").is_file()
    assert git_service.db_git.get_state(legacy_flow["group_id"])["worktree_registered"]
    state = client.get(f"/api/v1/flows/{legacy_flow['group_id']}/archive").json()
    assert state["archived"] is True and state["transition"] is None, state


def test_what_an_archived_flow_left_beside_its_complete_archive_is_swept(client, git_flow):
    flow_id = git_flow["group_id"]
    archived = client.post(f"/api/v1/flows/{flow_id}/archive")
    (git_flow["number"] / "line" / "05").mkdir(parents=True)
    (git_flow["number"] / "line" / "05" / "left.txt").write_text("left\n", encoding="utf-8")

    entry = listing(client, git_flow)[flow_id]
    response = cleanup(client, git_flow, {"confirm": True})

    assert archived.status_code == 200 and archived.json()["archived"] is True, archived.json()
    assert entry["mode"] == "sweep" and entry["skipped"] is False, entry
    assert [Path(p).name for p in entry["folders"]] == ["05", "line", git_flow["number"].name]
    assert response.status_code == 200, response.json()
    assert [(r["flow_id"], r["outcome"]) for r in response.json()["flows"]] == [(flow_id, "cleaned")]
    assert not git_flow["number"].exists()
    assert groups.is_archived(flow_id)


def test_the_routes_need_the_project_permissions(api_client, legacy_flow, outsider):
    path = f"/api/v1/projects/{legacy_flow['project_id']}/archived-flow-folders"

    assert api_client().get(path).status_code == 401
    assert api_client(outsider).get(path).status_code == 403
    assert api_client(outsider).post(f"{path}/cleanup", json={"confirm": True}).status_code == 403
    assert untouched(legacy_flow)


def test_a_flow_worktree_left_beside_a_complete_archive_is_listed_and_kept(client, git_flow):
    flow_id = git_flow["group_id"]
    archived = client.post(f"/api/v1/flows/{flow_id}/archive")
    git_flow["path"].mkdir(parents=True)                      # what the slot release did not take away
    (git_flow["path"] / WORK).write_text("not in the archive\n", encoding="utf-8")

    entry = listing(client, git_flow)[flow_id]
    named = cleanup(client, git_flow)
    every = cleanup(client, git_flow, {"confirm": True})

    assert archived.status_code == 200 and archived.json()["archived"] is True, archived.json()
    assert entry["mode"] == "sweep" and entry["folders"] == [], entry
    assert [Path(p).name for p in entry["kept"]] == ["flow"], entry
    assert entry["skipped"] is True and entry["reason"] == "flow_worktree_left", entry
    for response in (named, every):
        assert response.status_code == 200, response.json()
        assert [(r["flow_id"], r["outcome"], r["reason"]) for r in response.json()["flows"]] == [
            (flow_id, "skipped", "flow_worktree_left")]
    assert (git_flow["path"] / WORK).read_text(encoding="utf-8") == "not in the archive\n"
    assert groups.is_archived(flow_id)


def test_the_sweep_keeps_a_flow_worktree_that_no_preserve_would_pin(client, legacy_flow):
    git_integration.unregister_worktree(legacy_flow["group_id"])   # not live: no preserve, only a sweep

    entry = listing(client, legacy_flow)[legacy_flow["group_id"]]
    response = cleanup(client, legacy_flow)

    assert entry["mode"] == "sweep" and entry["skipped"] is False, entry
    assert [Path(p).name for p in entry["kept"]] == ["flow"], entry
    assert "flow" not in [Path(p).name for p in entry["folders"]], entry
    assert response.status_code == 200, response.json()
    [result] = response.json()["flows"]
    assert result["outcome"] == "partial" and Path(result["left"][0]).name == "flow", result
    assert (legacy_flow["path"] / WORK).read_text(encoding="utf-8") == "work in progress\n"
    assert not (legacy_flow["number"] / "work").exists()
    assert archive_refs(legacy_flow) == [] and groups.is_archived(legacy_flow["group_id"])


def test_a_flow_that_cannot_be_judged_fails_alone_and_the_next_is_cleaned(client, legacy_flow, project, admin_user):
    broken = seed.flows.create_flow(project)
    assert groups.set_archive(broken["group_id"], True, admin_user["user_id"])
    # A damaged archive record (its branch is no name): judging this Flow raises.
    routes_git_archive._save_git_archive_record({"group_id": broken["group_id"], "status": "archived", "branch": 7},
                                                admin_user["user_id"])

    entry = listing(client, legacy_flow)[broken["group_id"]]
    response = cleanup(client, legacy_flow,
                       {"confirm": True, "flow_ids": [broken["group_id"], legacy_flow["group_id"]]})

    assert entry["skipped"] is True and entry["reason"] == "unreadable", entry
    assert response.status_code == 200, response.json()
    assert [(r["flow_id"], r["outcome"], r.get("reason")) for r in response.json()["flows"]] == [
        (broken["group_id"], "failed", "internal_error"), (legacy_flow["group_id"], "cleaned", None)]
    assert not legacy_flow["number"].exists()
    assert groups.is_archived(broken["group_id"]) and groups.is_archived(legacy_flow["group_id"])
