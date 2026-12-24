"""Rows the AI group repositories return and store: values, types, order, and all that a write changes."""
import hashlib

import pytest

from flowgate.ai.groups.repository import ai_group_role_profiles as profiles
from flowgate.ai.groups.repository import ai_groups as groups
from flowgate.infra.db import dialect
from flowgate.infra.db.connection import is_unique_violation

PRIMARY_KEYS = {
    "ai_groups": ("ai_group_id",),
    "ai_group_members": ("member_id",),
    "ai_group_roles": ("role_id",),
    "ai_group_member_roles": ("member_id", "role_id"),
    "ai_group_runtime_bindings": ("ai_group_id", "slot"),
    "ai_group_role_profiles": ("ai_group_id", "type_key"),
}
DELETED, NOW = "deleted", "now"
TOUCHED = {"updated_at": NOW}
MEMBER, ROLE, HELD, SLOT, PROFILE = list(PRIMARY_KEYS)[1:]
CORE, SIDE, OWN = ("ai_groups", "aig_core"), ("ai_groups", "aig_side"), ("ai_groups", "aig_own")
UNUSED_COLUMNS = {"work_executor_provider_id": None, "reviewer_provider_id": None, "reworker_provider_id": None}


def digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def named(name):
    return {"name": name, "name_key": name.lower(), "name_key_hash": digest(name)}


def group_data(group_id, name, **fields):
    return {"ai_group_id": group_id, **named(name), "description": None, **fields}


def group_row(group_id, name, stamp, **fields):
    return {"ai_group_id": group_id, **named(name), "description": None, "supervisor_member_id": None, "enabled": 1,
            "default_key": None, "group_type": "general", "role_group_key": None, "owner_user_id": None,
            "owner_key": "system", "created_at": stamp, "updated_at": stamp, **fields}


def role_data(role_id, group_id, name, position, **fields):
    return {"role_id": role_id, "ai_group_id": group_id, **named(name), "description": None, "criteria": None,
            "position": position, **fields}


def role_row(role_id, group_id, name, position, stamp, **fields):
    return {**role_data(role_id, group_id, name, position), "created_at": stamp, "updated_at": stamp, **fields}


def member_row(member_id, group_id, provider_id, stamp):
    return {"member_id": member_id, "ai_group_id": group_id, "provider_id": provider_id, "created_at": stamp}


def profile_row(group_id, type_key, position, kind, stamp, **fields):
    cells = {}
    for role in ("instruction", "execution", "review"):
        cells.update({f"{role}_kind": kind, f"{role}_provider_id": None, f"{role}_provider_name": None})
    return {"ai_group_id": group_id, "type_key": type_key, "position": position, **cells,
            "created_at": stamp, "updated_at": stamp, "review_count": None, **fields}


def typed(rows):
    """Rows with their column order and the Python type of every value."""
    return [[(column, type(value), value) for column, value in row.items()] for row in rows]


def assert_row(row, expected):
    assert type(row) is dict
    assert typed([row]) == typed([expected])


def assert_rows(rows, expected):
    assert type(rows) is list
    assert typed(rows) == typed(expected)


def snapshot(store):
    """Every stored row of the six tables under ``(table, *primary key)``."""
    return {(table, *(row[key] for key in keys)): row
            for table, keys in PRIMARY_KEYS.items() for row in store._fetch_all(f"SELECT * FROM {table}")}


def difference(before, after, now):
    """Per row that differs: the whole new row, its changed columns (``NOW`` for the time ``now``) or ``DELETED``."""
    found = {place: DELETED for place in before.keys() - after.keys()}
    for place, row in after.items():
        if place not in before:
            found[place] = row
        elif row != before[place]:
            found[place] = {column: NOW if value == now else value for column, value in row.items()
                            if before[place][column] != value}
    return found


@pytest.fixture
def changes(store, clock):
    """Run a write one minute later and return everything it changed in the six tables."""
    def run(write, *args, **kwargs):
        before = snapshot(store)
        clock.advance(minutes=1)
        assert write(*args, **kwargs) is None
        return difference(before, snapshot(store), clock.now_iso())
    return run


