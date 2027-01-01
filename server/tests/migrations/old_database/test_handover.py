"""Which databases of the previous method are taken over, and what that writes."""
import shutil

import pytest

from db_migration.backup import list_backups
from db_migration.errors import MigrationError, RevisionFolderError
from db_migration.legacy import BRIDGE_VERSION, examine, explain, hand_over, shipped_files
from db_migration.renames import RENAMES, match_names, planned_renames
from db_migration.revisions import SCRIPT_LOCATION
from db_migration.runner import apply_revisions
from db_migration.state import State
from db_migration.target import Target
from testkit.seed.migrations_probe import insert_row

VERSION_ONLY = ((), ("alembic_version",))
LETTERED = ("089_user_ui_settings.sql", "089a_user_ui_settings.sql")
LATER = """
from alembic import op

revision = "later"
down_revision = "baseline"
rollback = "code_ok"


def upgrade():
    op.execute("CREATE TABLE later (id INTEGER PRIMARY KEY)")
"""
TOUCH = "UPDATE projects SET project_name = project_name || ' touched'"
# What may hang on a version table, by the kind of database.
ADDED = {
    "trigger": {
        "sqlite": [f"CREATE TRIGGER touch AFTER INSERT ON alembic_version BEGIN {TOUCH}; END"],
        "postgres": ["CREATE FUNCTION touch() RETURNS trigger LANGUAGE plpgsql "
                     f"AS $$ BEGIN {TOUCH}; RETURN NEW; END $$",
                     "CREATE TRIGGER touch AFTER INSERT ON alembic_version FOR EACH ROW EXECUTE FUNCTION touch()"]},
    "rule": {"postgres": [f"CREATE RULE touch AS ON INSERT TO alembic_version DO ALSO {TOUCH}"]},
    "column": dict.fromkeys(("sqlite", "postgres"), ["ALTER TABLE alembic_version ADD COLUMN note VARCHAR(80)"]),
}


FOREIGN_KEYS = """
SELECT t.relname AS tbl, c.conname AS name, c.condeferrable, c.condeferred, pg_get_constraintdef(c.oid) AS definition
FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid WHERE c.contype = 'f' ORDER BY 1, 2
"""


def deferral(database) -> dict:
    """Whether and when PostgreSQL may defer each foreign key, by table and name."""
    return {(row["tbl"], row["name"]): (row["condeferrable"], row["condeferred"])
            for row in database.scratch.query(FOREIGN_KEYS)}


@pytest.fixture
def deferrable(old):
    """``old`` as earlier versions left it after the rename of a module: every foreign key is DEFERRABLE."""
    if old.kind != "postgres":
        pytest.skip("only PostgreSQL keeps this setting in the foreign key")
    for table, name in deferral(old):
        old.scratch.execute(f'ALTER TABLE "{table}" ALTER CONSTRAINT "{name}" DEFERRABLE INITIALLY IMMEDIATE')
    assert set(deferral(old).values()) == {(True, False)}
    old.remember()
    return old


def state_of(database, location) -> State:
    return examine(database.target, location=location).judgement.state


def revisions_in(folder, source, *, baseline=True):
    """A copy of ``source``, which ends with the baseline, with ``later`` after it; without the baseline nothing can be handed over."""
    left_out = ("__pycache__",) if baseline else ("__pycache__", "baseline.py")
    shutil.copytree(source, folder, ignore=shutil.ignore_patterns(*left_out))
    source = LATER if baseline else LATER.replace('"baseline"', "None")
    (folder / "versions" / "later.py").write_text(source, encoding="utf-8")
    return folder


def fail_to_hand_over(judgement, folder, times) -> list:
    """The backups that ``times`` failed handovers leave."""
    for _ in range(times):
        with pytest.raises(MigrationError, match="was not handed over"):
            hand_over(judgement, folder)
    return [backup.path for backup in list_backups(judgement.target.path)]


def take_over(database, location):
    judgement = examine(database.target, location=location).judgement
    assert judgement.state is State.OLD_COMPLETE, explain(judgement)
    return hand_over(judgement, location)


