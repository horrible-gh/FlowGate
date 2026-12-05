"""The confirm gate's Git publish on a real bare remote, as a transition table of its decision.

    accepted -> succeeded                 merge + push of the frozen group result
    accepted -> succeeded                 push refused (push_remote_ahead), remote synced, pushed again
    accepted -> failed                    commit mode push refused (no sync) / target moved after acceptance
    failed -> accepted (retry) -> failed  the same frozen intent judged again
    failed -> canceled (cancel / Stop)    no effect outside; the gate takes a new confirm
    accepted -> recovery_required         sync conflict handed to the merge review
    recovery_required -> abandoned        resolve: abandon

The remote is moved ahead from the seed clone (another writer), never through the product.
"""
import pytest

from flowgate.delivery.gate.decisions import repository as decisions
from flowgate.delivery.gate.jobs import store as jobs
from testkit import git
from testkit.seed import delivery_gate

MERGE_PUSH = {"merge_mode": "merge", "merge_target": "origin", "push": True}


@pytest.fixture
def publishing(worker, worktree_flow, connected, remote):
    return {"flow": worktree_flow, "project": connected, "remote": remote,
            "base": delivery_gate.base_checkout(connected)}


def work(flow, name, text):
    """The group's integrated result: a commit on the Flow branch."""
    (flow["path"] / name).write_text(text, encoding="utf-8")
    git.run(["add", name], flow["path"])
    git.run(["commit", "-m", f"work {name}"], flow["path"])
    return git.run(["rev-parse", "HEAD"], flow["path"])


def base_commit(base, name, text):
    (base / name).write_text(text, encoding="utf-8")
    git.run(["add", name], base)
    git.run(["commit", "-m", f"base {name}"], base)
    return git.run(["rev-parse", "HEAD"], base)


def rev(repo, ref):
    return git.run(["rev-parse", ref], repo)


def contains(repo, older, newer):
    return git.run(["merge-base", older, newer], repo) == older


def confirm(client, run, request_id):
    response = client.post(f"/api/v1/runs/{run['run_id']}/nodes/{run['gate']}/gate-decision",
                           json={"decision": "confirm", "request_id": request_id})
    assert response.status_code == 202, response.json()
    body = response.json()
    return body["decision"]["decision_id"], body["job"]["job_id"]


def act(client, run, did, action, body):
    return client.post(f"/api/v1/runs/{run['run_id']}/nodes/{run['gate']}/gate-decisions/{did}/{action}", json=body)


def current(client, run):
    response = client.get(f"/api/v1/flows/{run['flow_id']}/runs/current")
    assert response.status_code == 200, response.json()
    return response.json()["run"]


def gate_status(client, run):
    return next(row["status"] for row in current(client, run)["node_runs"] if row["node_key"] == run["gate"])


def moved_target(client, gate_run, publishing):
    """A merge + push confirm whose target branch moved on the base checkout after the acceptance: failed."""
    run = gate_run(**MERGE_PUSH)
    work(publishing["flow"], "ours.txt", "ours\n")
    did, jid = confirm(client, run, "moved-1")
    base_commit(publishing["base"], "target.txt", "another writer\n")
    job = delivery_gate.run_job(jid)
    assert (job["phase_note"], job["last_error_code"]) == ("gate_failed", "target_moved"), job
    assert decisions.get(did)["status"] == "failed"
    return run, did, jid