@pytest.fixture
def start(store, clock):
    """Two filled administrator's groups that share a provider and one user's empty group; the time they were stored."""
    groups.create(group_data("aig_core", "Core"))
    groups.create(group_data("aig_side", "Side"))
    groups.create(group_data("aig_own", "Core", owner_user_id="usr_one"))
    for group_id, member_id, provider_id in (("aig_core", "aigm_b", "prov_b"), ("aig_core", "aigm_a", "prov_a"),
                                             ("aig_side", "aigm_s", "prov_a")):
        groups.add_member(group_id, member_id, provider_id)
    groups.create_role(role_data("aigr_dev", "aig_core", "Dev", 2))
    groups.create_role(role_data("aigr_side", "aig_side", "Dev", 1))
    groups.create_role(role_data("aigr_lead", "aig_core", "Lead", 1, description="Leads", criteria='["reasoning"]'))
    groups.set_member_roles("aig_core", "aigm_b", ["aigr_dev"])
    groups.set_member_roles("aig_core", "aigm_a", ["aigr_lead", "aigr_dev"])
    groups.set_member_roles("aig_side", "aigm_s", ["aigr_side"])
    groups.replace_bindings("aig_core", {"work_executor": "prov_a", "reviewer": "prov_b", "reworker": "prov_a"})
    groups.replace_bindings("aig_side", {"work_executor": "prov_a"})
    groups.set_supervisor("aig_core", "aigm_a")
    groups.set_supervisor("aig_side", "aigm_s")
    groups.set_state("aig_core", is_default=True)
    for group_id, type_key in (("aig_core", "common"), ("aig_core", "doc"), ("aig_side", "common")):
        profiles.create(group_id, type_key)
    return clock.now_iso()


def test_reads_that_match_no_row(store):
    nothing = () if store.dialect == dialect.MYSQL else []
    by_groups = (groups.list_members, groups.list_roles, groups.list_mappings, groups.list_bindings)

    assert [groups.list_all(), groups.list_visible(None), groups.list_visible("usr_one"),
            profiles.list_profiles("aig_none")] == [nothing] * 4
    assert [read(["aig_none"]) for read in by_groups] == [nothing] * 4
    assert [read([]) for read in by_groups] == [[]] * 4
    assert [groups.get("aig_none"), groups.get_role_group(), groups.get_default(), groups.get_by_name_hash(digest("x")),
            groups.get_member("aig_none", "aigm_none"), groups.get_member_by_provider("aig_none", "prov_none"),
            groups.get_role("aig_none", "aigr_none"), groups.get_role_by_name_hash("aig_none", digest("x")),
            profiles.get("aig_none", "common")] == [None] * 9


@pytest.mark.parametrize("given, kept", [
    ({}, {}),
    ({"owner_user_id": "", "description": "Text"}, {"description": "Text"}),
    ({"group_type": "role", "owner_user_id": "usr_one"},
     {"group_type": "role", "role_group_key": "role", "owner_user_id": "usr_one", "owner_key": "user:usr_one"}),
], ids=["defaults", "blank owner", "role group of a user"])
def test_created_group_is_stored_whole_and_read_back(changes, clock, given, kept):
    stored = changes(groups.create, group_data("aig_new", "New", **given))
    expected = group_row("aig_new", "New", clock.now_iso(), **kept)

    assert stored == {("ai_groups", "aig_new"): {**expected, **UNUSED_COLUMNS}}
    assert_row(groups.get("aig_new"), expected)