def test_complete_database_gets_the_version_and_keeps_every_row(old, baseline_only):
    old.remember()

    backup = take_over(old, baseline_only)

    assert old.changes() == VERSION_ONLY
    assert old.versions() == ["baseline"]
    assert state_of(old, baseline_only) is State.CURRENT
    if old.kind == "sqlite":
        assert old.changes(Target("sqlite", path=str(backup))) == ((), ())
    else:
        assert backup is None


def test_database_recorded_under_the_old_names_is_taken_over_and_its_ledger_stays(old, baseline_only):
    for name, new in RENAMES:
        old.scratch.rename_ledger_row(new, name)
    recorded = old.scratch.applied_files()
    assert recorded.isdisjoint(new for _name, new in RENAMES)
    old.remember()

    take_over(old, baseline_only)

    assert old.changes() == VERSION_ONLY
    assert old.scratch.applied_files() == recorded


@pytest.mark.parametrize("repaired", [False, True])
def test_file_recorded_under_another_letter_is_no_missing_and_no_unknown_file(old, baseline_only, repaired):
    shipped, recorded = LETTERED
    old.scratch.rename_ledger_row(shipped, recorded)
    if repaired:   # the previous method adds the shipped name and leaves the other one
        assert old.scratch.apply_old_files() == [(recorded, shipped)]
    assert recorded in old.scratch.applied_files()

    take_over(old, baseline_only)

    assert old.versions() == ["baseline"]


def test_missing_files_stop_the_handover_and_are_named_with_the_version_that_applies_them(old):
    names = sorted(shipped_files(old.kind))
    missing = [names[100], names[-1]]
    old.forget(*missing)
    old.remember()

    judgement = examine(old.target).judgement
    lines = explain(judgement)
    with pytest.raises(ValueError):
        hand_over(judgement)

    assert (judgement.state, list(judgement.missing)) == (State.OLD_INCOMPLETE, missing)
    assert lines[:3] == ["Migration files that are not applied yet: 2", *(f"  {name}" for name in missing)]
    assert BRIDGE_VERSION in lines[3]
    assert old.changes() == ((), ())
    assert old.files() == []


def test_other_structure_stops_the_handover_and_every_difference_is_named(old):
    old.scratch.execute("ALTER TABLE projects ADD COLUMN surprise INTEGER")
    old.scratch.create_unrelated_table()
    old.remember()

    judgement = examine(old.target).judgement

    assert judgement.state is State.OLD_MISMATCH
    assert [difference.partition(": [")[0] for difference in judgement.differences] == [
        "only in the database: column projects.surprise", "only in the database: table unrelated"]
    assert old.changes() == ((), ())
    assert old.files() == []


def test_recorded_file_that_nobody_knows_stops_the_handover_and_a_listed_one_does_not(old):
    old.record("143_workflow_completion_decisions.sql")
    listed = examine(old.target)
    old.record("999_nobody_knows.sql")
    unknown = examine(old.target).judgement

    assert listed.judgement.state is State.OLD_COMPLETE
    assert "record 143_workflow_completion_decisions.sql" in listed.allowed
    assert unknown.state is State.OLD_MISMATCH
    assert unknown.differences == ("only in the database: record 999_nobody_knows.sql",)


def test_empty_version_table_as_alembic_made_it_is_used(without_version, baseline_only):
    assert without_version.versions() == []

    take_over(without_version, baseline_only)

    assert without_version.versions() == ["baseline"]
    assert state_of(without_version, baseline_only) is State.CURRENT


@pytest.mark.parametrize("kind", ADDED)
def test_empty_version_table_with_anything_added_stops_the_handover(without_version, kind):
    old = without_version
    if old.kind not in ADDED[kind]:
        pytest.skip(f"{old.kind} has no {kind}")
    for statement in ADDED[kind][old.kind]:
        old.scratch.execute(statement)
    old.remember()
    files = old.files()

    judgement = examine(old.target).judgement
    with pytest.raises(ValueError):
        hand_over(judgement)

    assert judgement.state is State.OLD_MISMATCH
    assert [difference.partition(": [")[0] for difference in judgement.differences] == [
        f"only in the database: {kind} alembic_version"]
    assert (old.changes(), old.versions(), old.files()) == (((), ()), [], files)
    if kind != "column":   # what the refusal prevents
        old.record_version("baseline")
        assert any("projects" in difference for difference in old.changes()[0])


