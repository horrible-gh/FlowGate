"""Freshness of a Snapshot: what turns it stale and for whom the check is recorded (workflow event actor)."""
import pytest

from flowgate.ai.source.snapshot import access as snapshot_access
from testkit.seed import ai_source, infra_git

SYSTEM = "u-system"
PLAN = "notes/plan.txt"
BASE = "/api/v1/snapshots"


def stale_events(live):
    return ai_source.events(live.slot.project_id, "snapshot_stale")


def worker_status(api_client, live, snapshot) -> dict:
    response = api_client(token=live.run["raw_token"]).get(f"{BASE}/cli/{snapshot['snapshot_id']}/status")
    assert response.status_code == 200
    return response.json()["snapshot"]


@pytest.mark.parametrize("route", ["status", "access"])
def test_a_worker_reading_an_edited_snapshot_records_the_stale_verdict_for_the_run_owner(api_client, live, route):
    snapshot = live.snapshot()
    worker_client = api_client(token=live.run["raw_token"])
    ai_source.edit_keeping_mtime(live.slot.path / PLAN, b"plan v2\n")

    if route == "status":
        response = worker_client.get(f"{BASE}/cli/{snapshot['snapshot_id']}/status")
    else:
        response = worker_client.post(f"{BASE}/cli/{snapshot['snapshot_id']}/access",
                                      json={"operation": "read", "path": PLAN})

    assert response.status_code == 200 and response.json()["snapshot"]["status"] == "stale"
    [event] = stale_events(live)
    assert event["actor_user_id"] == live.run["owner"]["user_id"]
    assert (event["from_state"], event["to_state"]) == ("created", "created")
    assert event["metadata"]["source"] == "ai_run" and event["metadata"]["stale_reason"] == "scope_fingerprint_changed"


@pytest.mark.parametrize("who", ["a user", "nobody"])
def test_a_run_record_without_an_owner_is_recorded_for_the_system_user(live, outsider, who):
    snapshot = live.snapshot()
    ai_source.edit_keeping_mtime(live.slot.path / PLAN, b"plan v2\n")
    run = {"project_id": live.slot.project_id, "group_id": live.slot.group_id,
           "run_id": live.run["run_id"], "token_id": live.run["token_id"]}
    if who == "a user":
        run["issued_to"] = outsider["user_id"]

    meta = snapshot_access.status_metadata(run, snapshot["snapshot_id"])

    assert meta["status"] == "stale"
    [event] = stale_events(live)
    assert event["actor_user_id"] == (outsider["user_id"] if who == "a user" else SYSTEM)


@pytest.mark.parametrize("route", ["detail", "active"])
def test_the_session_routes_record_the_stale_verdict_for_the_signed_in_user(client, admin_user, live, route):
    snapshot = live.snapshot()
    ai_source.edit_keeping_mtime(live.slot.path / PLAN, b"plan v2\n")

    if route == "detail":
        response = client.get(f"{BASE}/{snapshot['snapshot_id']}")
    else:
        response = client.get(f"{BASE}/active", params={"project_id": live.slot.project_id, "group_id": live.slot.group_id})

    assert response.status_code == 200
    [event] = stale_events(live)
    assert event["actor_user_id"] == admin_user["user_id"] and event["metadata"]["source"] is None


def test_a_change_outside_the_snapshot_scope_keeps_it_active_and_records_nothing(api_client, live):
    snapshot = live.snapshot()
    (live.slot.path / "other.txt").write_text("outside\n", encoding="utf-8")

    meta = worker_status(api_client, live, snapshot)

    assert (meta["status"], meta["stale"], meta["current_worktree_validation_allowed"]) == ("active", False, True)
    assert stale_events(live) == []


def test_the_stale_verdict_is_recorded_once_and_survives_restoring_the_file(api_client, live):
    snapshot = live.snapshot()
    ai_source.edit_keeping_mtime(live.slot.path / PLAN, b"plan v2\n")
    first = worker_status(api_client, live, snapshot)
    ai_source.edit_keeping_mtime(live.slot.path / PLAN, b"plan v1\n")

    second = worker_status(api_client, live, snapshot)

    assert first["status"] == second["status"] == "stale"
    assert len(stale_events(live)) == 1


def test_a_snapshot_whose_worktree_is_gone_turns_stale_with_the_reason_source_unavailable(api_client, live):
    snapshot = live.snapshot()
    infra_git.directory_deleted(live.slot)

    meta = worker_status(api_client, live, snapshot)

    assert meta["status"] == "stale" and meta["current_worktree_validation_allowed"] is False
    [event] = stale_events(live)
    assert event["actor_user_id"] == live.run["owner"]["user_id"]
    assert event["metadata"]["stale_reason"] == "source_unavailable"
