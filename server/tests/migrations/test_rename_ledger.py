"""The rename ledger and the boot-time repair: a renamed file must not be applied a second time.

The migrator remembers applied migrations by file name alone, so a database that applied a file
under an older name sees the new name as pending. ``apply_migration_renames`` (static ledger) and
``reconcile_renamed_migrations`` (found from the file sets) move the bookkeeping, not the schema.
"""
from shutil import copyfile

import pytest

from flowgate.infra.db.migration_renames import RENAMES, apply_migration_renames
from migration_rename_repair import find_renamed_migrations, migration_key, migration_slug
from testkit import db as testdb
from testkit.seed import migrations as migration_seed
from testkit.seed.migrations import DIALECTS

OLD_NAMES = [old for old, _new in RENAMES]
NEW_NAMES = {new for _old, new in RENAMES}
# Final names with more than one already-applied history (no database holds two of them).
CONVERGING = [(old, new) for old, new in RENAMES if sum(1 for _o, n in RENAMES if n == new) > 1]
RENAME_095 = ("095_ai_invoke_api_diagnostics.sql", "095_ai_invoke_run_transport_diagnostics.sql")


# ── the ledger against the shipped files ────────────────────────────────────────────────────────

@pytest.mark.parametrize("dialect", DIALECTS)
def test_ledger_names_no_file_that_still_ships_and_every_new_name_ships(dialect):
    names = migration_seed.migration_names(dialect)
    assert sorted(old for old in OLD_NAMES if old in names) == []
    assert sorted(new for new in NEW_NAMES if new not in names) == []


def test_ledger_has_no_repeated_old_name_and_no_name_on_both_sides():
    assert len(set(OLD_NAMES)) == len(OLD_NAMES)
    assert set(OLD_NAMES).isdisjoint(NEW_NAMES)


def test_ledger_carries_the_ordinal_collision_renames():
    assert {
        ("078_continuation_auto_approve.sql", "078a_continuation_auto_approve.sql"),
        ("078_seed_work_plan_doctype.sql", "078b_seed_work_plan_doctype.sql"),
        ("079_ai_invoke_step_timeout.sql", "079a_ai_invoke_step_timeout.sql"),
        ("079_workflow_sequence_note_source.sql", "079b_workflow_sequence_note_source.sql"),
        ("080_ai_invoke_prompt_audit.sql", "080a_ai_invoke_prompt_audit.sql"),
        ("080_workflow_sequence_provider.sql", "081a_workflow_sequence_provider.sql"),
        RENAME_095,
    } <= set(RENAMES)


# ── the rename finder, on file sets alone ───────────────────────────────────────────────────────

@pytest.mark.parametrize(("applied", "on_disk", "expected"), [
    ({"042a_x.sql"}, {"042_x.sql"}, [("042a_x.sql", "042_x.sql")]),
    ({"042_x.sql"}, {"042a_x.sql"}, [("042_x.sql", "042a_x.sql")]),
    ({"080b_provider.sql"}, {"081a_provider.sql"}, [("080b_provider.sql", "081a_provider.sql")]),
    ({"001_a.sql"}, {"001_a.sql"}, []),
    ({"001_a.sql"}, {"001_a.sql", "002_b.sql"}, []),
    ({"090_x.sql"}, {"090_x.sql", "091_x.sql"}, []),
    ({"080_x.sql", "081_x.sql"}, {"082_x.sql"}, []),
    ({"080_x.sql"}, {"081_x.sql", "082_x.sql"}, []),
], ids=["letter-dropped", "letter-added", "moved-to-another-ordinal", "already-recorded", "genuinely-new",
        "both-names-still-ship", "two-applied-candidates", "two-pending-candidates"])
def test_rename_finder_pairs_only_what_the_file_sets_prove(applied, on_disk, expected):
    assert find_renamed_migrations(applied, on_disk) == expected


@pytest.mark.parametrize(("name", "key", "slug"), [
    ("042a_tokens_review_scope.sql", "042_tokens_review_scope.sql", "tokens_review_scope.sql"),
    ("042_Tokens_Review_Scope.sql", "042_tokens_review_scope.sql", "tokens_review_scope.sql"),
    ("215_test_evidence.sql", "215_test_evidence.sql", "test_evidence.sql"),
])
def test_migration_key_keeps_number_and_slug_and_slug_drops_the_ordinal(name, key, slug):
    assert migration_key(name) == key
    assert migration_slug(name) == slug


# ── the static ledger against a database's bookkeeping table ───────────────────────────────────

