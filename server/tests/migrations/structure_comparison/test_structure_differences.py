"""Every kind of difference, made one at a time in a small database, is found; what does not count is not."""
import pytest

from db_migration.compare import REQUIRED_ROWS, compare_database

AUTO = {"sqlite": "INTEGER PRIMARY KEY AUTOINCREMENT", "postgres": "SERIAL PRIMARY KEY"}
BASELINE = (
    "CREATE TABLE parent (id {auto}, name VARCHAR(80) DEFAULT 'none' NOT NULL, size INTEGER)",
    "CREATE TABLE child (child_id INTEGER NOT NULL, other_id INTEGER NOT NULL, parent_id INTEGER, status VARCHAR(20), "
    "code VARCHAR(20), CONSTRAINT pk_child PRIMARY KEY (child_id), CONSTRAINT uq_child UNIQUE (parent_id, code), "
    "CONSTRAINT ck_child CHECK (status IN ('open', 'closed')), "
    "CONSTRAINT fk_child FOREIGN KEY (parent_id) REFERENCES parent(id) ON DELETE CASCADE)",
    "CREATE TABLE spare (x INTEGER)",
    "CREATE INDEX idx_child ON child (status, code) WHERE code = 'a'",
    "CREATE VIEW v_child AS SELECT child_id FROM child WHERE status = 'open'",
)
TRIGGER = "CREATE TRIGGER trg_parent AFTER DELETE ON parent BEGIN DELETE FROM child WHERE parent_id = OLD.id; END"
FOREIGN_KEY = ", CONSTRAINT fk_child FOREIGN KEY (parent_id) REFERENCES parent(id) ON DELETE CASCADE"


def baseline(kind) -> list:
    return [text.replace("{auto}", AUTO[kind]) for text in BASELINE] + ([TRIGGER] if kind == "sqlite" else [])


def edited(statements, old, new) -> list:
    assert any(old in text for text in statements), old
    return [text.replace(old, new) for text in statements]


def found_in(comparison) -> list:
    return [f"{one.problem.value}: {one.kind} {one.name}" for one in comparison.differences]


EXTRA = "only in the database"
OPEN_CLOSED = "child: (status in ('open', 'closed'))"
# text replaced in the baseline, statements after it, differences in SQLite, differences in PostgreSQL if others
CASES = {
    "table missing": ((), ["DROP TABLE spare"], ["missing: table spare"], None),
    "table left over": ((), ["CREATE TABLE old (id INTEGER PRIMARY KEY, x TEXT UNIQUE)"],
                        [f"{EXTRA}: table old"], None),
    "column missing": ((", size INTEGER", ""), [], ["missing: column parent.size"], None),
    "column left over": (("size INTEGER", "size INTEGER, old TEXT"), [], [f"{EXTRA}: column parent.old"], None),
    "column type": (("size INTEGER", "size BIGINT"), [], ["different: column parent.size"], None),
    "column length": (("name VARCHAR(80)", "name VARCHAR(40)"), [], ["different: column parent.name"], None),
    "column NULL": ((" DEFAULT 'none' NOT NULL", " DEFAULT 'none'"), [], ["different: column parent.name"], None),
    "column default": (("'none'", "'None'"), [], ["different: column parent.name"], None),
    "column without default": ((" DEFAULT 'none'", ""), [], ["different: column parent.name"], None),
    "primary key": (("PRIMARY KEY (child_id)", "PRIMARY KEY (other_id)"), [],
                    ["different: primary key child"], ["different: primary key child.pk_child"]),
    "primary key missing": (("CONSTRAINT pk_child PRIMARY KEY (child_id), ", ""), [],
                            ["missing: primary key child"], ["missing: primary key child.pk_child"]),
    "unique": (("UNIQUE (parent_id, code)", "UNIQUE (code, parent_id)"), [],
               [f"{EXTRA}: unique child(code, parent_id)", "missing: unique child(parent_id, code)"],
               ["different: unique child.uq_child"]),
    "unique missing": (("CONSTRAINT uq_child UNIQUE (parent_id, code), ", ""), [],
                       ["missing: unique child(parent_id, code)"], ["missing: unique child.uq_child"]),
    "foreign key action": (("ON DELETE CASCADE", "ON DELETE SET NULL"), [],
                           ["different: foreign key child(parent_id)"], ["different: foreign key child.fk_child"]),
    "foreign key missing": ((FOREIGN_KEY, ""), [],
                            ["missing: foreign key child(parent_id)"], ["missing: foreign key child.fk_child"]),
    "check": (("'closed')", "'closed', 'gone')"), [],
              [f"missing: check {OPEN_CLOSED}", f"{EXTRA}: check child: (status in ('open', 'closed', 'gone'))"],
              ["different: check child.ck_child"]),
    "check by letter case": (("'closed')", "'Closed')"), [],
                             [f"{EXTRA}: check child: (status in ('open', 'Closed'))", f"missing: check {OPEN_CLOSED}"],
                             ["different: check child.ck_child"]),
    "check missing": (("CONSTRAINT ck_child CHECK (status IN ('open', 'closed')), ", ""), [],
                      [f"missing: check {OPEN_CLOSED}"], ["missing: check child.ck_child"]),
    "index columns": (("(status, code) WHERE", "(code, status) WHERE"), [], ["different: index idx_child"], None),
    "index unique": (("CREATE INDEX", "CREATE UNIQUE INDEX"), [], ["different: index idx_child"], None),
    "index condition": ((" WHERE code = 'a'", ""), [], ["different: index idx_child"], None),
    "index missing": ((), ["DROP INDEX idx_child"], ["missing: index idx_child"], None),
    "index left over": ((), ["CREATE INDEX idx_old ON spare (x)"], [f"{EXTRA}: index idx_old"], None),
    "view": (("SELECT child_id FROM", "SELECT other_id FROM"), [], ["different: view v_child"], None),
    "view missing": ((), ["DROP VIEW v_child"], ["missing: view v_child"], None),
    "view left over": ((), ["CREATE VIEW v_old AS SELECT x FROM spare"], [f"{EXTRA}: view v_old"], None),
    "constraint name": (("ck_child", "ck_old"), [], [],
                        [f"{EXTRA}: check child.ck_old", "missing: check child.ck_child"]),
}


