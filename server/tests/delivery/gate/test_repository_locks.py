"""Compare-and-set rows the gate's concurrency rests on: merge-session claims and resource locks, and two
holders racing for one Flow lock."""
import threading

import pytest

from flowgate.delivery.gate.repository import git_concurrency, merge_session_claim
from flowgate.infra.db import connection
from flowgate.infra.git.locks import manager
from testkit import seed
from testkit.fakes import infra_db
from testkit.seed import delivery_gate

T0, T1, T2 = "2026-01-05T09:00:00+09:00", "2026-01-05T09:05:00+09:00", "2026-01-05T09:10:00+09:00"


def take(merge_id, observed, token, owner="inst-a"):
    return merge_session_claim.take(merge_id, observed, token=token, owner=owner, purpose="resolve",
                                    claimed_at=T0, lease_until=T1)


@pytest.fixture
def merge_id(flow):
    """The open merge session the claims of a test are about."""
    return delivery_gate.merge_session(flow)


def test_claim_row_is_created_empty_once(merge_id):
    merge_session_claim.ensure_row(merge_id)
    merge_session_claim.ensure_row(merge_id)

    row = merge_session_claim.get(merge_id)

    assert row["merge_id"] == merge_id and row["claim_token"] is None and row["owner_instance_id"] is None


def test_free_claim_is_taken_by_exactly_one_caller(merge_id):
    merge_session_claim.ensure_row(merge_id)

    first = take(merge_id, None, "tok-a")
    second = take(merge_id, None, "tok-b", owner="inst-b")

    assert (first, second) == (1, 0)
    row = merge_session_claim.get(merge_id)
    assert row["claim_token"] == "tok-a" and row["owner_instance_id"] == "inst-a" and row["lease_until"] == T1


def test_claim_is_reclaimed_only_with_the_observed_token(merge_id):
    merge_session_claim.ensure_row(merge_id)
    assert take(merge_id, None, "tok-a") == 1

    stale = merge_session_claim.take(merge_id, "tok-wrong", token="tok-b", owner="inst-b", purpose="abort",
                                     claimed_at=T1, lease_until=T2)
    reclaimed = merge_session_claim.take(merge_id, "tok-a", token="tok-b", owner="inst-b", purpose="abort",
                                         claimed_at=T1, lease_until=T2,
                                         reclaimed={"owner": "inst-a", "purpose": "resolve",
                                                    "outcome": "lease_expired", "at": T1})

    assert (stale, reclaimed) == (0, 1)
    row = merge_session_claim.get(merge_id)
    assert row["claim_token"] == "tok-b" and row["last_owner_instance_id"] == "inst-a"
    assert row["last_outcome"] == "lease_expired"


def test_renew_and_release_need_the_holder_token(merge_id):
    merge_session_claim.ensure_row(merge_id)
    assert take(merge_id, None, "tok-a") == 1

    assert merge_session_claim.renew(merge_id, "tok-other", T2) == 0
    assert merge_session_claim.renew(merge_id, "tok-a", T2) == 1
    assert merge_session_claim.release(merge_id, "tok-other", owner="x", purpose="x", outcome="x", released_at=T2) == 0
    assert merge_session_claim.release(merge_id, "tok-a", owner="inst-a", purpose="resolve", outcome="done",
                                       released_at=T2) == 1

    row = merge_session_claim.get(merge_id)
    assert row["claim_token"] is None and row["last_outcome"] == "done" and row["last_released_at"] == T2
    assert take(merge_id, None, "tok-c") == 1


def lock(key="G:proj1:g1", ctx="ctx-a", epoch="e1", instance="inst-a"):
    git_concurrency.insert_lock(lock_key=key, domain="G", project_id="proj1", group_id="proj1.g1",
                                target_key=None, holder_ctx_id=ctx, holder_kind="branch_meta", job_id=None,
                                instance_id=instance, lock_epoch=epoch, hold_class="short",
                                acquired_at=T0, heartbeat_until=None)


