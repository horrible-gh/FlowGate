"""Group archive and restore (``POST /projects/{project_id}/modules/{module}/archive`` / ``.../restore``): each Flow of
the Group is archived through the Flow archive (its work pinned, its folder emptied) and only those Flows come back
with the Group restore. Only a person who may change the project's documents may do either. All or nothing: a Flow with
work in progress refuses the Group before anything changes, a Flow whose preserve is refused or left waiting takes back
every Flow archived so far, and a Flow that cannot go back yet stays in the Group's record until its job in the Runner
or a new Group request takes it back. The archived Flow folder listing names the Flows of a Group that was archived
before the Group archive cleaned them up."""
import json
import time
from contextlib import contextmanager

import pytest

from flowgate.account.settings.repository import system_settings
from flowgate.delivery.gate.merge import review as git_service
from flowgate.delivery.gate.repository import git_integration
from flowgate.flow.graph.canvas import flow_archive, group_archive
from flowgate.infra.git.locks import manager as locks
from flowgate.workspace.document.inbox import routes_git_archive
from flowgate.workspace.project.repository import groups, module_archive
from testkit import seed
from testkit.seed import delivery_gate
from testkit.fakes.flow_graph_group_archive import (  # noqa: F401  (fixtures)
    claimed_jobs, race_after_group_record_read, race_after_member_archive, restore_refused_once,
)

MODULE = "core"
WORK = "draft.txt"


@pytest.fixture
def connected(project, git_remote, storage_root):
    """The project connected to a real repository; gate jobs run here."""
    delivery_gate.connect_git(project, git_remote("main"))
    return project


def git(cwd, *args) -> str:
    proc = git_service._run_git(list(args), cwd=cwd)
    assert proc.returncode == 0, proc.stderr
    return (proc.stdout or "").strip()


def git_flow(project) -> dict:
    """A Flow of the Group with its branch and worktree, holding uncommitted work."""
    flow = seed.flows.create_flow(project, module=MODULE)
    state = delivery_gate.open_worktree(flow)
    delivery_gate.job_worker()
    path = delivery_gate.worktree_path(flow, state)
    (path / WORK).write_text("work in progress\n", encoding="utf-8")
    return {**flow, "branch": state["branch"], "path": path, "number": path.parent,
            "base": git_service._base_root_of(flow["project_id"]),
            "segment": routes_git_archive._git_archive_ref_segment(flow["group_id"])}


def group(client, project, action: str):
    return client.post(f"/api/v1/projects/{project['project_id']}/modules/{MODULE}/{action}")


def flow_state(client, flow) -> dict:
    return client.get(f"/api/v1/flows/{flow['group_id']}/archive").json()


def record_of(project) -> dict | None:
    raw = system_settings.get_value(group_archive._key(project["project_id"], MODULE))
    return json.loads(raw) if raw else None


def archive_refs(flow) -> list[str]:
    listed = git(flow["base"], "for-each-ref", "--format=%(refname)", f"refs/flowgate/archive/{flow['segment']}")
    return sorted(listed.splitlines())


def outcomes(body: dict) -> set:
    return {(entry["flow_id"], entry["outcome"]) for entry in body}


def job_of(flow) -> dict:
    """The job of the Flow's transition under way."""
    marker = flow_archive._transition(flow["group_id"])
    assert marker is not None
    _state, job = flow_archive._outcome(flow["group_id"], marker)
    assert job is not None, marker
    return job


@contextmanager
def holding_m(flow):
    ctx = locks.new_context("req")
    held = locks.acquire("M", flow["project_id"], holder_kind="worktree_cleanup", ctx=ctx)
    assert held.ok, held
    try:
        yield
    finally:
        locks.release(ctx, held.lock_key)


