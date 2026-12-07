"""Card role slots and init state: creation copy, pending fill, explicit writes, WP re-deploy and the role view."""
import pytest

from flowgate.ai.roles import card_init, card_roles, role_store
from flowgate.flow.card.settings import fields
from flowgate.flow.graph.engine.errors import GraphApiError
from testkit import seed
from testkit.seed import ai_roles as roles_seed


def slot_state(flow, node_key):
    slots = role_store.slots(flow["group_id"], node_key)
    return {role: (slot.value.kind, slot.value.provider_id, slot.source, slot.set_by) for role, slot in slots.items()}


@pytest.fixture
def card(flow, admin_user):
    """One run card of the Flow, created while the account has no role defaults."""
    return roles_seed.cards(flow, admin_user)[0]


def init_state(flow, card):
    return role_store.card_init(flow["group_id"], card["node_key"]).state


def write(flow, card, guarded, name, raw, user):
    return guarded(flow, lambda: card_roles.apply_role_write(
        flow["group_id"], card["node_key"], fields.RUN, name, raw, user["user_id"]))


# ââ creation âââââââââââââââââââââââââââââââââââââââââââââââââââââââââââââââââ

def test_new_card_copies_the_creators_account_roles_and_is_initialized(flow, admin_user, provider):
    roles_seed.account_roles(admin_user, execution=provider["id"], review=provider["id"])

    card = roles_seed.cards(flow, admin_user)[0]

    uid = admin_user["user_id"]
    assert slot_state(flow, card["node_key"]) == {
        "instruction": ("not_used", None, "creation_copy", uid),
        "execution": ("assigned", provider["id"], "creation_copy", uid),
        "review": ("assigned", provider["id"], "creation_copy", uid)}
    init = role_store.card_init(flow["group_id"], card["node_key"])
    assert init.state == "initialized" and init.creator_id == uid


def test_new_card_of_an_account_without_defaults_waits_for_its_init(flow, admin_user, card):
    assert slot_state(flow, card["node_key"]) == {}
    init = role_store.card_init(flow["group_id"], card["node_key"])
    assert init.state == "pending_init" and init.creator_id == admin_user["user_id"]


def test_pending_card_takes_the_account_roles_once_they_exist(flow, admin_user, card, provider, guarded):
    roles_seed.account_roles(admin_user, instruction=provider["id"], execution=provider["id"])

    first = guarded(flow, lambda: card_init.initialize_pending_card(flow["group_id"], card["node_key"], fields.RUN))
    again = guarded(flow, lambda: card_init.initialize_pending_card(flow["group_id"], card["node_key"], fields.RUN))

    assert (first, again) == ("CHANGED", "NO_CHANGE")
    assert slot_state(flow, card["node_key"]) == {
        "instruction": ("assigned", provider["id"], "pending_fill", None),
        "execution": ("assigned", provider["id"], "pending_fill", None),
        "review": ("not_used", None, "pending_fill", None)}
    assert init_state(flow, card) == "initialized"


def test_pending_card_stays_pending_while_the_account_has_no_defaults(flow, card, guarded):
    result = guarded(flow, lambda: card_init.initialize_pending_card(flow["group_id"], card["node_key"], fields.RUN))

    assert result == "NO_CHANGE"
    assert init_state(flow, card) == "pending_init"


def test_card_kind_without_roles_is_never_initialized(flow, card, guarded):
    result = guarded(flow, lambda: card_init.initialize_pending_card(flow["group_id"], card["node_key"], fields.CHECK))

    assert result == "NO_CHANGE"
    assert init_state(flow, card) == "pending_init"


def test_role_writes_outside_the_flow_guard_are_refused(flow, card, admin_user, provider):
    with pytest.raises(RuntimeError):
        card_roles.apply_role_write(flow["group_id"], card["node_key"], fields.RUN, "execution_role",
                                    {"kind": "assigned", "provider_id": provider["id"]}, admin_user["user_id"])


# ââ explicit role writes âââââââââââââââââââââââââââââââââââââââââââââââââââââ

def test_explicit_write_stores_the_value_and_a_repeat_changes_nothing(flow, card, admin_user, provider, guarded):
    value = {"kind": "assigned", "provider_id": provider["id"]}

    first = write(flow, card, guarded, "execution_role", value, admin_user)
    repeat = write(flow, card, guarded, "execution_role", value, admin_user)

    assert (first, repeat) == (True, False)
    assert slot_state(flow, card["node_key"]) == {
        "execution": ("assigned", provider["id"], "card_explicit", admin_user["user_id"])}
    assert role_store.slots(flow["group_id"], card["node_key"])["execution"].value.provider_name == provider["name"]


def test_card_is_initialized_when_its_last_role_is_written(flow, card, admin_user, provider, guarded):
    write(flow, card, guarded, "instruction_role", {"kind": "not_used"}, admin_user)
    write(flow, card, guarded, "execution_role", {"kind": "assigned", "provider_id": provider["id"]}, admin_user)
    assert init_state(flow, card) == "pending_init"

    write(flow, card, guarded, "review_role", {"kind": "not_used"}, admin_user)

    assert init_state(flow, card) == "initialized"


def test_legacy_field_name_with_a_plain_provider_id_writes_the_matching_role(
        flow, card, admin_user, provider, guarded):
    changed = write(flow, card, guarded, "run_ai", provider["id"], admin_user)

    assert changed is True
    assert slot_state(flow, card["node_key"])["execution"][:3] == ("assigned", provider["id"], "card_explicit")