def test_every_old_name_is_carried_to_its_new_name(empty_database):
    empty_database.create_ledger(["001_flowgate_schema.sql", *OLD_NAMES])

    assert empty_database.carry_over_renames() == len(RENAMES)
    assert empty_database.applied_files() == {"001_flowgate_schema.sql", *NEW_NAMES}


def test_running_the_carry_over_again_changes_nothing(empty_database):
    empty_database.create_ledger(OLD_NAMES)
    empty_database.carry_over_renames()
    before = empty_database.applied_files()

    assert empty_database.carry_over_renames() == 0
    assert empty_database.applied_files() == before


def test_database_without_a_ledger_table_is_left_alone(empty_database):
    empty_database.create_unrelated_table()

    assert empty_database.carry_over_renames() == 0
    assert "migrations" not in empty_database.schema()["tables"]


def test_stale_old_row_beside_the_new_one_is_dropped(empty_database):
    old, new = RENAMES[0]
    empty_database.create_ledger([old, new])

    assert empty_database.carry_over_renames() == 1
    assert empty_database.applied_files() == {new}


def test_database_that_only_knows_the_new_names_is_untouched(empty_database):
    empty_database.create_ledger(sorted(NEW_NAMES))

    assert empty_database.carry_over_renames() == 0
    assert empty_database.applied_files() == NEW_NAMES


@pytest.mark.parametrize(("old", "new"), CONVERGING, ids=[old for old, _new in CONVERGING])
def test_each_applied_history_of_a_converging_name_reaches_the_final_name(empty_database, old, new):
    empty_database.create_ledger([old])

    assert empty_database.carry_over_renames() == 1
    assert empty_database.applied_files() == {new}


def test_missing_database_file_is_not_created(tmp_path):
    path = tmp_path / "never-existed.db"

    assert apply_migration_renames("sqlite3", sqlite_path=str(path)) == 0
    assert not path.exists()


# ── the real migrator after a rename ────────────────────────────────────────────────────────────

def test_upgrade_from_the_original_copy_key_migration_still_applies_the_chat_migration(tmp_path):
    kind = testdb.db_kind()
    old = "233_tr_self_check_copy_key.sql"
    new = "233a_tr_self_check_copy_key.sql"
    chat = "233_test_runs_triggered_via_chat.sql"
    # Reconstruct the branch that had applied only the self-check change at this ordinal.
    earlier = migration_seed.directory_before(kind, tmp_path, chat)
    copyfile(migration_seed.MIGRATIONS_ROOT / kind / new, earlier / old)

    with migration_seed.open_scratch(kind, tmp_path) as db:
        db.migrate(earlier)
        before = db.applied_files()
        assert old in before and chat not in before
        assert "copy_key" in db.schema()["tables"]["tr_self_check_runs"]

        assert db.carry_over_renames() == 1
        assert db.applied_files() == (before - {old}) | {new}
        assert db.migrate() == []
        after = db.applied_files()
        assert {chat, new} <= after
        assert after == migration_seed.migration_names(kind)
        assert db.carry_over_renames() == 0
        assert db.migrate() == []
        assert db.applied_files() == after


def test_reboot_after_every_rename_was_carried_over_applies_nothing_again(latest_database, database_kind):
    for old, new in RENAMES:
        latest_database.rename_ledger_row(new, old)

    assert latest_database.carry_over_renames() == len(NEW_NAMES)
    assert latest_database.migrate() == []
    assert latest_database.applied_files() == migration_seed.migration_names(database_kind)


def test_reboot_without_the_carry_over_applies_a_renamed_file_again_and_fails(sqlite_latest):
    # Neither pass of the repair can see a slug change on the same ordinal; only the ledger can.
    old, new = RENAME_095
    assert sqlite_latest.rename_ledger_row(new, old) == 1

    # sqloader re-raises every failure as a bare Exception, so the message is what names the cause.
    with pytest.raises(Exception, match=r"Failed to apply migration 095_ai_invoke_run_transport_diagnostics\.sql: duplicate column name"):
        sqlite_latest.migrate()


def test_reboot_after_the_slug_rename_carry_over_applies_nothing_again(sqlite_latest):
    old, new = RENAME_095
    sqlite_latest.rename_ledger_row(new, old)

    assert sqlite_latest.carry_over_renames() == 1
    assert sqlite_latest.migrate() == []
    assert new in sqlite_latest.applied_files()


def test_repair_records_a_letter_renamed_file_under_its_shipped_name(latest_database):
    latest_database.rename_ledger_row("089_user_ui_settings.sql", "089a_user_ui_settings.sql")

    assert latest_database.migrate() == [("089a_user_ui_settings.sql", "089_user_ui_settings.sql")]
    assert "089_user_ui_settings.sql" in latest_database.applied_files()
    assert latest_database.migrate() == []