def test_the_group_archive_archives_each_flow_and_its_restore_brings_back_only_those(client, connected):
    project = connected
    pinned = git_flow(project)
    plain = seed.flows.create_flow(project, module=MODULE)            # no worktree: only its mark changes
    own = seed.flows.create_flow(project, module=MODULE)              # archived on its own before the Group
    assert client.post(f"/api/v1/flows/{own['group_id']}/archive").json()["archived"] is True

    archived = group(client, project, "archive")
    gone = not pinned["number"].exists()
    refs = archive_refs(pinned)
    marks = [flow_state(client, flow)["archived"] for flow in (pinned, plain, own)]
    restored = group(client, project, "restore")

    assert archived.status_code == 200 and archived.json()["archived"] is True, archived.json()
    assert outcomes(archived.json()["flows"]) == {
        (pinned["group_id"], "archived"), (plain["group_id"], "archived"), (own["group_id"], "separate")}
    prefix = f"refs/flowgate/archive/{pinned['segment']}"
    assert gone and refs == [f"{prefix}/head", f"{prefix}/stash"]
    assert marks == [True, True, True]
    assert restored.status_code == 200 and restored.json()["archived"] is False, restored.json()
    assert outcomes(restored.json()["flows"]) == {(pinned["group_id"], "restored"), (plain["group_id"], "restored")}
    assert (pinned["path"] / WORK).read_text(encoding="utf-8") == "work in progress\n"
    assert archive_refs(pinned) == []
    assert [flow_state(client, flow)["archived"] for flow in (pinned, plain, own)] == [False, False, True]
    assert record_of(project) is None


def test_only_a_person_who_may_change_the_project_archives_or_restores_its_group(client, api_client, connected,
                                                                                 admin_user):
    project = connected
    pinned = git_flow(project)
    viewer = api_client(seed.users.create_user(
        project_roles=[{"project_id": project["project_id"], "role_id": "role_viewer"}]))
    document = seed.documents.create_document(pinned, admin_user)
    worker = api_client(token=seed.tokens.issue_worker_token(document, admin_user)["raw_token"])

    read_only = group(viewer, project, "archive")
    as_worker = group(worker, project, "archive")
    unchanged = ((pinned["path"] / WORK).is_file(), archive_refs(pinned), groups.is_archived(pinned["group_id"]),
                 module_archive.is_archived(project["project_id"], MODULE), record_of(project))
    assert group(client, project, "archive").status_code == 200
    restore_refused = group(viewer, project, "restore")

    assert read_only.status_code == 403 and read_only.json()["code"] == "project_access_denied", read_only.json()
    assert as_worker.status_code == 403 and as_worker.json()["code"] == "token_kind_not_allowed", as_worker.json()
    assert unchanged == (True, [], False, False, None)
    assert restore_refused.status_code == 403 and restore_refused.json()["code"] == "project_access_denied"
    assert module_archive.is_archived(project["project_id"], MODULE) and groups.is_archived(pinned["group_id"])
    assert not pinned["number"].exists()


def test_a_flow_with_work_in_progress_refuses_the_whole_group_and_changes_nothing(client, connected):
    project = connected
    pinned = git_flow(project)
    busy = git_flow(project)
    git_integration.create_session(busy["group_id"], ["shared.txt"], kind="merge")

    response = group(client, project, "archive")

    body = response.json()
    assert response.status_code == 409 and body["code"] == "group_archive_blocked", body
    assert body["details"]["flows"] == [{"flow_id": busy["group_id"], "title": busy["title"], "outcome": "blocked",
                                         "reason": "merge_session_open"}]
    assert (pinned["path"] / WORK).is_file() and (busy["path"] / WORK).is_file() and archive_refs(pinned) == []
    assert flow_state(client, pinned)["archived"] is False and flow_state(client, busy)["archived"] is False
    assert not module_archive.is_archived(project["project_id"], MODULE)
    assert record_of(project) is None