def test_merge_with_push_publishes_the_frozen_result_and_confirms_the_gate(client, gate_run, publishing):
    run = gate_run(**MERGE_PUSH)
    frozen = work(publishing["flow"], "feature.txt", "feature\n")
    did, jid = confirm(client, run, "publish-1")
    assert (decisions.get(did)["status"], jobs.get_job(jid)["status"]) == ("accepted", "pending")
    assert gate_status(client, run) == "open"

    job = delivery_gate.run_job(jid)

    assert job["status"] == "succeeded", job
    decision = decisions.get(did)
    assert (decision["status"], decision["frozen_sha"]) == ("succeeded", frozen)
    assert rev(publishing["base"], "refs/heads/main") == frozen == rev(publishing["remote"].bare, "refs/heads/main")
    phases = {row["phase"]: row["status"] for row in decisions.effects_of(did)}
    assert phases.items() >= {"snapshot": "succeeded", "merge": "succeeded", "push": "succeeded"}.items(), phases
    assert gate_status(client, run) == "done"
    history = client.get(f"/api/v1/runs/{run['run_id']}/nodes/{run['gate']}/gate-decisions")
    assert history.status_code == 200 and history.json()["latest"]["decision_id"] == did


def test_push_refused_because_the_remote_went_ahead_is_synced_and_pushed_again(client, gate_run, publishing):
    run = gate_run(**MERGE_PUSH)
    frozen = work(publishing["flow"], "ours.txt", "ours\n")
    did, jid = confirm(client, run, "sync-1")
    theirs = delivery_gate.remote_commit(publishing["remote"], "main", "theirs.txt", "theirs\n")

    job = delivery_gate.run_job(jid)

    assert job["status"] == "succeeded", job
    push, sync = decisions.effect(did, "push"), decisions.effect(did, "remote_sync")
    assert push["evidence"]["rejections"][0]["code"] == "push_remote_ahead"
    assert push["evidence"]["rejected_rounds"] == 1 and push["attempt_count"] == 2
    assert sync["status"] == "succeeded" and sync["evidence"]["remote_head"] == theirs
    pushed = rev(publishing["remote"].bare, "refs/heads/main")
    assert pushed == sync["evidence"]["sync_commit"] == push["evidence"]["sent_sha"]
    assert contains(publishing["remote"].bare, theirs, pushed) and contains(publishing["remote"].bare, frozen, pushed)
    assert decisions.get(did)["target_sha"] == frozen          # the applied SHA stays the merge result
    assert decisions.effect(did, "merge")["attempt_count"] == 1


def test_commit_mode_push_refused_by_a_remote_ahead_parks_without_a_sync(client, gate_run, publishing):
    run = gate_run(merge_mode="commit", merge_target="origin", push=True)
    frozen = work(publishing["flow"], "local.txt", "local\n")
    did, jid = confirm(client, run, "commit-1")
    branch = publishing["flow"]["branch"]
    if branch not in publishing["remote"].branches():
        publishing["remote"].git("push", "origin", f"main:refs/heads/{branch}")
    theirs = delivery_gate.remote_commit(publishing["remote"], branch, "remote.txt", "remote\n")

    job = delivery_gate.run_job(jid)

    assert (job["status"], job["last_error_code"]) == ("recovery_required", "push_remote_ahead"), job
    assert decisions.get(did)["status"] == "failed" and decisions.effect(did, "remote_sync") is None
    assert rev(publishing["remote"].bare, f"refs/heads/{branch}") == theirs
    assert rev(publishing["flow"]["path"], "HEAD") == frozen
    canceled = act(client, run, did, "cancel", {"request_id": "cancel-1",
                                                "expected_decision_version": decisions.get(did)["decision_version"]})
    assert canceled.status_code == 200, canceled.json()
    assert decisions.get(did)["status"] == "canceled" and jobs.get_job(jid)["status"] == "cancelled"
    assert gate_status(client, run) == "open"


def test_target_moved_after_acceptance_parks_the_run_and_stop_cancels_the_decision(client, gate_run, publishing):
    run, did, jid = moved_target(client, gate_run, publishing)
    assert current(client, run)["status"] == "idle"

    stopped = client.post(f"/api/v1/runs/{run['run_id']}/stop", json={})

    assert stopped.status_code == 200, stopped.json()
    assert current(client, run)["idle_reason"] == "stopped"
    assert decisions.get(did)["status"] == "canceled"


