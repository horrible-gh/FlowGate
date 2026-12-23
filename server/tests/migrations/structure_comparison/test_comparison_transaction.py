"""What the comparison does beside the PostgreSQL database: nothing stays, and spellings are not differences."""
import pytest

from db_migration.compare import compare_database, read_structure
from db_migration.errors import DatabaseUnavailable, MigrationError
from db_migration.target import Target

ITEM = "CREATE TABLE item (id SERIAL PRIMARY KEY, status VARCHAR(20) CHECK (status IN ('open', 'closed')))"
OPEN = "status IN ('open', 'closed')"
RESTORED = ("((status)::text = ANY (ARRAY[('open'::character varying)::text, "
            "('closed'::character varying)::text]))")


@pytest.mark.parametrize("restored", ["baseline", "database"])
def test_expressions_of_a_restored_dump_are_the_same(postgres, filled, restored):
    def structure(condition):
        return [f"CREATE TABLE item (status VARCHAR(20), CONSTRAINT ck_item CHECK ({condition}))",
                f"CREATE INDEX idx_item ON item (status) WHERE {condition}",
                f"CREATE VIEW v_item AS SELECT status FROM item WHERE {condition}"]

    sides = {"baseline": structure(OPEN), "database": structure(OPEN), restored: structure(RESTORED)}
    target = filled(postgres, sides["database"])
    shown = postgres.query("SELECT pg_get_constraintdef(oid) AS text FROM pg_constraint WHERE conname = 'ck_item'")

    comparison = compare_database(target, sides["baseline"])

    assert ("ANY ((ARRAY[" in shown[0]["text"]) == (restored == "baseline")
    assert comparison.differences == ()


def test_restored_expression_with_another_value_is_still_a_difference(postgres, filled):
    target = filled(postgres, [f"CREATE TABLE item (status VARCHAR(20), CONSTRAINT ck_item CHECK ({RESTORED}))"])

    comparison = compare_database(
        target, ["CREATE TABLE item (status VARCHAR(20), CONSTRAINT ck_item CHECK (status IN ('open', 'gone')))"])

    assert [(one.kind, one.name) for one in comparison.differences] == [("check", "item.ck_item")]


NOT_BUILDING = "not a statement that builds a baseline"
BAD_STATEMENTS = {
    "commit": ("COMMIT", "controls the transaction"),
    "commit behind another statement": ("CREATE TABLE a (x INTEGER); /* now */ commit", "controls the transaction"),
    "schema in use": ("CREATE TABLE public.a (x INTEGER)", "names the schema public"),
    "schema in use in capitals": ("CREATE TABLE PUBLIC.a (x INTEGER)", "names the schema public"),
    "schema in use before a comment": ("CREATE TABLE a AS SELECT * FROM public/**/.item", "names the schema public"),
    "schema in use in Unicode escapes": (r'CREATE TABLE a AS SELECT * FROM U&"\0070ublic".item', "Unicode escapes"),
    "schema in use after a text with a quote": (r"CREATE TABLE a AS SELECT E'\'' AS x FROM public.item --'",
                                                "names the schema public"),
    "another search_path": ("SET LOCAL search_path TO public", NOT_BUILDING),
    "another schema": ("SET SCHEMA 'public'", NOT_BUILDING),
    "search_path behind another statement": ("SELECT 1; RESET search_path", NOT_BUILDING),
    "search_path in a call": ("CREATE TABLE a AS SELECT set_config('search_path', 'public', true) AS x",
                              r"calls set_config\(\)"),
    "search_path in a quoted call": ("""SELECT pg_catalog."set_config" ('search_path', 'public', true)""",
                                     r"calls set_config\(\)"),
    "table moved to the schema in use": ("ALTER TABLE item SET SCHEMA public", NOT_BUILDING),
    "block": ("DO $$ BEGIN PERFORM setval('public.item_id_seq', 900); END $$", NOT_BUILDING),
    "SQL in a text": ("SELECT query_to_xml('SELECT setval(''public.item_id_seq'', 900)', true, true, '')",
                      r"calls query_to_xml\(\)"),
    "sequence in use": ("SELECT setval('public.item_id_seq', 900)", "names the schema public"),
    "sequence by its number": ("SELECT setval(oid::regclass, 900) FROM pg_class WHERE relname = 'item_id_seq'",
                               "without the plain name"),
    "sequence by a joined name": ("CREATE TABLE a (x BIGINT DEFAULT nextval('pub' || 'lic.item_id_seq'))",
                                  "without the plain name"),
    "sequence that only the database has": ("SELECT setval('other_seq', 900)", "other_seq"),
    "refused": ("CREATE TABLE item (x INTEGER)", "already exists"),
}


@pytest.mark.parametrize("case", BAD_STATEMENTS)
def test_baseline_that_cannot_be_built_leaves_nothing(postgres, filled, contents, case):
    statement, message = BAD_STATEMENTS[case]
    target = filled(postgres, [ITEM, "CREATE SEQUENCE other_seq"])
    postgres.query("SELECT setval('item_id_seq', 7)")
    before = contents(postgres)

    with pytest.raises(MigrationError, match=f"statement 2: .*{message}"):
        compare_database(target, [ITEM, statement])

    assert contents(postgres) == before