def test_a_refused_preserve_takes_back_the_flows_already_archived(client, connected):
    project = connected
    first = git_flow(project)
    second = git_flow(project)
    assert first["group_id"] < second["group_id"]                  # the Group archives its Flows in id order
    # A partial archive stash beside newer uncommitted work: the second Flow's preserve refuses.
    head = git(second["base"], "rev-parse", f"refs/heads/{second['branch']}")
    git(second["base"], "update-ref", f"refs/flowgate/archive/{second['segment']}/stash", head)

    response = group(client, project, "archive")

    body = response.json()
    assert response.status_code == 409 and body["code"] == "archive_retry_conflict", body
    assert body["details"]["flow_id"] == second["group_id"] and body["details"]["rollback_complete"] is True
    assert outcomes(body["details"]["flows"]) == {(second["group_id"], "not_archived"), (first["group_id"], "restored")}
    assert (first["path"] / WORK).read_text(encoding="utf-8") == "work in progress\n" and archive_refs(first) == []
    assert (second["path"] / WORK).is_file()
    assert flow_state(client, first)["archived"] is False and flow_state(client, second)["archived"] is False
    assert not module_archive.is_archived(project["project_id"], MODULE)
    assert record_of(project) is None


def test_a_member_that_cannot_go_back_stays_in_the_record_until_a_group_request_takes_it_back(
        client, connected, restore_refused_once):  # noqa: F811
    project = connected
    first = git_flow(project)
    second = git_flow(project)
    head = git(second["base"], "rev-parse", f"refs/heads/{second['branch']}")
    git(second["base"], "update-ref", f"refs/flowgate/archive/{second['segment']}/stash", head)

    stopped = group(client, project, "archive")
    record = record_of(project)
    still = groups.is_archived(first["group_id"])
    retried = group(client, project, "restore")

    body = stopped.json()
    assert stopped.status_code == 409 and body["code"] == "archive_retry_conflict", body
    assert body["details"]["rollback_complete"] is False
    assert outcomes(body["details"]["flows"]) == {(second["group_id"], "not_archived"), (first["group_id"], "archived")}
    assert record["state"] == "rolling_back" and record["flows"] == [first["group_id"]] and record["owner"] is None
    assert restore_refused_once == [first["group_id"]]
    assert still is True and not module_archive.is_archived(project["project_id"], MODULE)
    assert retried.status_code == 200 and retried.json()["archived"] is False, retried.json()
    assert outcomes(retried.json()["flows"]) == {(first["group_id"], "restored")}
    assert (first["path"] / WORK).read_text(encoding="utf-8") == "work in progress\n" and archive_refs(first) == []
    assert flow_state(client, first)["archived"] is False and record_of(project) is None


def test_a_preserve_left_waiting_is_withdrawn_and_the_group_stays_unarchived(client, connected):
    project = connected
    pinned = git_flow(project)

    with holding_m(pinned):
        response = group(client, project, "archive")

    body = response.json()
    assert response.status_code == 409 and body["code"] == "git_busy", body
    assert outcomes(body["details"]["flows"]) == {(pinned["group_id"], "not_archived")}
    state = flow_state(client, pinned)
    assert state["archived"] is False and state["transition"] is None, state
    assert (pinned["path"] / WORK).is_file() and routes_git_archive._git_archive_record(pinned["group_id"]) is None
    assert not module_archive.is_archived(project["project_id"], MODULE) and record_of(project) is None


def test_a_waiting_preserve_that_cannot_be_withdrawn_is_taken_back_by_the_runner_alone(
        client, connected, claimed_jobs):  # noqa: F811
    project = connected
    pinned = git_flow(project)

    with holding_m(pinned):
        response = group(client, project, "archive")
    record = record_of(project)
    undo = flow_archive._transition(pinned["group_id"]).get("undo")
    # Only the Runner from here on: no request or read of the Flow or the Group.
    preserved = delivery_gate.run_job(job_of(pinned)["job_id"])
    restore = job_of(pinned)
    restored = delivery_gate.run_job(restore["job_id"])

    body = response.json()
    assert response.status_code == 409 and body["code"] == "git_busy", body
    assert outcomes(body["details"]["flows"]) == {(pinned["group_id"], "archive_pending")}
    assert record["state"] == "rolling_back" and record["flows"] == [pinned["group_id"]] and record["owner"] is None
    assert undo is True
    assert preserved["status"] == "succeeded" and restore["kind"] == "archive_restore", restore
    assert restored["status"] == "succeeded", restored
    assert flow_archive._transition(pinned["group_id"]) is None and not groups.is_archived(pinned["group_id"])
    assert (pinned["path"] / WORK).read_text(encoding="utf-8") == "work in progress\n"
    assert record_of(project) is None and not module_archive.is_archived(project["project_id"], MODULE)