def test_failed_handover_leaves_no_version_table(old, baseline_only, tmp_path):
    folder = revisions_in(tmp_path / "without-baseline", baseline_only, baseline=False)
    judgement = examine(old.target).judgement
    old.remember()

    with pytest.raises(MigrationError, match="was not handed over") as stopped:
        hand_over(judgement, folder)

    assert stopped.value.exit_code == 78
    assert old.versions() is None
    assert old.changes() == ((), ())


def test_backups_of_failed_handovers_stay_until_one_succeeds(old, baseline_only, tmp_path):
    if old.kind != "sqlite":
        pytest.skip("only SQLite databases are backed up")
    judgement = examine(old.target, location=baseline_only).judgement
    made = fail_to_hand_over(judgement, revisions_in(tmp_path / "without-baseline", baseline_only, baseline=False), 5)
    assert len(made) == 5

    saved = hand_over(judgement, baseline_only)

    assert [backup.path for backup in list_backups(old.target.path)] == [made[0], *made[3:], saved]


def test_backups_stay_after_a_handover_until_the_newest_revision_is_reached(old, baseline_only, tmp_path):
    if old.kind != "sqlite":
        pytest.skip("only SQLite databases are backed up")
    folder = revisions_in(tmp_path / "revisions", baseline_only)
    judgement = examine(old.target, location=folder).judgement
    made = fail_to_hand_over(judgement, revisions_in(tmp_path / "without-baseline", baseline_only, baseline=False), 5)

    made.append(hand_over(judgement, folder))
    assert [backup.path for backup in list_backups(old.target.path)] == made
    applied = apply_revisions(examine(old.target, location=folder).judgement, folder)

    assert [backup.path for backup in list_backups(old.target.path)] == [made[0], *made[4:], applied.backup]


def test_revisions_after_the_baseline_are_applied_after_the_handover(old, baseline_only, tmp_path):
    folder = revisions_in(tmp_path / "revisions", baseline_only)

    hand_over(examine(old.target, location=folder).judgement, folder)
    behind = examine(old.target, location=folder).judgement
    applied = apply_revisions(behind, folder)

    assert (behind.state, behind.version, behind.head) == (State.BEHIND, "baseline", "later")
    assert [revision.revision for revision in applied.revisions] == ["later"]
    assert old.versions() == ["later"]
    assert "later" in old.scratch.schema()["tables"]


def test_old_database_gets_the_work_base_column_of_a_group_from_its_revision(old):
    insert_row(old.scratch, "project_modules", {"module_id": "p_old:kept", "project_id": "p_old", "name": "kept",
                                                "created_at": "2026-01-01", "updated_at": "2026-01-01"})

    hand_over(examine(old.target).judgement)
    applied = apply_revisions(examine(old.target).judgement)

    assert "20270101_1203_9c4e" in [revision.revision for revision in applied.revisions]
    assert state_of(old, SCRIPT_LOCATION) is State.CURRENT
    rows = old.scratch.query("SELECT name, work_base_ref FROM project_modules WHERE project_id = 'p_old'")
    assert [(row["name"], row["work_base_ref"]) for row in rows] == [("kept", None)]


# ── foreign keys that a module rename left DEFERRABLE ───────────────────────

def test_deferrable_foreign_keys_are_put_back_by_the_handover_and_not_before(deferrable, baseline_only):
    judgement = examine(deferrable.target, location=baseline_only).judgement
    assert judgement.state is State.OLD_COMPLETE, explain(judgement)
    assert set(deferral(deferrable).values()) == {(True, False)}

    hand_over(judgement, baseline_only)

    assert set(deferral(deferrable).values()) == {(False, False)}
    assert deferrable.changes() == VERSION_ONLY
    assert state_of(deferrable, baseline_only) is State.CURRENT