@pytest.mark.parametrize("case", CASES)
def test_one_difference_is_found_and_nothing_is_changed(scratch, filled, contents, case):
    edit, after, in_sqlite, in_postgres = CASES[case]
    statements = baseline(scratch.kind)
    target = filled(scratch, [*(edited(statements, *edit) if edit else statements), *after])
    before = contents(scratch)

    comparison = compare_database(target, statements)

    expected = in_sqlite if scratch.kind == "sqlite" or in_postgres is None else in_postgres
    assert sorted(found_in(comparison)) == sorted(expected)
    assert contents(scratch) == before


SQLITE_CASES = {
    "trigger": (("AFTER DELETE", "BEFORE DELETE"), [], ["different: trigger trg_parent"]),
    "trigger missing": ((), ["DROP TRIGGER trg_parent"], ["missing: trigger trg_parent"]),
    "trigger left over": ((), ["CREATE TRIGGER t AFTER DELETE ON spare BEGIN DELETE FROM child; END"],
                          [f"{EXTRA}: trigger t"]),
    "numbers may be used again": ((" AUTOINCREMENT", ""), [], ["different: primary key parent"]),
    "collation": (("name VARCHAR(80)", "name VARCHAR(80) COLLATE NOCASE"), [], ["different: column parent.name"]),
}


@pytest.mark.parametrize("case", SQLITE_CASES)
def test_difference_only_sqlite_has_is_found(scratch, filled, case):
    if scratch.kind != "sqlite":
        pytest.skip("SQLite only")
    edit, after, expected = SQLITE_CASES[case]
    statements = baseline("sqlite")

    comparison = compare_database(filled(scratch, [*(edited(statements, *edit) if edit else statements), *after]),
                                  statements)

    assert found_in(comparison) == expected


