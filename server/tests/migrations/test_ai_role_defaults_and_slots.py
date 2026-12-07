"""AI role tables of migrations 163 to 165: the objects exist, the account default, slot and init rows obey their
CHECK rules, and a parent delete takes the slots, init rows and assignments but never the invocation records.

The checks write rows into one database per file; a row the database accepts is removed again.
"""
import pytest

from testkit import db as testdb
from testkit.seed import migrations_ai_roles as roles
from testkit.seed import migrations_core_schema as core
from testkit.seed import migrations_probe as probe

ROLE_TABLES = set(roles.KEYS)

ACCOUNT_CASES = [
    ({"instruction_kind": "assigned", "instruction_provider_id": "p"}, False),
    ({"instruction_kind": "assigned", "instruction_provider_id": "  "}, True),
    ({"instruction_kind": "not_used", "instruction_provider_name": "n"}, True),
    ({"instruction_kind": "not_used", "instruction_provider_id": "p"}, True),
    ({"instruction_kind": "unset"}, True),
]
SLOT_CASES = [
    ({"kind": "assigned", "provider_id": "p", "source": "card_explicit", "set_by": "u1"}, False),
    ({"kind": "not_used", "source": "pending_fill"}, False),
    ({"kind": "assigned", "provider_id": "", "source": "card_explicit", "set_by": "u1"}, True),
    ({"kind": "not_used", "provider_id": "-", "source": "card_explicit", "set_by": "u1"}, True),
    ({"kind": "not_used", "source": "pending_fill", "set_by": "u1"}, True),
    ({"kind": "not_used", "source": "card_explicit"}, True),
    ({"kind": "not_used", "source": "legacy", "set_by": "u1"}, True),
]
INIT_CASES = [
    ({"state": "pending_init"}, False),
    ({"state": "initialized", "initialized_at": roles.T}, False),
    ({"state": "initialized"}, True),
    ({"state": "pending_init", "initialized_at": roles.T}, True),
    ({"state": "legacy"}, True),
]


@pytest.fixture(scope="module")
def role_db(latest_sqlite_file, tmp_path_factory):
    with probe.latest_scratch(testdb.db_kind(), tmp_path_factory.mktemp("role-tables"), latest_sqlite_file) as scratch:
        roles.seed_project(scratch)
        roles.add_parents(scratch, group="g1", run="r1", attempt="a1", user="u1")
        yield scratch


def test_role_tables_indexes_added_columns_and_cleanup_triggers_exist(role_db):
    schema = role_db.schema()

    assert ROLE_TABLES <= set(schema["tables"])
    assert roles.NEW_INDEXES <= {name for _table, name in schema["indexes"]}
    for table, columns in roles.ADDED_COLUMNS.items():
        assert columns <= schema["tables"][table]
    if role_db.kind == "sqlite":
        assert roles.TRIGGERS <= core.trigger_names(role_db)


@pytest.mark.parametrize(("over", "refused"), ACCOUNT_CASES, ids=[roles.case_id(*case) for case in ACCOUNT_CASES])
def test_account_role_default_is_refused_or_kept_by_its_checks(role_db, over, refused):
    assert roles.refuses(role_db, "user_ai_role_defaults", roles.account_row(**over)) is refused


@pytest.mark.parametrize(("over", "refused"), SLOT_CASES, ids=[roles.case_id(*case) for case in SLOT_CASES])
def test_card_role_slot_is_refused_or_kept_by_its_checks(role_db, over, refused):
    assert roles.refuses(role_db, "graph_node_role_slots", roles.slot_row(**over)) is refused


@pytest.mark.parametrize(("over", "refused"), INIT_CASES, ids=[roles.case_id(*case) for case in INIT_CASES])
def test_role_init_row_is_refused_or_kept_by_its_checks(role_db, over, refused):
    assert roles.refuses(role_db, "graph_node_role_init", roles.init_row(**over)) is refused


def count(role_db, table, **where):
    return probe.count_rows(role_db, table, **where)


def test_parent_deletes_take_slots_init_rows_and_assignments_but_never_records(role_db):
    ids = roles.add_family(role_db, "keys_on")
    roles.invalidate_attempt(role_db, ids["attempt"])
    assert count(role_db, "graph_stage_assignments", attempt_id=ids["attempt"]) == 1

    roles.delete_attempt(role_db, ids["attempt"])
    assert count(role_db, "graph_stage_assignments", attempt_id=ids["attempt"]) == 0
    roles.delete_group(role_db, ids["group"])
    roles.delete_user(role_db, ids["user"])

    assert count(role_db, "graph_node_role_slots", group_id=ids["group"]) == 0
    assert count(role_db, "graph_node_role_init", group_id=ids["group"]) == 0
    assert count(role_db, "user_ai_role_defaults", user_id=ids["user"]) == 0
    assert count(role_db, "ai_role_invocations", ai_run_id="keep_keys_on") == 1


def test_cleanup_triggers_take_the_same_rows_when_foreign_keys_are_off(role_db):
    if role_db.kind != "sqlite":
        pytest.skip("the cleanup triggers exist on SQLite only")
    ids = roles.add_family(role_db, "keys_off")
    roles.set_foreign_keys(role_db, False)
    try:
        roles.delete_attempt(role_db, ids["attempt"])
        roles.delete_group(role_db, ids["group"])
    finally:
        roles.set_foreign_keys(role_db, True)

    assert count(role_db, "graph_stage_assignments", attempt_id=ids["attempt"]) == 0
    assert count(role_db, "graph_node_role_slots", group_id=ids["group"]) == 0
    assert count(role_db, "graph_node_role_init", group_id=ids["group"]) == 0
    assert count(role_db, "ai_role_invocations", ai_run_id="keep_keys_off") == 1