def test_failed_decision_is_retried_then_canceled_and_a_new_confirm_publishes(client, gate_run, publishing):
    run, did, jid = moved_target(client, gate_run, publishing)
    version = decisions.get(did)["decision_version"]

    retried = act(client, run, did, "retry", {"request_id": "retry-1", "expected_decision_version": version})
    assert retried.status_code == 202, retried.json()
    assert (decisions.get(did)["status"], jobs.get_job(jid)["status"]) == ("accepted", "pending")
    replay = act(client, run, did, "retry", {"request_id": "retry-1", "expected_decision_version": version})
    assert replay.status_code == 202, replay.json()
    assert delivery_gate.run_job(jid)["last_error_code"] == "target_moved"
    stale = act(client, run, did, "cancel", {"request_id": "cancel-1", "expected_decision_version": version})
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "gate_context_changed"

    canceled = act(client, run, did, "cancel", {"request_id": "cancel-2",
                                                "expected_decision_version": decisions.get(did)["decision_version"]})

    assert canceled.status_code == 200, canceled.json()
    assert decisions.get(did)["status"] == "canceled" and jobs.get_job(jid)["status"] == "cancelled"
    after = act(client, run, did, "retry", {"request_id": "retry-2",
                                            "expected_decision_version": decisions.get(did)["decision_version"]})
    assert after.status_code == 409 and after.json()["error"]["code"] == "gate_decision_not_retryable"
    second, second_job = confirm(client, run, "moved-2")
    assert delivery_gate.run_job(second_job)["status"] == "succeeded"
    assert decisions.get(second)["status"] == "succeeded" and gate_status(client, run) == "done"
    assert rev(publishing["remote"].bare, "refs/heads/main") == rev(publishing["base"], "refs/heads/main")


def test_sync_conflict_goes_to_the_merge_review_and_resolve_abandons_the_decision(client, gate_run, publishing):
    run = gate_run(**MERGE_PUSH)
    work(publishing["flow"], "shared.txt", "group side\n")
    did, jid = confirm(client, run, "conflict-1")
    theirs = delivery_gate.remote_commit(publishing["remote"], "main", "shared.txt", "remote side\n")

    job = delivery_gate.run_job(jid)

    assert (job["status"], job["phase_note"], job["last_error_code"]) == (
        "recovery_required", "gate_conflict", "merge_conflict"), job
    assert decisions.get(did)["status"] == "recovery_required"
    sync = decisions.effect(did, "remote_sync")
    assert sync["status"] == "pending" and sync["evidence"]["conflict"] is True
    merge_id = int(sync["evidence"]["merge_id"])
    conflicts = client.get(f"/api/v1/groups/{run['flow_id']}/git/merge/{merge_id}/conflicts")
    assert conflicts.status_code == 200 and "shared.txt" in str(conflicts.json())
    version = decisions.get(did)["decision_version"]
    refused = act(client, run, did, "retry", {"request_id": "retry-1", "expected_decision_version": version})
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "gate_decision_not_retryable"
    aborted = client.post(f"/api/v1/groups/{run['flow_id']}/git/merge/{merge_id}/abort")
    assert aborted.status_code == 200, aborted.json()

    resolved = act(client, run, did, "resolve", {
        "request_id": "resolve-1", "expected_decision_version": decisions.get(did)["decision_version"],
        "resolution": "abandon", "reason": "The remote change wins", "evidence_version": decisions.evidence_version(did),
        "evidence_refs": decisions.evidence_refs(did)})

    assert resolved.status_code == 200, resolved.json()
    assert decisions.get(did)["status"] == "abandoned" and jobs.get_job(jid)["status"] == "cancelled"
    assert rev(publishing["remote"].bare, "refs/heads/main") == theirs
    assert gate_status(client, run) == "pending"


def test_remote_sync_without_a_completed_group_merge_is_refused(client, publishing):
    flow = publishing["flow"]

    response = client.post(f"/api/v1/groups/{flow['group_id']}/git/remote-sync", json={"target_branch": "main"})

    assert response.status_code == 409, response.json()
    assert response.json()["error"]["code"] == "merge_result_missing"
