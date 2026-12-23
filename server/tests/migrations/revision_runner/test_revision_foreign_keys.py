"""A revision may not leave a row without its parent, unless that row was already like that."""
import pytest

from db_migration.errors import MigrationError, NewForeignKeyViolations, RevisionFailed
from db_migration.foreign_keys import foreign_key_violations
from db_migration.runner import apply_revisions
from db_migration.state import State

CHILD = {
    "row numbers": "CREATE TABLE child (code TEXT PRIMARY KEY, parent_id INTEGER REFERENCES parent (id))",
    "without rowid": "CREATE TABLE child (code TEXT PRIMARY KEY, parent_id INTEGER REFERENCES parent) WITHOUT ROWID",
    "column named rowid": "CREATE TABLE child (code TEXT PRIMARY KEY, parent_id INTEGER REFERENCES parent (id), "
                          "RowId TEXT DEFAULT 'shadow')",
    "generated column named rowid": "CREATE TABLE child (code TEXT PRIMARY KEY, "
                                    "parent_id INTEGER REFERENCES parent (id), rowid TEXT AS ('shadow'))",
    "every name of the row number taken": (
        "CREATE TABLE child (code TEXT PRIMARY KEY, parent_id INTEGER REFERENCES parent (id), "
        "rowid TEXT DEFAULT 'shadow', _rowid_ TEXT DEFAULT 'shadow', oid TEXT DEFAULT 'shadow')"),
}
WITHOUT_KEY = "CREATE TABLE child (code TEXT, parent_id INTEGER REFERENCES parent (id))"
ROWS = """
    op.bulk_insert(sa.table("parent", sa.column("id")), [{"id": 1}, {"id": 2}])
    op.bulk_insert(sa.table("child", sa.column("code"), sa.column("parent_id")),
                   [{"code": "a", "parent_id": 2}, {"code": "b", "parent_id": 1}, {"code": "c", "parent_id": 2}])
"""


@pytest.fixture
def family(sqlite_scratch, sqlite_target, folder, judged):
    """``family(child)``: parents and children with one violation from before: the parent of ``b`` is gone."""
    def make(child):
        folder.add("family", "CREATE TABLE parent (id INTEGER PRIMARY KEY)", child, then=ROWS)
        apply_revisions(judged(sqlite_target, folder), folder.path)
        sqlite_scratch.execute("PRAGMA foreign_keys = OFF")
        sqlite_scratch.execute("DELETE FROM parent WHERE id = 1")
        assert len(sqlite_scratch.foreign_key_violations()) == 1
    return make


@pytest.fixture
def change(sqlite_target, folder, judged):
    def run(*statements, then="pass"):
        folder.add("change", *statements, after="family", then=then)
        return apply_revisions(judged(sqlite_target, folder), folder.path)
    return run


REFUSED = {
    "one repaired, another broken": ("UPDATE child SET parent_id = 2 WHERE code = 'b'",
                                     "UPDATE child SET parent_id = 77 WHERE code = 'c'"),
    "same row, another missing parent": ("UPDATE child SET parent_id = 77 WHERE code = 'b'",),
}


@pytest.mark.parametrize("child", CHILD.values(), ids=CHILD.keys())
@pytest.mark.parametrize("statements", REFUSED.values(), ids=REFUSED.keys())
def test_other_violation_in_the_same_number_undoes_the_revision(family, change, sqlite_scratch, contents, child,
                                                               statements):
    family(child)
    before = contents(sqlite_scratch)

    with pytest.raises(RevisionFailed) as failure:
        change("CREATE TABLE extra (id INTEGER)", *statements)

    assert isinstance(failure.value.__cause__, NewForeignKeyViolations)
    assert "child row '" in str(failure.value) and "77" not in str(failure.value)
    assert contents(sqlite_scratch) == before


def test_rows_without_a_primary_key_are_counted_by_their_value(family, change, sqlite_scratch, contents):
    family(WITHOUT_KEY)
    before = contents(sqlite_scratch)

    with pytest.raises(RevisionFailed, match="1 new foreign key violations"):
        change("UPDATE child SET parent_id = 1 WHERE code = 'c'")

    assert contents(sqlite_scratch) == before


@pytest.mark.parametrize("child", [*CHILD.values(), WITHOUT_KEY], ids=[*CHILD, "without key"])
@pytest.mark.parametrize("statement", ["UPDATE child SET parent_id = 2", "UPDATE child SET code = code"],
                         ids=["repaired", "unchanged"])