@pytest.mark.parametrize("raw,errors", [
    (None, [{"field": "value", "reason": "role_unset_not_allowed"}]),
    ({"kind": "bogus"}, [{"field": "value", "reason": "role_value_malformed", "detail": "unknown_kind"}]),
    ("aip_plain", [{"field": "value", "reason": "role_value_malformed", "detail": "not_an_object"}]),
    ({"kind": "assigned", "provider_id": "aip_gone"},
     [{"field": "value", "reason": "ai_not_selectable", "cause": "deleted"}])])
def test_invalid_role_write_is_refused_and_stores_nothing(flow, card, admin_user, guarded, raw, errors):
    with pytest.raises(GraphApiError) as refused:
        write(flow, card, guarded, "execution_role", raw, admin_user)

    assert (refused.value.status, refused.value.code) == (422, "invalid_request")
    assert refused.value.params["errors"] == errors
    assert slot_state(flow, card["node_key"]) == {}


# ââ WP re-deploy âââââââââââââââââââââââââââââââââââââââââââââââââââââââââââââ

def test_wp_redeploy_sets_plan_roles_initializes_and_removes_roles_the_plan_dropped(
        flow, card, admin_user, provider, other_provider, guarded):
    def redeploy(plan):
        return guarded(flow, lambda: card_init.apply_wp_redeploy_roles(
            flow["group_id"], card["node_key"], fields.PLAN, admin_user["user_id"], plan))

    both = {"execution": provider["id"], "review": other_provider["id"]}
    assert card_init.redeploy_role_changes(flow["group_id"], card["node_key"], fields.PLAN, both) is True

    first, same = redeploy(both), redeploy(both)

    uid = admin_user["user_id"]
    assert (first, same) == ("CHANGED", "NO_CHANGE")
    assert slot_state(flow, card["node_key"]) == {
        "execution": ("assigned", provider["id"], "wp_plan", uid),
        "review": ("assigned", other_provider["id"], "wp_plan", uid)}
    assert init_state(flow, card) == "initialized"
    assert card_init.redeploy_role_changes(flow["group_id"], card["node_key"], fields.PLAN, both) is False

    assert redeploy({"execution": provider["id"]}) == "CHANGED"
    assert set(slot_state(flow, card["node_key"])) == {"execution"}
    assert init_state(flow, card) == "initialized"


def test_wp_redeploy_keeps_a_role_the_card_set_explicitly(flow, card, admin_user, provider, guarded):
    write(flow, card, guarded, "review_role", {"kind": "not_used"}, admin_user)

    result = guarded(flow, lambda: card_init.apply_wp_redeploy_roles(
        flow["group_id"], card["node_key"], fields.PLAN, admin_user["user_id"], {"execution": provider["id"]}))

    assert result == "CHANGED"
    assert slot_state(flow, card["node_key"])["review"][2] == "card_explicit"


# ââ role view ââââââââââââââââââââââââââââââââââââââââââââââââââââââââââââââââ

def view_of(flow, card, user):
    return card_roles.card_role_view(flow["group_id"], card, fields.RUN, viewer=user["user_id"],
                                     project_id=flow["project_id"])


def test_role_view_reports_each_role_with_its_source_and_the_options(flow, admin_user, provider):
    roles_seed.account_roles(admin_user, execution=provider["id"])
    card = roles_seed.cards(flow, admin_user)[0]

    view = view_of(flow, card, admin_user)

    assert view["card_init_state"] == "initialized" and view["has_legacy_roles"] is False
    assert view["options_state"] == "ok" and provider["id"] in [option["id"] for option in view["options"]]
    assert set(view["preserved"]) == set(card_roles.PRESERVED_FIELDS)
    execution = view["roles"]["execution"]
    assert (execution["state"], execution["outcome"], execution["source"]) == ("assigned_ok", "ai", "creation_copy")
    assert (execution["provider_id"], execution["display_name"]) == (provider["id"], provider["name"])
    assert execution["selected"] == {"kind": "assigned", "provider_id": provider["id"]}
    assert view["roles"]["instruction"]["state"] == "not_used" and view["roles"]["instruction"]["outcome"] == "person"


def test_role_view_marks_a_switched_off_ai_unavailable(flow, admin_user, provider):
    roles_seed.account_roles(admin_user, execution=provider["id"])
    card = roles_seed.cards(flow, admin_user)[0]
    roles_seed.set_enabled(provider["id"], False)

    execution = view_of(flow, card, admin_user)["roles"]["execution"]

    assert (execution["state"], execution["outcome"], execution["cause"]) == (
        "assigned_unavailable", "unavailable", "inactive")


def test_role_view_of_a_card_waiting_for_its_init_has_every_role_unset(flow, card, admin_user):
    view = view_of(flow, card, admin_user)

    assert view["card_init_state"] == "pending_init"
    assert {role: item["state"] for role, item in view["roles"].items()} == {
        "instruction": "unset", "execution": "unset", "review": "unset"}


def test_role_view_names_the_owner_of_another_users_personal_ai(flow, admin_user, card, guarded):
    owner = seed.users.create_user(username="role-ai-owner")
    foreign = roles_seed.personal_ai(owner)
    write_foreign = guarded(flow, lambda: role_store.write_slot(
        flow["group_id"], card["node_key"],
        role_store.RoleSlot("execution", role_store.RoleValue("assigned", foreign), "card_explicit",
                            admin_user["user_id"], "2026-01-05T09:00:00.000+00:00")))

    execution = view_of(flow, card, admin_user)["roles"]["execution"]

    assert write_foreign is True
    assert execution["owner_display_name"] == "role-ai-owner"
