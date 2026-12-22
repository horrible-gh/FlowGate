"""A repeat limit read that fails in the database: the limit falls back and the caller's transaction goes on."""
import pytest

from flowgate.ai.providers import execution_policy as policy
from testkit import seed
from testkit.fakes.ai_providers import failing_reads  # noqa: F401  (fixture)
from testkit.seed import ai_providers as provider_seed

FAILURES = [pytest.param(("personal",), 5, id="personal"), pytest.param(("personal", "system"), 3, id="both")]


@pytest.fixture
def user(store):
    """A user whose own limit is 7 while the system's is 5."""
    created = seed.users.create_user()
    provider_seed.set_system_repeat_max("5")
    provider_seed.set_user_repeat_max(created, 7)
    return created


@pytest.mark.parametrize("broken, limit", FAILURES)
def test_a_failed_limit_read_keeps_the_writes_before_and_after_it(store, user, failing_reads, broken, limit):  # noqa: F811
    before, after = seed.users.create_user(), seed.users.create_user()
    failing_reads.fail(*broken)

    with store.transaction():
        provider_seed.set_user_repeat_max(before, 11)
        found = policy.get_user_repeat_count_max(user["user_id"])
        provider_seed.set_user_repeat_max(after, 12)

    failing_reads.restore()
    assert found == limit
    assert [policy.get_user_repeat_count_max(row["user_id"]) for row in (before, after, user)] == [11, 12, 7]


@pytest.mark.parametrize("broken, limit", FAILURES)
def test_a_failed_limit_read_outside_a_transaction_falls_back(user, failing_reads, broken, limit):  # noqa: F811
    failing_reads.fail(*broken)

    assert policy.get_user_repeat_count_max(user["user_id"]) == limit
    assert policy.repeat_count_choices(allow_zero=True, user_id=user["user_id"]) == (-1, 0, *range(1, limit + 1))
