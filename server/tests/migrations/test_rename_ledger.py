"""The rename ledger and the rename finder: a file recorded under an older name counts as applied.

The previous method recorded applied migrations by file name alone. ``RENAMES`` (static ledger) and
``find_renamed_migrations`` (found from the file sets) say which shipped file such a name stands for.
"""
import pytest

from db_migration.renames import (RENAMES, find_renamed_migrations, match_names, migration_key, migration_slug,
                                  planned_renames)
from testkit.seed import migrations as migration_seed
from testkit.seed.migrations import DIALECTS

OLD_NAMES = [old for old, _new in RENAMES]
NEW_NAMES = {new for _old, new in RENAMES}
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


# ── the names a database recorded against the shipped files ─────────────────────────────────────

@pytest.mark.parametrize(("old", "new"), RENAMES, ids=OLD_NAMES)
def test_each_old_name_stands_for_its_new_name(old, new):
    assert planned_renames({old}) == [(old, new, False)]
    assert match_names({old}, {new}) == ({new}, set())


@pytest.mark.parametrize("dialect", DIALECTS)
def test_database_recorded_under_every_old_name_lacks_no_shipped_file(dialect):
    shipped = migration_seed.migration_names(dialect)

    assert match_names((shipped - NEW_NAMES) | set(OLD_NAMES), shipped) == (shipped, set())


def test_new_names_and_an_empty_ledger_need_no_rename():
    assert planned_renames(NEW_NAMES) == []
    assert planned_renames(()) == []


def test_old_name_beside_the_new_one_is_marked_as_already_recorded():
    old, new = RENAMES[0]

    assert planned_renames({old, new}) == [(old, new, True)]
    assert match_names({old, new}, {new}) == ({new}, set())


def test_slug_change_on_the_same_ordinal_is_known_to_the_ledger_only():
    old, new = RENAME_095

    assert find_renamed_migrations({old}, {new}) == []
    assert match_names({old}, {new}) == ({new}, set())


@pytest.mark.parametrize("dialect", DIALECTS)
def test_letter_added_to_a_shipped_name_is_found_among_all_files(dialect):
    shipped = migration_seed.migration_names(dialect)
    recorded = (shipped - {"089_user_ui_settings.sql"}) | {"089a_user_ui_settings.sql"}

    assert find_renamed_migrations(recorded, shipped) == [("089a_user_ui_settings.sql", "089_user_ui_settings.sql")]
    assert match_names(recorded, shipped) == (shipped, set())


@pytest.mark.parametrize("dialect", DIALECTS)
def test_renamed_copy_key_file_does_not_hide_the_chat_file_of_the_same_ordinal(dialect):
    old, new = "233_tr_self_check_copy_key.sql", "233a_tr_self_check_copy_key.sql"
    chat = "233_test_runs_triggered_via_chat.sql"
    shipped = migration_seed.migration_names(dialect)
    later = {name for name in shipped if name >= chat}

    present, unknown = match_names((shipped - later) | {old}, shipped)

    assert chat in later and new in later
    assert (shipped - present, unknown) == (later - {new}, set())