def test_another_difference_beside_deferrable_foreign_keys_stops_the_handover(deferrable):
    deferrable.scratch.execute("ALTER TABLE projects ADD COLUMN surprise INTEGER")
    before = deferral(deferrable)

    judgement = examine(deferrable.target).judgement
    with pytest.raises(ValueError):
        hand_over(judgement)

    assert judgement.state is State.OLD_MISMATCH
    assert sorted(difference.partition(": [")[0] for difference in judgement.differences) == sorted([
        "only in the database: column projects.surprise",
        *(f"different: foreign key {table}.{name}" for table, name in before)])
    assert (deferral(deferrable), deferrable.versions()) == (before, None)


@pytest.mark.parametrize("ending", ["DEFERRABLE INITIALLY DEFERRED", "DEFERRABLE NOT VALID"])
def test_foreign_key_that_differs_in_more_than_deferrable_stops_the_handover(old, ending):
    if old.kind != "postgres":
        pytest.skip("only PostgreSQL keeps this setting in the foreign key")
    key = old.scratch.query(FOREIGN_KEYS)[0]
    old.scratch.execute(f'ALTER TABLE "{key["tbl"]}" DROP CONSTRAINT "{key["name"]}"')
    old.scratch.execute(f'ALTER TABLE "{key["tbl"]}" ADD CONSTRAINT "{key["name"]}" {key["definition"]} {ending}')
    before = deferral(old)

    judgement = examine(old.target).judgement

    assert judgement.state is State.OLD_MISMATCH
    assert judgement.differences == (f"different: foreign key {key['tbl']}.{key['name']}: [{key['definition']}] in the "
                                     f"baseline, [{key['definition']} {ending}] in the database",)
    assert (deferral(old), old.versions()) == (before, None)


@pytest.mark.parametrize("failing", ["foreign key", "version"])
def test_failed_handover_leaves_the_foreign_keys_deferrable(deferrable, baseline_only, tmp_path, failing):
    judgement = examine(deferrable.target).judgement
    folder = SCRIPT_LOCATION
    if failing == "version":
        folder = revisions_in(tmp_path / "without-baseline", baseline_only, baseline=False)
    else:
        table, name = max(deferral(deferrable))
        deferrable.scratch.execute(f'ALTER TABLE "{table}" DROP CONSTRAINT "{name}"')
    before = deferral(deferrable)

    with pytest.raises(MigrationError, match="was not handed over"):
        hand_over(judgement, folder)

    assert deferrable.versions() is None
    assert deferral(deferrable) == before


# ── names alone ─────────────────────────────────────────────────────────────

def test_converging_old_names_become_one_new_name():
    renames = (("001_a.sql", "001b_a.sql"), ("001a_a.sql", "001b_a.sql"))
    applied = {"001_a.sql", "001a_a.sql", "002_b.sql"}

    assert planned_renames(applied, renames) == [
        ("001_a.sql", "001b_a.sql", False), ("001a_a.sql", "001b_a.sql", True)]
    assert applied == {"001_a.sql", "001a_a.sql", "002_b.sql"}


@pytest.mark.parametrize("applied, shipped, present, unknown", [
    ({"001_a.sql"}, {"001_a.sql", "002_b.sql"}, {"001_a.sql"}, set()),
    ({"080b_x.sql"}, {"081a_x.sql"}, {"081a_x.sql"}, set()),
    ({"080b_x.sql", "081a_x.sql"}, {"081a_x.sql"}, {"081a_x.sql"}, set()),
    ({"001_a.sql", "009_gone.sql"}, {"001_a.sql"}, {"001_a.sql"}, {"009_gone.sql"}),
    ({"080_x.sql", "081_x.sql"}, {"082_x.sql"}, set(), {"080_x.sql", "081_x.sql"}),
], ids=["not-applied", "moved", "moved-and-repaired", "no-such-file", "two-candidates"])
def test_names_are_matched_as_a_start_of_the_previous_method_does(applied, shipped, present, unknown):
    assert match_names(applied, shipped) == (present, unknown)


def test_folder_without_files_is_an_error_and_not_a_complete_database():
    with pytest.raises(RevisionFolderError):
        shipped_files("no-such-kind")