POSTGRES_CASES = {
    "sequence without its column": ("ALTER SEQUENCE parent_id_seq OWNED BY NONE",
                                    ["different: sequence parent_id_seq"]),
    "sequence of another column": ("ALTER SEQUENCE parent_id_seq OWNED BY parent.size",
                                   ["different: sequence parent_id_seq"]),
    "sequence name": ("ALTER SEQUENCE parent_id_seq RENAME TO old_seq",
                      ["different: column parent.id", f"{EXTRA}: sequence old_seq", "missing: sequence parent_id_seq"]),
    "sequence missing": ("DROP SEQUENCE parent_id_seq CASCADE",
                         ["different: column parent.id", "missing: sequence parent_id_seq"]),
    "sequence left over": ("CREATE SEQUENCE old_seq", [f"{EXTRA}: sequence old_seq"]),
    "primary key name": ("ALTER TABLE child RENAME CONSTRAINT pk_child TO pk_old",
                         ["missing: primary key child.pk_child", f"{EXTRA}: primary key child.pk_old"]),
    "constraint not validated": (
        "ALTER TABLE child DROP CONSTRAINT ck_child, "
        "ADD CONSTRAINT ck_child CHECK (status IN ('open', 'closed')) NOT VALID", ["different: check child.ck_child"]),
}


@pytest.mark.parametrize("case", POSTGRES_CASES)
def test_difference_only_postgres_has_is_found(postgres, filled, case):
    change, expected = POSTGRES_CASES[case]
    statements = baseline("postgres")

    comparison = compare_database(filled(postgres, [*statements, change]), statements)

    assert found_in(comparison) == sorted(expected, key=lambda text: text.split(": ")[1])


def test_trigger_of_postgres_is_compared_with_its_firing_mode(postgres, filled):
    statements = ["CREATE TABLE item (x INTEGER)",
                  "CREATE TRIGGER trg_item BEFORE UPDATE ON item FOR EACH ROW "
                  "EXECUTE FUNCTION suppress_redundant_updates_trigger()"]
    target = filled(postgres, statements)
    assert compare_database(target, statements).differences == ()

    postgres.execute("ALTER TABLE item DISABLE TRIGGER trg_item")

    assert found_in(compare_database(target, statements)) == ["different: trigger item.trg_item"]


def test_column_order_comments_owner_rights_and_other_rows_do_not_count(scratch, filled):
    statements = baseline(scratch.kind)
    other = edited(statements, "child_id INTEGER NOT NULL, other_id INTEGER NOT NULL",
                   "other_id INTEGER NOT NULL, child_id INTEGER NOT NULL")
    template = "CREATE TABLE document_templates AS SELECT 'mine' AS body"
    if scratch.kind == "sqlite":
        other = edited(other, "size INTEGER", "/* in bytes, */ size  integer -- (or not)\n")
    else:
        other += ["COMMENT ON TABLE child IS 'a comment'", "COMMENT ON COLUMN parent.size IS 'in bytes'",
                  "GRANT SELECT ON child TO PUBLIC", "ALTER TABLE spare OWNER TO pg_database_owner"]

    comparison = compare_database(filled(scratch, [*other, template]), [*statements, template.replace("mine", "ours")])

    assert (comparison.differences, comparison.warnings) == ((), ())


def tables_with_required_rows() -> list:
    tables = []
    for (table, column), values in REQUIRED_ROWS.items():
        kind = "INTEGER" if column == "singleton" else "VARCHAR(64)"
        tables.append(f"CREATE TABLE {table} AS " + " UNION ALL ".join(
            f"SELECT CAST('{value}' AS {kind}) AS {column}" for value in values))
    return tables


@pytest.mark.parametrize("table, column, value", [(*key, value) for key, values in REQUIRED_ROWS.items()
                                                  for value in values])
def test_missing_required_row_is_found(scratch, filled, table, column, value):
    statements = tables_with_required_rows()
    target = filled(scratch, statements)
    assert found_in(compare_database(target, statements)) == []

    scratch.execute(f"DELETE FROM {table} WHERE {column} = ?", [int(value) if value == "1" else value])

    assert found_in(compare_database(target, statements)) == [f"missing: row {table}.{value}"]


def test_definitions_are_shown_and_values_of_rows_are_not(scratch, filled):
    statements = ["CREATE TABLE note (body VARCHAR(20))"]
    target = filled(scratch, ["CREATE TABLE note AS SELECT 'kept secret' AS body",
                              "CREATE TABLE old AS SELECT 'kept secret' AS body"])

    comparison = compare_database(target, statements)

    shown = [str(difference) for difference in comparison.differences]
    assert [text.split(":")[0] for text in shown] == ["different", EXTRA]
    assert "note.body" in shown[0] and "(20)" in shown[0]
    assert "secret" not in repr(comparison)