def test_violation_from_before_may_stay_or_go(family, change, sqlite_target, folder, judged, child, statement):
    family(child)

    change(statement)

    assert judged(sqlite_target, folder).state is State.CURRENT


# the parent's column, its value, the child's column, its value
OTHER_TYPES = {
    "text with a leading zero": ("TEXT", "01", "INTEGER", 1),
    "text in a column without a type": ("", "1", "INTEGER", 1),
}


@pytest.mark.parametrize("form", ["", "WITHOUT ROWID"], ids=["row numbers", "without rowid"])
@pytest.mark.parametrize("case", OTHER_TYPES)
def test_key_of_another_type_that_does_not_match_undoes_the_revision(sqlite_target, sqlite_scratch, folder, judged,
                                                                     contents, case, form):
    parent_type, parent, child_type, child = OTHER_TYPES[case]
    folder.add("family", f"CREATE TABLE parent (id {parent_type} NOT NULL PRIMARY KEY)",
               f"CREATE TABLE child (code TEXT PRIMARY KEY, parent_id {child_type} REFERENCES parent (id)) {form}",
               then=f'op.bulk_insert(sa.table("parent", sa.column("id")), [{{"id": {parent!r}}}])')
    apply_revisions(judged(sqlite_target, folder), folder.path)
    before = contents(sqlite_scratch)
    folder.add("change", after="family", then=f"""
        op.bulk_insert(sa.table("child", sa.column("code"), sa.column("parent_id")),
                       [{{"code": "a", "parent_id": {child!r}}}])
    """)

    with pytest.raises(RevisionFailed, match="1 new foreign key violations: child row 'a'") as failure:
        apply_revisions(judged(sqlite_target, folder), folder.path)

    assert isinstance(failure.value.__cause__, NewForeignKeyViolations)
    assert contents(sqlite_scratch) == before


def test_key_that_matches_only_after_its_conversion_is_no_violation(sqlite_target, folder, judged):
    folder.add("family", "CREATE TABLE parent (id TEXT NOT NULL PRIMARY KEY)",
               "CREATE TABLE child (code TEXT PRIMARY KEY, parent_id INTEGER REFERENCES parent (id)) WITHOUT ROWID",
               then="""
        op.bulk_insert(sa.table("parent", sa.column("id")), [{"id": "1"}])
        op.bulk_insert(sa.table("child", sa.column("code"), sa.column("parent_id")), [{"code": "a", "parent_id": 1}])
    """)

    apply_revisions(judged(sqlite_target, folder), folder.path)

    assert judged(sqlite_target, folder).state is State.CURRENT


def test_violations_that_cannot_be_told_apart_undo_the_revision(sqlite_target, sqlite_scratch, folder, judged,
                                                                contents):
    # Only the primary key ignores the case, not its column: the first child reaches the parent for SQLite alone.
    folder.add("family", "CREATE TABLE parent (id TEXT NOT NULL, PRIMARY KEY (id COLLATE NOCASE))",
               "CREATE TABLE child (code TEXT PRIMARY KEY, parent_id TEXT REFERENCES parent) WITHOUT ROWID",
               then='op.bulk_insert(sa.table("parent", sa.column("id")), [{"id": "one"}])')
    apply_revisions(judged(sqlite_target, folder), folder.path)
    before = contents(sqlite_scratch)
    folder.add("change", after="family", then="""
        op.bulk_insert(sa.table("child", sa.column("code"), sa.column("parent_id")),
                       [{"code": "a", "parent_id": "ONE"}, {"code": "b", "parent_id": "two"}])
    """)

    with pytest.raises(RevisionFailed, match="1 rows without their parent, but 2 were found") as failure:
        apply_revisions(judged(sqlite_target, folder), folder.path)

    assert type(failure.value.__cause__) is MigrationError
    assert contents(sqlite_scratch) == before


def test_rebuilt_table_with_new_row_numbers_is_accepted(family, change, sqlite_scratch):
    family(CHILD["row numbers"])
    numbers = sqlite_scratch.foreign_key_violations()
    violations = foreign_key_violations(sqlite_scratch.connection)

    change("DELETE FROM child WHERE code = 'a'", then="""
        with op.batch_alter_table("child", recreate="always") as batch:
            batch.add_column(sa.Column("note", sa.Text()))
    """)

    assert sqlite_scratch.foreign_key_violations() != numbers
    assert foreign_key_violations(sqlite_scratch.connection) == violations
    (violation, count), = violations.items()
    assert (violation, count) == (("child", ("b",), ("parent_id",), (1,), "parent"), 1)
