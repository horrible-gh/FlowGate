"""The role store: account defaults, card slots, card init state and the recorded first-setup requests."""
import pytest

from flowgate.ai.roles.role_store import RoleSlot, RoleValue
from flowgate.ai.roles import role_store

FIRST, LATER = "2026-01-01T00:00:00.000+00:00", "2026-01-02T00:00:00.000+00:00"
NODE = "node-roles"


def three(instruction=None, execution=None, review=None):
    return {"instruction": instruction or RoleValue("not_used"), "execution": execution or RoleValue("not_used"),
            "review": review or RoleValue("not_used")}


def slot(role, value, source="card_explicit", set_by="u1"):
    return RoleSlot(role, value, source, set_by, FIRST)


def test_store_is_available_after_the_migrations(store):
    assert role_store.available() is True and role_store.setup_requests_available() is True


# ââ account defaults âââââââââââââââââââââââââââââââââââââââââââââââââââââââââ

def test_account_without_a_save_has_no_row(admin_user):
    assert role_store.account_roles(admin_user["user_id"]) is None


def test_second_account_save_replaces_the_values_and_keeps_the_first_completion_time(admin_user):
    uid = admin_user["user_id"]

    first = role_store.save_account_roles(uid, three(execution=RoleValue("assigned", "aip_a", "AI A")), FIRST)
    second = role_store.save_account_roles(uid, three(review=RoleValue("assigned", "aip_b", "AI B")), LATER)

    assert (first.setup_completed_at, first.updated_at) == (FIRST, FIRST)
    assert (second.setup_completed_at, second.updated_at) == (FIRST, LATER)
    assert second.values["execution"] == RoleValue("not_used")
    assert second.values["review"] == RoleValue("assigned", "aip_b", "AI B")
    assert role_store.account_roles(uid) == second


def test_account_save_needs_all_three_roles(admin_user):
    with pytest.raises(ValueError):
        role_store.save_account_roles(admin_user["user_id"], {"execution": RoleValue("not_used")})

    assert role_store.account_roles(admin_user["user_id"]) is None


def test_name_snapshot_keeps_only_the_first_hundred_characters(admin_user):
    saved = role_store.save_account_roles(
        admin_user["user_id"], three(execution=RoleValue("assigned", "aip_a", "n" * 150)))

    assert saved.values["execution"].provider_name == "n" * 100
    assert role_store.name_snapshot(None) is None


# ââ card slots âââââââââââââââââââââââââââââââââââââââââââââââââââââââââââââââ

def test_slot_write_reports_whether_anything_changed(flow, guarded):
    gid = flow["group_id"]
    assigned = RoleValue("assigned", "aip_a", "AI A")

    def writes():
        return [role_store.write_slot(gid, NODE, slot("execution", assigned)),
                role_store.write_slot(gid, NODE, slot("execution", assigned)),
                role_store.write_slot(gid, NODE, slot("execution", assigned, source="creation_copy")),
                role_store.write_slot(gid, NODE, slot("execution", RoleValue("not_used")))]

    assert guarded(flow, writes) == [True, False, True, True]
    assert role_store.slots(gid, NODE)["execution"].value == RoleValue("not_used")
    assert set(role_store.slots(gid, NODE)) == {"execution"}


def test_slots_of_one_card_are_kept_apart_from_another(flow, guarded):
    gid = flow["group_id"]

    guarded(flow, lambda: [role_store.write_slot(gid, NODE, slot("review", RoleValue("not_used"))),
                           role_store.write_slot(gid, "other-node", slot("review", RoleValue("assigned", "aip_a")))])

    assert role_store.slots(gid, NODE)["review"].value.kind == "not_used"
    assert role_store.slots(gid, "other-node")["review"].value.provider_id == "aip_a"
    assert role_store.slots(gid, "no-node") == {}


def test_only_a_plan_slot_is_removed_by_a_plan_redeploy(flow, guarded):
    gid = flow["group_id"]

    def run():
        role_store.write_slot(gid, NODE, slot("execution", RoleValue("assigned", "aip_a"), source="wp_plan"))
        role_store.write_slot(gid, NODE, slot("review", RoleValue("not_used"), source="card_explicit"))
        return [role_store.remove_wp_plan_slot(gid, NODE, "execution"),
                role_store.remove_wp_plan_slot(gid, NODE, "execution"),
                role_store.remove_wp_plan_slot(gid, NODE, "review")]

    assert guarded(flow, run) == [True, False, False]
    assert set(role_store.slots(gid, NODE)) == {"review"}


# ââ card init ââââââââââââââââââââââââââââââââââââââââââââââââââââââââââââââââ

def test_card_without_an_init_row_is_a_legacy_card(flow):
    assert role_store.card_init(flow["group_id"], NODE) is None


def test_pending_card_moves_to_initialized_once_and_keeps_its_creator(flow, guarded):
    gid = flow["group_id"]

    def run():
        created = role_store.create_card_init(gid, NODE, role_store.PENDING_INIT, "creator-1", FIRST)
        return created, role_store.mark_initialized(gid, NODE, LATER), role_store.mark_initialized(gid, NODE, FIRST)

    created, first, again = guarded(flow, run)

    assert (created.state, created.initialized_at) == ("pending_init", None)
    assert (first, again) == (True, False)
    stored = role_store.card_init(gid, NODE)
    assert (stored.state, stored.creator_id, stored.initialized_at) == ("initialized", "creator-1", LATER)


def test_card_created_initialized_has_its_init_time_and_cannot_be_marked_again(flow, guarded):
    gid = flow["group_id"]

    created = guarded(flow, lambda: role_store.create_card_init(gid, NODE, role_store.INITIALIZED, None, FIRST))

    assert (created.state, created.initialized_at) == ("initialized", FIRST)
    assert guarded(flow, lambda: role_store.mark_initialized(gid, NODE, LATER)) is False


def test_second_init_row_of_a_card_is_refused(flow, guarded):
    gid = flow["group_id"]
    guarded(flow, lambda: role_store.create_card_init(gid, NODE, role_store.PENDING_INIT, None))

    with pytest.raises(Exception):  # the primary key refuses a second row
        guarded(flow, lambda: role_store.create_card_init(gid, NODE, role_store.PENDING_INIT, None))

    assert role_store.card_init(gid, NODE).state == "pending_init"


# ââ first-setup requests âââââââââââââââââââââââââââââââââââââââââââââââââââââ

def test_applied_request_is_recorded_with_its_answer(store, flow, admin_user):
    uid = admin_user["user_id"]
    assert role_store.setup_request(uid, "req-1") is None

    with store.transaction():
        role_store.record_setup_request(uid, "req-1", flow["group_id"], '{"ok": true}', FIRST)

    found = role_store.setup_request(uid, "req-1")
    assert (found["flow_id"], found["result_json"], found["created_at"]) == (flow["group_id"], '{"ok": true}', FIRST)
    assert role_store.setup_request(uid, "req-2") is None


def test_request_id_is_recorded_once_per_account(store, flow, admin_user):
    uid = admin_user["user_id"]
    with store.transaction():
        role_store.record_setup_request(uid, "req-1", flow["group_id"], "{}", FIRST)

    with pytest.raises(Exception):  # the primary key refuses a second record of the same request
        with store.transaction():
            role_store.record_setup_request(uid, "req-1", flow["group_id"], "{}", LATER)

    assert role_store.setup_request(uid, "req-1")["created_at"] == FIRST