@pytest.fixture
def instance(admin_user):
    """The server and the project that the locks of ``lock`` name."""
    seed.projects.create_project(admin_user, project_id="proj1")
    git_concurrency.insert_instance("inst-a", "node-1", 100, T0)
    return git_concurrency.get_instance("inst-a")


def test_second_holder_of_a_lock_key_is_refused(instance):
    lock()

    with pytest.raises(Exception) as refused:
        lock(ctx="ctx-b", epoch="e2")

    assert connection.is_unique_violation(refused.value), refused.value

    assert git_concurrency.get_resource_lock("G:proj1:g1")["holder_ctx_id"] == "ctx-a"
    assert [row["lock_key"] for row in git_concurrency.list_locks_in_scope("proj1")] == ["G:proj1:g1"]


def test_lock_is_released_only_by_its_holder_and_epoch(instance):
    lock()

    assert git_concurrency.delete_lock("G:proj1:g1", "ctx-b", "e1") == 0
    assert git_concurrency.delete_lock("G:proj1:g1", "ctx-a", "e-old") == 0
    assert git_concurrency.delete_lock("G:proj1:g1", "ctx-a", "e1") == 1
    assert git_concurrency.get_resource_lock("G:proj1:g1") is None


def test_protected_lock_survives_its_holder_release(instance):
    lock()

    assert git_concurrency.protect_lock("G:proj1:g1", "e1", "process_running", T1) == 1
    assert git_concurrency.delete_lock("G:proj1:g1", "ctx-a", "e1") == 0
    assert git_concurrency.recovery_release_lock("G:proj1:g1", "ctx-a") == 1
    assert git_concurrency.get_resource_lock("G:proj1:g1") is None


def test_repeated_heartbeat_or_protection_of_a_held_lock_is_not_a_lost_lock(store, instance):
    key = "G:proj1:g1"
    lock()

    with infra_db.mysql_rules(store):
        beats = [git_concurrency.heartbeat_long_lock(key, "e1", "ctx-a", T1) for _repeat in range(2)]
        other = git_concurrency.heartbeat_long_lock(key, "e1", "ctx-b", T1)
        marks = [git_concurrency.protect_lock(key, "e1", "process_running", T1) for _repeat in range(2)]
        gone = (git_concurrency.protect_lock(key, "e-old", "process_running", T1),
                git_concurrency.heartbeat_long_lock(key, "e1", "ctx-a", T1))

    assert (beats, other, marks, gone) == ([1, 1], 0, [1, 1], (0, 0))


def test_dead_instance_locks_are_listed_for_recovery(instance):
    lock()

    assert git_concurrency.list_unprotected_locks_of_non_alive(10) == []
    assert git_concurrency.mark_instance_dead("inst-a") == 1
    assert [row["lock_key"] for row in git_concurrency.list_unprotected_locks_of_non_alive(10)] == ["G:proj1:g1"]


def test_two_holders_racing_for_one_flow_lock_let_exactly_one_in(worker, flow):
    barrier = threading.Barrier(2)
    outcomes = []

    def contend():
        ctx = manager.new_context("req")
        barrier.wait(timeout=5)
        outcomes.append((ctx, manager.acquire("G", flow["project_id"], group_id=flow["group_id"],
                                              holder_kind="source_mutation", mode=manager.NO_WAIT, ctx=ctx)))

    threads = [threading.Thread(target=contend) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)

    [(winner_ctx, winner), (_, loser)] = sorted(outcomes, key=lambda pair: not pair[1].ok)
    assert (winner.ok, loser.kind) == (True, manager.BUSY), outcomes
    assert loser.blocker["holder_ctx_id"] == winner_ctx.ctx_id
    assert git_concurrency.get_resource_lock(winner.lock_key)["holder_ctx_id"] == winner_ctx.ctx_id
    manager.release(winner_ctx, winner.lock_key)
    assert git_concurrency.get_resource_lock(winner.lock_key) is None
