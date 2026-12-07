"""Execution policy: the repeat-count ceiling, its choices and the personal value that may exceed the default."""
import pytest

from flowgate.ai.providers import execution_policy as policy
from testkit import seed
from testkit.seed import ai_providers as provider_seed


@pytest.fixture
def user(store):
    return seed.users.create_user()


def test_without_a_stored_value_the_ceiling_is_the_default(store):
    assert policy.get_repeat_count_max() == policy.REPEAT_COUNT_DEFAULT_MAX == 3
    assert policy.execution_policy_payload() == {"repeat_count_max": 3, "repeat_count_min": 1,
                                                 "repeat_count_hard_max": 30}


@pytest.mark.parametrize("ceiling", [1, 5, 10, 30])
def test_choices_are_unlimited_then_none_then_one_up_to_the_ceiling(store, ceiling):
    provider_seed.set_system_repeat_max(str(ceiling))

    assert policy.repeat_count_choices(allow_zero=True) == (-1, 0, *range(1, ceiling + 1))
    assert policy.repeat_count_choices(allow_zero=False) == (-1, *range(1, ceiling + 1))
    assert policy.repeat_count_choices(allow_zero=True, allow_unlimited=False) == (0, *range(1, ceiling + 1))
    assert policy.execution_policy_payload()["repeat_count_max"] == ceiling


@pytest.mark.parametrize("stored", ["", "abc", "0", "31", "3.5", "-4"])
def test_a_corrupt_stored_value_falls_back_to_the_default(store, stored):
    provider_seed.set_system_repeat_max(stored)

    assert policy.get_repeat_count_max() == 3
    assert policy.repeat_count_choices(allow_zero=False) == (-1, 1, 2, 3)


@pytest.mark.parametrize("ceiling", [1, 5, 15, 30])
def test_a_value_is_valid_exactly_when_it_is_listed_as_a_choice(store, ceiling):
    provider_seed.set_system_repeat_max(str(ceiling))
    choices = policy.repeat_count_choices(allow_zero=True)

    for candidate in (-2, -1, 0, 1, ceiling, ceiling + 1, 999):
        assert policy.valid_repeat_count(candidate, allow_zero=True) == (candidate in choices)


def test_unlimited_is_always_valid_and_none_only_where_the_feature_allows_it(store):
    provider_seed.set_system_repeat_max("1")

    assert policy.valid_repeat_count(-1, allow_zero=True) is True
    assert policy.valid_repeat_count(-1, allow_zero=False) is True
    assert policy.valid_repeat_count(0, allow_zero=True) is True
    assert policy.valid_repeat_count(0, allow_zero=False) is False
    assert policy.valid_repeat_count(-1, allow_zero=True, allow_unlimited=False) is False


@pytest.mark.parametrize("value", [True, False, "3", 3.0, None, [3]])
def test_a_repeat_count_that_is_not_an_integer_is_never_valid(store, value):
    assert policy.valid_repeat_count(value, allow_zero=True) is False


@pytest.mark.parametrize("value, valid", [
    (1, True), (30, True), ("30", True), (" 7 ", True), (0, False), (31, False), ("31", False), ("0", False),
    ("abc", False), ("", False), ("3.5", False), (3.5, False), (True, False), (None, False)])
def test_a_new_system_ceiling_must_be_a_whole_number_from_one_to_thirty(value, valid):
    assert policy.valid_setting_value(value) is valid


def test_a_stored_pick_is_read_back_against_the_hard_maximum_not_the_ceiling(store):
    provider_seed.set_system_repeat_max("1")

    assert policy.stored_repeat_count_choices(allow_zero=True) == (-1, 0, *range(1, 31))
    assert policy.stored_repeat_count_choices(allow_zero=False, allow_unlimited=False) == tuple(range(1, 31))


@pytest.mark.parametrize("value, valid", [(1, True), (10, True), (30, True), (0, False), (31, False), (True, False),
                                          ("5", False), (None, False)])
def test_a_personal_ceiling_may_be_any_whole_number_from_one_to_thirty(value, valid):
    assert policy.valid_user_repeat_count_max(value) is valid


def test_a_personal_ceiling_is_not_capped_by_the_system_one_and_null_restores_it(store, user):
    provider_seed.set_system_repeat_max("1")
    provider_seed.set_user_repeat_max(user, 10)

    assert policy.get_user_repeat_count_max(user["user_id"]) == 10
    assert policy.repeat_count_choices(allow_zero=True, user_id=user["user_id"]) == (-1, 0, *range(1, 11))
    assert policy.execution_policy_payload(user["user_id"])["repeat_count_max"] == 10
    assert policy.get_repeat_count_max() == 1 and policy.execution_policy_payload()["repeat_count_max"] == 1
    provider_seed.set_user_repeat_max(user, None)
    assert policy.get_user_repeat_count_max(user["user_id"]) == 1


@pytest.mark.parametrize("stored", [0, 31, 99])
def test_a_personal_ceiling_out_of_range_is_ignored(store, user, stored):
    provider_seed.set_system_repeat_max("4")
    provider_seed.set_user_repeat_max(user, stored)

    assert policy.get_user_repeat_count_max(user["user_id"]) == 4


def test_a_request_without_a_user_or_with_an_unknown_one_uses_the_system_ceiling(store):
    provider_seed.set_system_repeat_max("6")

    assert policy.get_user_repeat_count_max(None) == 6
    assert policy.get_user_repeat_count_max("usr_unknown") == 6
    assert policy.repeat_count_choices(allow_zero=False, user_id=None) == (-1, *range(1, 7))
