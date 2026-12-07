"""Which AI an account may pick and which AI a card may run: causes, refusal reasons and the options list."""
import pytest

from flowgate.ai.roles import availability
from testkit import seed
from testkit.seed import ai_roles as roles_seed


@pytest.fixture
def owner(store):
    return seed.users.create_user()


@pytest.fixture
def stranger(store):
    return seed.users.create_user()


# ââ account level ââââââââââââââââââââââââââââââââââââââââââââââââââââââââââââ

def test_system_ai_is_selectable_by_any_account(provider, owner):
    assert availability.check_availability(provider["id"], availability.ACCOUNT, user_id=owner["user_id"]) is None


def test_own_personal_ai_is_selectable_but_not_by_another_account(owner, stranger):
    own = roles_seed.personal_ai(owner)

    assert availability.check_availability(own, availability.ACCOUNT, user_id=owner["user_id"]) is None
    assert availability.check_availability(own, availability.ACCOUNT, user_id=stranger["user_id"]) == "not_selectable"


def test_unknown_ai_is_deleted_at_both_levels(owner, flow):
    assert availability.check_availability("aip_gone", availability.ACCOUNT, user_id=owner["user_id"]) == "deleted"
    assert availability.check_availability("aip_gone", availability.CARD, project_id=flow["project_id"]) == "deleted"


def test_disabled_ai_is_inactive_at_both_levels(provider, owner, flow):
    roles_seed.set_enabled(provider["id"], False)

    assert availability.check_availability(provider["id"], availability.ACCOUNT, user_id=owner["user_id"]) == "inactive"
    assert availability.check_availability(provider["id"], availability.CARD, project_id=flow["project_id"]) == "inactive"


# ââ card level âââââââââââââââââââââââââââââââââââââââââââââââââââââââââââââââ

def test_system_ai_runs_on_a_card(provider, flow):
    assert availability.check_availability(provider["id"], availability.CARD, project_id=flow["project_id"]) is None


def test_personal_local_cli_does_not_run_on_a_card(owner, flow):
    own = roles_seed.personal_ai(owner)

    assert availability.check_availability(own, availability.CARD, project_id=flow["project_id"]) == "personal_not_runnable"


# ââ refusal reasons ââââââââââââââââââââââââââââââââââââââââââââââââââââââââââ

@pytest.mark.parametrize("cause,reason", [
    ("deleted", "ai_deleted"), ("not_allowed_in_project", "ai_not_allowed"),
    ("personal_not_runnable", "personal_not_runnable"), ("registry_unreadable", "ai_check_unreadable"),
    ("not_selectable", None), (None, None)])
def test_cause_maps_to_the_refusal_reason_of_a_start(cause, reason):
    assert availability.assignment_refusal_reason(cause) == reason


@pytest.mark.parametrize("row,reason", [
    ({"owner_scope": "system"}, "system_ai_disabled"), ({"owner_scope": "user"}, "ai_disabled"), ({}, "ai_disabled")])
def test_inactive_cause_splits_by_whose_ai_it_is(row, reason):
    assert availability.assignment_refusal_reason("inactive", row=row) == reason


def test_inactive_cause_reads_the_ai_row_when_none_is_given(provider):
    roles_seed.set_enabled(provider["id"], False)

    assert availability.assignment_refusal_reason("inactive", provider["id"]) == "system_ai_disabled"
    assert availability.assignment_refusal_reason("inactive", "aip_gone") == "ai_disabled"


# ââ options and names ââââââââââââââââââââââââââââââââââââââââââââââââââââââââ

def test_options_list_enabled_system_ais_and_the_accounts_own_only(provider, other_provider, owner, stranger):
    own = roles_seed.personal_ai(owner)
    foreign = roles_seed.personal_ai(stranger)
    roles_seed.set_enabled(other_provider["id"], False)

    options = availability.selectable_ais(owner["user_id"])

    ids = [option["id"] for option in options]
    assert provider["id"] in ids and own in ids
    assert other_provider["id"] not in ids and foreign not in ids
    assert {option["owner_scope"] for option in options if option["id"] == own} == {"user"}


def test_options_without_an_account_list_system_ais_only(provider, owner):
    own = roles_seed.personal_ai(owner)

    ids = [option["id"] for option in availability.selectable_ais(None)]

    assert provider["id"] in ids and own not in ids


def test_display_name_is_the_current_name_else_the_snapshot(provider):
    assert availability.display_name(provider["id"], "old name") == provider["name"]
    assert availability.display_name("aip_gone", "old name") == "old name"
    assert availability.display_name("aip_gone") is None