def test_groups_are_listed_newest_change_first_and_only_to_their_viewers(store, clock):
    first = clock.now_iso()
    for group_id in ("aig_d", "aig_b", "aig_a"):
        groups.create(group_data(group_id, group_id))
    clock.advance(minutes=1)
    second = clock.now_iso()
    groups.create(group_data("aig_c", "aig_c", owner_user_id="usr_one"))
    clock.advance(minutes=1)
    groups.touch("aig_b")
    touched = group_row("aig_b", "aig_b", first, updated_at=clock.now_iso())
    own = group_row("aig_c", "aig_c", second, owner_user_id="usr_one", owner_key="user:usr_one")
    older = [group_row("aig_a", "aig_a", first), group_row("aig_d", "aig_d", first)]

    assert_rows(groups.list_all(), [touched, own, *older])
    assert_rows(groups.list_visible("usr_one"), [touched, own, *older])
    for viewer in (None, "", "usr_two"):
        assert_rows(groups.list_visible(viewer), [touched, *older])


def test_role_group_default_and_name_are_looked_up_per_owner(start):
    groups.create(group_data("aig_role", "Roles", group_type="role"))
    groups.create(group_data("aig_own_role", "Roles", group_type="role", owner_user_id="usr_one"))
    groups.set_state("aig_own", is_default=True, owner_user_id="usr_one")
    role = {"group_type": "role", "role_group_key": "role"}
    user = {"owner_user_id": "usr_one", "owner_key": "user:usr_one"}
    core = group_row("aig_core", "Core", start, supervisor_member_id="aigm_a", default_key="default")
    own = group_row("aig_own", "Core", start, default_key="default", **user)

    assert_row(groups.get_role_group(), group_row("aig_role", "Roles", start, **role))
    assert_row(groups.get_role_group("usr_one"), group_row("aig_own_role", "Roles", start, **role, **user))
    assert_row(groups.get_default(), core)
    assert_row(groups.get_default("usr_one"), own)
    assert_row(groups.get_by_name_hash(digest("Core")), core)
    assert_row(groups.get_by_name_hash(digest("Core"), "usr_one"), own)
    assert [groups.get_role_group("usr_two"), groups.get_default("usr_two"),
            groups.get_by_name_hash(digest("Core"), "usr_two"),
            groups.get_by_name_hash(digest("Side"), "usr_one")] == [None] * 4


def test_update_changes_the_name_and_the_description_only(start, changes):
    assert changes(groups.update, "aig_core", {**named("Renamed"), "description": "Text"}) == {
        CORE: {**named("Renamed"), "description": "Text", **TOUCHED}}
    assert changes(groups.update, "aig_core", {**named("Renamed"), "description": None}) == {
        CORE: {"description": None, **TOUCHED}}
    assert changes(groups.update, "aig_none", {**named("Other"), "description": None}) == {}


def test_supervisor_is_set_and_cleared(start, changes):
    assert changes(groups.set_supervisor, "aig_core", "aigm_b") == {CORE: {"supervisor_member_id": "aigm_b", **TOUCHED}}
    assert changes(groups.set_supervisor, "aig_core", None) == {CORE: {"supervisor_member_id": None, **TOUCHED}}
    assert changes(groups.set_supervisor, "aig_none", None) == {}


def test_team_is_switched_off_and_on(start, changes):
    assert changes(groups.set_state, "aig_side", enabled=False) == {SIDE: {"enabled": 0, **TOUCHED}}
    assert changes(groups.set_state, "aig_side", enabled=True) == {SIDE: {"enabled": 1, **TOUCHED}}
    assert changes(groups.set_state, "aig_core", enabled=True) == {CORE: TOUCHED}
    assert changes(groups.set_state, "aig_core", enabled=False) == {
        CORE: {"enabled": 0, "default_key": None, **TOUCHED}}
    assert changes(groups.set_state, "aig_core", enabled=False, is_default=True) == {CORE: TOUCHED}
    assert changes(groups.set_state, "aig_core", enabled=True, is_default=True) == {
        CORE: {"enabled": 1, "default_key": "default", **TOUCHED}}