def test_sequence_of_the_database_keeps_its_value_when_the_baseline_turns_to_its_schema(postgres, filled):
    target = filled(postgres, [ITEM])
    postgres.query("SELECT setval('item_id_seq', 7)")

    with pytest.raises(MigrationError, match=f"statement 2: .*{NOT_BUILDING}"):
        compare_database(target, [ITEM, "SET LOCAL search_path TO public", "SELECT setval('item_id_seq', 900)"])

    assert postgres.query("SELECT last_value, is_called FROM item_id_seq") == [{"last_value": 7, "is_called": True}]


def test_baseline_may_fill_its_own_tables_and_set_its_own_sequences(postgres, filled, contents):
    statements = [ITEM, "CREATE TABLE a AS SELECT nextval('item_id_seq'::regclass) AS x",
                  "ALTER TABLE a ALTER COLUMN x SET DEFAULT nextval('item_id_seq')",
                  "SELECT pg_catalog.setval('item_id_seq', 900, true)"]
    target = filled(postgres, statements[:3])
    postgres.query("SELECT setval('item_id_seq', 7)")
    before = contents(postgres)

    assert compare_database(target, statements).differences == ()
    assert contents(postgres) == before


def test_default_that_counts_in_another_schema_is_not_called(postgres, filled):
    target = filled(postgres, ["CREATE SCHEMA elsewhere", "CREATE SEQUENCE elsewhere.numbers",
                               "CREATE TABLE item (id BIGINT DEFAULT nextval('elsewhere.numbers'))"])

    comparison = compare_database(target, ["CREATE TABLE item AS SELECT CAST(1 AS BIGINT) AS id"])

    assert [(one.kind, one.name) for one in comparison.differences] == [("column", "item.id")]
    assert postgres.query("SELECT is_called FROM elsewhere.numbers") == [{"is_called": False}]


def test_words_of_a_transaction_inside_a_text_are_accepted(postgres, filled):
    statements = ["CREATE TABLE a (x VARCHAR(20) DEFAULT '; commit') -- ; commit"]

    assert compare_database(filled(postgres, statements), statements).differences == ()


def test_sequence_behind_its_table_is_only_a_warning(postgres, filled, contents):
    statements = ["CREATE TABLE item AS SELECT 5 AS id", "CREATE SEQUENCE item_id_seq OWNED BY item.id"]
    target = filled(postgres, statements)
    before = contents(postgres)

    behind = compare_database(target, statements)

    assert behind.differences == ()
    assert behind.warnings == ("sequence item_id_seq is behind the highest number in item.id",)
    assert contents(postgres) == before
    for used, warned in ((True, False), (False, True)):
        postgres.query("SELECT setval('item_id_seq', 5, ?)", [used])
        assert bool(compare_database(target, statements).warnings) == warned


def test_missing_privilege_is_named(postgres, filled, contents):
    target = filled(postgres, [ITEM, f'REVOKE CREATE ON DATABASE "{postgres.database}" FROM CURRENT_USER'])
    if postgres.query("SELECT has_database_privilege(current_database(), 'CREATE') AS held")[0]["held"]:
        pytest.skip("this account has every privilege")
    before = contents(postgres)

    with pytest.raises(MigrationError, match="CREATE privilege on the database"):
        compare_database(target, [ITEM])

    assert contents(postgres) == before


def rebuilt(structure) -> list:
    """Statements that create ``structure`` again from its definitions, in the order a dump has."""
    def of(kind):
        return [(name, structure.tables[key], text) for key, text in structure.definitions.items()
                for name in [key[1]] if key[0] == kind]

    columns = {}
    for name, table, text in of("column"):
        columns.setdefault(table, []).append(f'"{name.partition(".")[2]}" {text}')
    constraints = [f'ALTER TABLE "{table}" ADD CONSTRAINT "{name.partition(".")[2]}" {text}'
                   for kind in ("primary key", "unique", "check", "foreign key") for name, table, text in of(kind)]
    return [*(f'CREATE SEQUENCE "{name}" {text.partition(" ")[2].partition(" ")[2].partition(" ")[2]}'
              for name, _table, text in of("sequence")),
            *(f'CREATE TABLE "{name}" ({", ".join(columns[name])})' for name, _table, _text in of("table")),
            *(f'ALTER SEQUENCE "{name}" {" ".join(text.split(" ")[:3])}' for name, _table, text in of("sequence")),
            *constraints,
            *(text.replace(" INDEX ON ", f' INDEX "{name}" ON ', 1) for name, _table, text in of("index")),
            *(f'CREATE VIEW "{name}" AS {text}' for name, _table, text in of("view"))]


def test_whole_structure_built_from_its_definitions_is_the_same(postgres_latest, filled):
    target = filled(postgres_latest, [])
    structure = read_structure(target)

    comparison = compare_database(target, rebuilt(structure))

    assert len(structure.definitions) > 3000
    assert [str(difference) for difference in comparison.differences] == []


def test_server_that_does_not_answer_is_worth_another_try():
    # Port 1 on this machine: nothing listens there.
    target = Target("postgres", host="127.0.0.1", port=1, user="someone", password="kept-secret", database="none")

    with pytest.raises(DatabaseUnavailable) as raised:
        compare_database(target, [])

    assert raised.value.exit_code == 1 and "kept-secret" not in str(raised.value)