def test_a_group_restore_left_waiting_keeps_the_group_archived_until_the_runner_restores_its_flows(client, connected):
    project = connected
    pinned = git_flow(project)
    assert group(client, project, "archive").status_code == 200

    with holding_m(pinned):
        waiting = group(client, project, "restore")
    record = record_of(project)
    marked = module_archive.is_archived(project["project_id"], MODULE)
    restored = delivery_gate.run_job(job_of(pinned)["job_id"])

    body = waiting.json()
    assert waiting.status_code == 409 and body["code"] == "group_restore_pending", body
    assert outcomes(body["details"]["flows"]) == {(pinned["group_id"], "restore_pending")}
    assert record["state"] == "restoring" and record["flows"] == [pinned["group_id"]] and record["owner"] is None
    assert marked is True
    assert restored["status"] == "succeeded", restored
    assert not module_archive.is_archived(project["project_id"], MODULE) and record_of(project) is None
    assert not groups.is_archived(pinned["group_id"])
    assert (pinned["path"] / WORK).read_text(encoding="utf-8") == "work in progress\n"


def test_a_flow_added_to_the_group_while_it_is_archived_is_archived_with_it(
        client, connected, race_after_member_archive):  # noqa: F811
    project = connected
    first = seed.flows.create_flow(project, module=MODULE)
    added = []
    race_after_member_archive(lambda: added.append(seed.flows.create_flow(project, module=MODULE)))

    response = group(client, project, "archive")

    assert response.status_code == 200 and response.json()["archived"] is True, response.json()
    assert outcomes(response.json()["flows"]) == {(first["group_id"], "archived"), (added[0]["group_id"], "archived")}
    assert groups.is_archived(added[0]["group_id"])
    assert sorted(record_of(project)["flows"]) == sorted([first["group_id"], added[0]["group_id"]])


def test_a_group_archived_before_lists_its_flows_and_the_group_restore_undoes_their_cleanup(client, connected,
                                                                                           admin_user):
    project = connected
    pinned = git_flow(project)
    # The Group archive of before: only the Group's mark changed.
    assert module_archive.set_archive(project["project_id"], MODULE, True, admin_user["user_id"]) is None

    listing = client.get(f"/api/v1/projects/{project['project_id']}/archived-flow-folders")
    cleaned = client.post(f"/api/v1/projects/{project['project_id']}/archived-flow-folders/cleanup",
                          json={"confirm": True, "flow_ids": [pinned["group_id"]]})
    gone = not pinned["number"].exists()
    archived = flow_state(client, pinned)["archived"]
    restored = group(client, project, "restore")

    assert listing.status_code == 200, listing.json()
    [entry] = [item for item in listing.json()["flows"] if item["flow_id"] == pinned["group_id"]]
    assert entry["group_mark_only"] is True and entry["mode"] == "preserve" and entry["skipped"] is False, entry
    assert cleaned.status_code == 200, cleaned.json()
    assert outcomes(cleaned.json()["flows"]) == {(pinned["group_id"], "cleaned")}
    assert gone and archived is True
    assert restored.status_code == 200 and restored.json()["archived"] is False, restored.json()
    assert outcomes(restored.json()["flows"]) == {(pinned["group_id"], "restored")}
    assert (pinned["path"] / WORK).read_text(encoding="utf-8") == "work in progress\n"
    assert flow_state(client, pinned)["archived"] is False