def test_default_flag_moves_inside_one_owner(start, changes):
    assert changes(groups.set_state, "aig_own", is_default=True, owner_user_id="usr_one") == {
        OWN: {"default_key": "default", **TOUCHED}}
    assert changes(groups.set_state, "aig_side", is_default=True) == {
        CORE: {"default_key": None, **TOUCHED}, SIDE: {"default_key": "default", **TOUCHED}}
    assert changes(groups.set_state, "aig_side", is_default=True) == {SIDE: TOUCHED}
    assert changes(groups.set_state, "aig_side", is_default=False) == {SIDE: {"default_key": None, **TOUCHED}}
    assert changes(groups.set_state, "aig_own") == {}


@pytest.mark.parametrize("write", [groups.touch, profiles.lock_group], ids=["touch", "lock_group"])
def test_only_the_change_time_of_the_group_moves(start, changes, write):
    assert changes(write, "aig_core") == {CORE: TOUCHED}
    assert changes(write, "aig_none") == {}


def test_deleted_group_takes_its_rows_of_every_table_along(start, changes):
    assert changes(groups.delete, "aig_core") == dict.fromkeys([
        CORE, (MEMBER, "aigm_a"), (MEMBER, "aigm_b"), (ROLE, "aigr_lead"), (ROLE, "aigr_dev"),
        (HELD, "aigm_a", "aigr_lead"), (HELD, "aigm_a", "aigr_dev"), (HELD, "aigm_b", "aigr_dev"),
        (SLOT, "aig_core", "work_executor"), (SLOT, "aig_core", "reviewer"), (SLOT, "aig_core", "reworker"),
        (PROFILE, "aig_core", "common"), (PROFILE, "aig_core", "doc")], DELETED)
    assert changes(groups.delete, "aig_core") == {}


def test_added_member_is_stored_and_members_are_read_by_group_oldest_first(start, changes, clock):
    added = changes(groups.add_member, "aig_core", "aigm_0", "prov_c")
    new = member_row("aigm_0", "aig_core", "prov_c", clock.now_iso())
    core = [member_row("aigm_a", "aig_core", "prov_a", start), member_row("aigm_b", "aig_core", "prov_b", start)]
    side = member_row("aigm_s", "aig_side", "prov_a", start)

    assert added == {(MEMBER, "aigm_0"): new, CORE: TOUCHED}
    assert_rows(groups.list_members(["aig_core"]), [*core, new])
    assert_rows(groups.list_members(["aig_side", "aig_none", "aig_core"]), [*core, side, new])
    assert_row(groups.get_member("aig_core", "aigm_0"), new)
    assert_row(groups.get_member_by_provider("aig_side", "prov_a"), side)
    assert groups.get_member("aig_side", "aigm_a") is None
    assert groups.get_member_by_provider("aig_side", "prov_b") is None


def test_removed_member_leaves_its_roles_slots_and_supervision(start, changes):
    assert changes(groups.remove_member, "aig_core", "aigm_b", "prov_b") == {
        (MEMBER, "aigm_b"): DELETED, (HELD, "aigm_b", "aigr_dev"): DELETED,
        (SLOT, "aig_core", "reviewer"): DELETED, CORE: TOUCHED}
    assert changes(groups.remove_member, "aig_core", "aigm_a", "prov_a") == {
        (MEMBER, "aigm_a"): DELETED, (HELD, "aigm_a", "aigr_lead"): DELETED, (HELD, "aigm_a", "aigr_dev"): DELETED,
        (SLOT, "aig_core", "work_executor"): DELETED, (SLOT, "aig_core", "reworker"): DELETED,
        CORE: {"supervisor_member_id": None, **TOUCHED}}
    through_another_group = changes(groups.remove_member, "aig_core", "aigm_s", "prov_none")
    assert through_another_group == {(HELD, "aigm_s", "aigr_side"): DELETED, CORE: TOUCHED}


