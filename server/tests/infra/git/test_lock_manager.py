"""The lock manager: keys, the lock order, re-entry, waiting groups and a dead owner's rows."""
import pytest

from flowgate.infra import db  # noqa: F401  (loaded first: the git modules import each other in a cycle)
from flowgate.infra.git.locks import manager as locks
from testkit.seed import infra_git as seed_git


def take(project_id, group_id, ctx, kind="source_mutation"):
    """One try at the G lock of a Flow (``job`` mode: a busy lock answers at once)."""
    return locks.acquire("G", project_id, group_id=group_id, holder_kind=kind, ctx=ctx, mode="job")


def test_lock_key_is_scoped_and_fixed_length():
    key = locks.lock_key("G", "p1", "g1")
    assert len(key) == 66 and key.startswith("G:")
    assert key != locks.lock_key("G", "p1", "g2") and key != locks.lock_key("G", "p2", "g1")
    assert locks.lock_key("B", "p1") != locks.lock_key("M", "p1")


@pytest.mark.parametrize("call, code", [
    pytest.param(lambda: locks.lock_key("G", "p1"), "g_without_group", id="group-lock-without-group"),
    pytest.param(lambda: locks.lock_key("X", "p1"), "unknown_domain", id="unknown-domain"),
    pytest.param(lambda: locks.acquire("G", "p1", group_id="g1", holder_kind="source_mutation"),
                 "no_execution_context", id="no-execution-context"),
])
def test_call_that_cannot_be_right_is_a_program_error(call, code):
    with pytest.raises(locks.LockProgramError) as error:
        call()
    assert error.value.code == code


def test_lock_taken_after_a_lower_ranked_one_is_refused_before_any_wait(project_id):
    ctx = locks.new_context()
    assert locks.acquire("B", project_id, holder_kind="base_mutation", ctx=ctx).ok
    with pytest.raises(locks.LockProgramError) as error:
        take(project_id, "g1", ctx)
    assert (error.value.code, error.value.details["reason"]) == ("lock_order_violation", "rank_order")
    locks.release(ctx, locks.lock_key("B", project_id))


def test_two_group_locks_are_taken_in_key_order_only(project_id):
    low, high = sorted(("g1", "g2"), key=lambda group: locks.lock_key("G", project_id, group))
    ascending = locks.new_context()
    assert take(project_id, low, ascending).ok and take(project_id, high, ascending).ok
    for group in (high, low):
        locks.release(ascending, locks.lock_key("G", project_id, group))
    descending = locks.new_context()
    assert take(project_id, high, descending).ok
    with pytest.raises(locks.LockProgramError) as error:
        take(project_id, low, descending)
    assert error.value.details["reason"] == "same_domain_key_order"
    locks.release(descending, locks.lock_key("G", project_id, high))


def test_lock_taken_again_by_its_holder_is_free_only_after_the_last_release(project_id):
    holder, other = locks.new_context(), locks.new_context()
    first, again = take(project_id, "g1", holder), take(project_id, "g1", holder)
    assert first.ok and again.reentrant
    locks.release(holder, first.lock_key)
    assert locks.still_held(holder, first.lock_key)
    assert take(project_id, "g1", other).kind == locks.BUSY
    locks.release(holder, first.lock_key)
    assert not locks.still_held(holder, first.lock_key)
    assert take(project_id, "g1", other).ok


def test_release_of_a_lock_that_is_not_held_is_a_program_error(project_id):
    ctx = locks.new_context()
    with pytest.raises(locks.LockProgramError) as error:
        locks.release(ctx, locks.lock_key("G", project_id, "g1"))
    assert error.value.code == "release_not_held"


def test_other_groups_do_not_block_each_other_but_the_same_group_does(project_id):
    first, second, third = locks.new_context(), locks.new_context(), locks.new_context()
    assert take(project_id, "g1", first).ok
    assert take(project_id, "g2", second, kind="run_prepare").ok
    busy = take(project_id, "g1", third)
    assert busy.kind == locks.BUSY
    assert (busy.blocker["holder_ctx_id"], busy.blocker["holder_kind"]) == (first.ctx_id, "source_mutation")
    locks.release(first, locks.lock_key("G", project_id, "g1"))
    locks.release(second, locks.lock_key("G", project_id, "g2"))


def test_same_group_run_prepare_waits_on_a_source_mutation_and_goes_after_its_release(project_id):
    mutation, ctx = locks.acquire_group(project_id, "g1", holder_kind="source_mutation")
    assert mutation.ok
    busy, waiting = locks.acquire_group(project_id, "g1", holder_kind="run_prepare", mode="job")
    assert busy.kind == locks.BUSY and busy.blocker["holder_kind"] == "source_mutation"
    elsewhere, other_ctx = locks.acquire_group(project_id, "g2", holder_kind="run_prepare", mode="job")
    assert elsewhere.ok
    locks.release(other_ctx, elsewhere.lock_key)
    locks.release(ctx, mutation.lock_key)
    free, ctx_after = locks.acquire_group(project_id, "g1", holder_kind="run_prepare", mode="job")
    assert free.ok
    locks.release(ctx_after, free.lock_key)


def test_row_left_by_a_dead_server_is_reclaimed_by_the_next_taker(project_id):
    key = seed_git.dead_owner_lock(project_id, "g1")
    ctx, other = locks.new_context(), locks.new_context()
    taken = take(project_id, "g1", ctx)
    assert taken.ok and taken.lock_key == key
    busy = take(project_id, "g1", other)
    assert busy.kind == locks.BUSY and busy.blocker["holder_ctx_id"] == ctx.ctx_id
    locks.release(ctx, key)