def test_the_cleanup_of_a_flow_whose_group_restore_ended_meanwhile_changes_nothing(
        client, connected, admin_user, race_after_group_record_read):  # noqa: F811
    project = connected
    pinned = git_flow(project)
    assert module_archive.set_archive(project["project_id"], MODULE, True, admin_user["user_id"]) is None
    # The restore of the Group (no members, no record) ends right after the cleanup read the Group's record.
    race_after_group_record_read(lambda: module_archive.set_archive(project["project_id"], MODULE, False, None))

    cleaned = client.post(f"/api/v1/projects/{project['project_id']}/archived-flow-folders/cleanup",
                          json={"confirm": True, "flow_ids": [pinned["group_id"]]})

    assert cleaned.status_code == 200, cleaned.json()
    [entry] = cleaned.json()["flows"]
    assert (entry["outcome"], entry["reason"]) == ("skipped", "not_archived"), entry
    assert (pinned["path"] / WORK).is_file() and archive_refs(pinned) == []
    assert not groups.is_archived(pinned["group_id"]) and flow_archive._transition(pinned["group_id"]) is None
    assert record_of(project) is None


def test_a_group_archive_under_way_refuses_another_and_a_stopped_one_is_taken_over_with_its_members(
        client, project, admin_user):
    member = seed.flows.create_flow(project, module=MODULE)    # marked by the request that stopped, its member
    other = seed.flows.create_flow(project, module=MODULE)
    assert groups.set_archive(member["group_id"], True, admin_user["user_id"])
    key = group_archive._key(project["project_id"], MODULE)
    record = {"project_id": project["project_id"], "module": MODULE, "state": "archiving",
              "flows": [member["group_id"]], "owner": "running", "instance": None, "actor": admin_user["user_id"],
              "since": "2026-01-01T00:00:00+09:00", "beat": time.time() - group_archive.LEASE_SEC - 1}
    system_settings.set_value(key, json.dumps(record), value_type="json")

    group_archive._live.add("running")                         # still running in this process, however long
    try:
        refused = group(client, project, "archive")
    finally:
        group_archive._live.discard("running")
    system_settings.set_value(key, json.dumps({**record, "instance": "inst_gone"}), value_type="json")
    taken_over = group(client, project, "archive")
    sealed = record_of(project)
    restored = group(client, project, "restore")

    assert refused.status_code == 409 and refused.json()["code"] == "group_archive_in_progress", refused.json()
    assert taken_over.status_code == 200 and taken_over.json()["archived"] is True, taken_over.json()
    assert outcomes(taken_over.json()["flows"]) == {(member["group_id"], "archived"), (other["group_id"], "archived")}
    assert sealed["state"] == "archived" and sorted(sealed["flows"]) == sorted([member["group_id"],
                                                                                other["group_id"]])
    assert restored.status_code == 200, restored.json()
    assert outcomes(restored.json()["flows"]) == {(member["group_id"], "restored"), (other["group_id"], "restored")}
    assert not groups.is_archived(member["group_id"]) and not groups.is_archived(other["group_id"])


def test_a_request_whose_record_was_taken_over_marks_no_flow_afterwards(project, admin_user):
    flow = seed.flows.create_flow(project, module=MODULE)
    actor = admin_user["user_id"]
    claim = group_archive._claim(project["project_id"], MODULE, group_archive.ARCHIVING, actor)
    try:
        system_settings.set_value(group_archive._key(project["project_id"], MODULE),
                                  json.dumps({**claim.record, "owner": "another"}), value_type="json")
        with pytest.raises(group_archive._Lost):
            flow_archive.archive_member(flow["group_id"], actor, group_archive._authorize,
                                        lambda: claim.add(flow["group_id"]))
    finally:
        claim.close()

    assert not groups.is_archived(flow["group_id"])
    assert json.loads(system_settings.get_value(group_archive._key(project["project_id"], MODULE)))["flows"] == []