def test_created_role_is_stored_and_roles_are_listed_by_position(start, changes, clock):
    fields = {"description": "Text", "criteria": '["execution"]'}
    created = changes(groups.create_role, role_data("aigr_a", "aig_core", "Late", 1, **fields))
    late = role_row("aigr_a", "aig_core", "Late", 1, clock.now_iso(), **fields)
    lead = role_row("aigr_lead", "aig_core", "Lead", 1, start, description="Leads", criteria='["reasoning"]')
    dev = role_row("aigr_dev", "aig_core", "Dev", 2, start)

    assert created == {(ROLE, "aigr_a"): late, CORE: TOUCHED}
    assert_rows(groups.list_roles(["aig_core"]), [lead, late, dev])
    assert_rows(groups.list_roles(["aig_core", "aig_side"]),
                [lead, role_row("aigr_side", "aig_side", "Dev", 1, start), late, dev])


def test_role_is_found_in_its_own_group_only_and_the_next_position_follows_the_highest(start):
    assert_row(groups.get_role("aig_core", "aigr_dev"), role_row("aigr_dev", "aig_core", "Dev", 2, start))
    assert_row(groups.get_role_by_name_hash("aig_side", digest("Dev")), {"role_id": "aigr_side", "name_key": "dev"})
    assert groups.get_role("aig_side", "aigr_dev") is None
    assert groups.get_role_by_name_hash("aig_side", digest("Lead")) is None

    positions = [groups.next_role_position(group_id) for group_id in ("aig_core", "aig_side", "aig_own", "aig_none")]
    assert [(type(position), position) for position in positions] == [(int, 3), (int, 2), (int, 1), (int, 1)]


def test_updated_role_keeps_its_position_and_its_group_is_touched(start, changes):
    row = {**named("Renamed"), "description": None, "criteria": None}

    assert changes(groups.update_role, "aig_core", "aigr_lead", {**row, "position": 9}) == {
        (ROLE, "aigr_lead"): {**row, **TOUCHED}, CORE: TOUCHED}
    assert changes(groups.update_role, "aig_side", "aigr_lead", row) == {SIDE: TOUCHED}


def test_deleted_role_is_taken_from_its_members(start, changes):
    assert changes(groups.delete_role, "aig_side", "aigr_lead") == {
        (HELD, "aigm_a", "aigr_lead"): DELETED, SIDE: TOUCHED}
    assert changes(groups.delete_role, "aig_core", "aigr_dev") == {
        (ROLE, "aigr_dev"): DELETED, (HELD, "aigm_a", "aigr_dev"): DELETED,
        (HELD, "aigm_b", "aigr_dev"): DELETED, CORE: TOUCHED}


def test_member_roles_are_replaced_whole_or_not_at_all(store, start, changes):
    def mapping(member_id, role_id, group_id="aig_core"):
        return {"member_id": member_id, "role_id": role_id, "ai_group_id": group_id}

    others = [mapping("aigm_b", "aigr_dev"), mapping("aigm_s", "aigr_side", "aig_side")]
    assert_rows(groups.list_mappings(["aig_side", "aig_core"]),
                [mapping("aigm_a", "aigr_dev"), mapping("aigm_a", "aigr_lead"), *others])

    assert changes(groups.set_member_roles, "aig_core", "aigm_a", ["aigr_dev"]) == {
        (HELD, "aigm_a", "aigr_lead"): DELETED, (HELD, "aigm_a", "aigr_dev"): {"created_at": NOW}, CORE: TOUCHED}
    assert_rows(groups.list_mappings(["aig_side", "aig_core"]), [*others, mapping("aigm_a", "aigr_dev")])

    before = snapshot(store)
    with pytest.raises(Exception) as refused:
        groups.set_member_roles("aig_core", "aigm_a", ["aigr_lead", "aigr_lead"])
    assert is_unique_violation(refused.value)
    assert snapshot(store) == before

    assert changes(groups.set_member_roles, "aig_core", "aigm_a", []) == {
        (HELD, "aigm_a", "aigr_dev"): DELETED, CORE: TOUCHED}


def test_runtime_slots_are_replaced_and_empty_or_unknown_ones_are_left_out(start, changes, clock):
    def listed(*group_ids):
        return sorted(groups.list_bindings(list(group_ids)), key=lambda row: (row["ai_group_id"], row["slot"]))

    def binding(group_id, slot, provider_id, stamp):
        return {"ai_group_id": group_id, "slot": slot, "provider_id": provider_id, "updated_at": stamp}

    side = binding("aig_side", "work_executor", "prov_a", start)
    assert_rows(listed("aig_side", "aig_core"), [
        binding("aig_core", "reviewer", "prov_b", start), binding("aig_core", "reworker", "prov_a", start),
        binding("aig_core", "work_executor", "prov_a", start), side])

    slots = {"work_executor": "prov_b", "reviewer": None, "reworker": "", "unknown": "prov_a"}
    assert changes(groups.replace_bindings, "aig_core", slots) == {
        (SLOT, "aig_core", "work_executor"): {"provider_id": "prov_b", **TOUCHED},
        (SLOT, "aig_core", "reviewer"): DELETED, (SLOT, "aig_core", "reworker"): DELETED, CORE: TOUCHED}
    assert_rows(listed("aig_core", "aig_side"),
                [binding("aig_core", "work_executor", "prov_b", clock.now_iso()), side])
    assert changes(groups.replace_bindings, "aig_core", {}) == {
        (SLOT, "aig_core", "work_executor"): DELETED, CORE: TOUCHED}


def test_profiles_are_created_at_the_end_listed_by_position_and_deleted(start, changes, clock):
    common = profile_row("aig_core", "common", 0, "unset", start)
    created = changes(profiles.create, "aig_core", "task")
    task = profile_row("aig_core", "task", 2, "inherit", clock.now_iso())
    assert created == {(PROFILE, "aig_core", "task"): task}
    assert_rows(profiles.list_profiles("aig_core"), [common, profile_row("aig_core", "doc", 1, "inherit", start), task])

    assert changes(profiles.delete, "aig_core", "doc") == {(PROFILE, "aig_core", "doc"): DELETED}
    assert changes(profiles.delete, "aig_core", "doc") == {}
    with pytest.raises(ValueError, match="common profile cannot be deleted"):
        profiles.delete("aig_core", "common")
    changes(profiles.create, "aig_core", "again")
    again = profile_row("aig_core", "again", 3, "inherit", clock.now_iso())
    assert_rows(profiles.list_profiles("aig_core"), [common, task, again])

    changes(profiles.create, "aig_own", "task")
    changes(profiles.create, "aig_own", "common")
    assert [(row["type_key"], row["position"]) for row in profiles.list_profiles("aig_own")] == [
        ("common", 0), ("task", 1)]


def test_profile_cells_and_review_count_change_alone(start, changes, clock):
    place, key = (PROFILE, "aig_core", "doc"), ("aig_core", "doc")
    for role in profiles.ROLES:
        kind, provider, name = f"{role}_kind", f"{role}_provider_id", f"{role}_provider_name"
        assert changes(profiles.set_cell, *key, role, "assigned", "prov_a", "AI A") == {
            place: {kind: "assigned", provider: "prov_a", name: "AI A", **TOUCHED}}
        assert changes(profiles.set_cell, *key, role, "assigned", "prov_a", None) == {place: {name: None, **TOUCHED}}
        assert changes(profiles.set_cell, *key, role, "not_used", None, None) == {
            place: {kind: "not_used", provider: None, **TOUCHED}}
    with pytest.raises(ValueError, match="invalid role"):
        profiles.set_cell(*key, "writer", "not_used", None, None)
    for count in (3, 0):
        assert changes(profiles.set_review_count, *key, count) == {place: {"review_count": count, **TOUCHED}}
        assert_row(profiles.get(*key), profile_row(*key, 1, "not_used", start, review_count=count,
                                                   updated_at=clock.now_iso()))
    assert changes(profiles.set_review_count, *key, None) == {place: {"review_count": None, **TOUCHED}}

    assert changes(profiles.set_cell, "aig_core", "task", "review", "not_used", None, None) == {}
    assert changes(profiles.set_review_count, "aig_core", "task", 1) == {}
