"""The definitions MariaDB reports, against the SQL that PostgreSQL installs."""
import re

import pytest

TYPES = {"integer": "int(11)", "bigint": "bigint(20)", "smallint": "smallint(6)", "text": "longtext",
         "timestamp without time zone": "datetime(6)"}
COLUMN = re.compile(r'"?(\w+)"? (.+?)(?: DEFAULT (.+?))?( NOT NULL)?', re.S)
TABLE = re.compile(r"CREATE TABLE (\w+) \(\n(.*)\n\)", re.S)
CHECK = re.compile(r"CONSTRAINT (\w+) CHECK ")
KEY = re.compile(r"ALTER TABLE ONLY (\w+)\s+ADD CONSTRAINT (\w+) (PRIMARY KEY|UNIQUE) \((.*)\)")
FOREIGN_KEY = re.compile(r"ALTER TABLE ONLY (\w+)\s+ADD CONSTRAINT (\w+) FOREIGN KEY \((.*?)\) "
                         r"REFERENCES (\w+)\((.*?)\)(?: ON DELETE (SET NULL|CASCADE|RESTRICT))?")
NUMBERED = re.compile(r"ALTER TABLE ONLY (\w+) ALTER COLUMN (\w+) SET DEFAULT nextval\(.*\)")
INDEX = re.compile(r"CREATE (UNIQUE )?INDEX (\w+) ON (\w+) USING btree \((.*?)\)(?: WHERE (.*))?", re.S)
VIEW = re.compile(r"CREATE (?:OR REPLACE )?VIEW (\w+) AS\s+SELECT\s+(.*?)(?:\n   FROM .*)?", re.S)
SEQUENCE = re.compile(r"(CREATE|ALTER) SEQUENCE .*", re.S)
UTC_TIME = "concat(utc_timestamp(6),'+00')"
CHANGEABLE = [
    ("check", "tokens.tokens_action_scope_check"), ("columns", "tokens"), ("default", "tokens.dry_run_count"),
    ("foreign key", "tokens.tokens_project_fkey"), ("index", "tokens.tokens_hash_key"), ("not null", "tokens.hash"),
    ("primary key", "tokens"), ("type", "tokens.created_at"), ("view", "v_tv_open"),
]
# What no definition shows; test_listed_behaviour.py shows each of them with rows.
BEHAVIOUR = {
    ("check", "agent_credentials.agent_credentials_check"),
    ("check", "agent_enrollments.agent_enrollments_check"),
    ("foreign key", "groups.groups_parent_id_fkey"),
    ("foreign key", "refresh_tokens.refresh_tokens_replaced_by_fkey"),
    ("view", "v_tv_progress"),
}


def split_list(text: str) -> list:
    """The parts between the commas that are in no parentheses."""
    parts, depth = [""], 0
    for character in text:
        depth += {"(": 1, ")": -1}.get(character, 0)
        if character == "," and not depth:
            parts.append("")
        else:
            parts[-1] += character
    return [part.strip().replace('"', "") for part in parts]


def mariadb_type(postgres: str) -> str:
    sized = re.fullmatch(r"character( varying)?\((\d+)\)", postgres)
    if sized:
        return f"{'varchar' if sized[1] else 'char'}({sized[2]})"
    return TYPES.get(postgres, postgres)


def mariadb_default(postgres):
    if postgres is None or postgres.startswith("NULL::"):
        return None
    if postgres == "CURRENT_TIMESTAMP":
        return "current_timestamp(6)"
    return {"true": "1", "false": "0"}.get(postgres, re.sub(r"::[a-z ]+$", "", postgres))


def postgres_definitions(statements) -> dict:
    found = {}
    for statement in statements:
        statement = statement.rstrip(";")
        if match := TABLE.fullmatch(statement):
            table, order = match[1], []
            for line in re.split(r",\n(?=    )", match[2]):
                if check := CHECK.match(line.strip()):
                    found["check", f"{table}.{check[1]}"] = True
                    continue
                name, kind, default, required = COLUMN.fullmatch(line.strip()).groups()
                order.append(name)
                found["type", f"{table}.{name}"] = mariadb_type(kind)
                found["default", f"{table}.{name}"] = mariadb_default(default)
                found["not null", f"{table}.{name}"] = bool(required)
            found["columns", table] = order
        elif match := KEY.fullmatch(statement):
            if match[3] == "UNIQUE":
                found["index", f"{match[1]}.{match[2]}"] = (True, split_list(match[4]), None)
            else:
                found["primary key", match[1]] = split_list(match[4])
        elif match := FOREIGN_KEY.fullmatch(statement):
            table, name, columns, parent, parent_columns, on_delete = match.groups()
            found["foreign key", f"{table}.{name}"] = (split_list(columns), parent, split_list(parent_columns),
                                                       on_delete or "RESTRICT", "RESTRICT")
        elif match := NUMBERED.fullmatch(statement):
            found["default", f"{match[1]}.{match[2]}"] = "auto_increment"
        elif match := INDEX.fullmatch(statement):
            unique, name, table, columns, condition = match.groups()
            found["index", f"{table}.{name}"] = (bool(unique), split_list(columns), condition)
        elif match := VIEW.fullmatch(statement):
            found["view", match[1]] = [re.search(r"(\w+)$", part)[1] for part in split_list(match[2])]
        else:
            assert SEQUENCE.fullmatch(statement), statement
    return found


def mariadb_definitions(installed) -> dict:
    found = {}
    views = {name for name, in installed.rows(
        "SELECT table_name FROM information_schema.views WHERE table_schema = DATABASE()")}
    for table, name, kind, default, nullable, extra in installed.rows(
            "SELECT table_name, column_name, column_type, column_default, is_nullable, extra "
            "FROM information_schema.columns WHERE table_schema = DATABASE() AND table_name <> 'alembic_version' "
            "ORDER BY table_name, ordinal_position"):
        if table in views:
            found.setdefault(("view", table), []).append(name)
        elif "GENERATED" in extra:
            assert "INVISIBLE" in extra
            found["column", f"{table}.{name}"] = kind
        else:
            found.setdefault(("columns", table), []).append(name)
            found["type", f"{table}.{name}"] = kind
            found["default", f"{table}.{name}"] = extra or (None if default == "NULL" else default)
            found["not null", f"{table}.{name}"] = nullable == "NO"
    for table, name in installed.rows(
            "SELECT table_name, constraint_name FROM information_schema.check_constraints "
            "WHERE constraint_schema = DATABASE() AND level = 'Table'"):
        found["check", f"{table}.{name}"] = True
    for table, name, repeats, column, order, length in installed.rows(
            "SELECT table_name, index_name, non_unique, column_name, collation, sub_part "
            "FROM information_schema.statistics WHERE table_schema = DATABASE() AND table_name <> 'alembic_version' "
            "ORDER BY table_name, index_name, seq_in_index"):
        column += (f"({length})" if length else "") + (" DESC" if order == "D" else "")
        if name == "PRIMARY":
            found.setdefault(("primary key", table), []).append(column)
        else:
            found.setdefault(("index", f"{table}.{name}"), (not repeats, [], None))[1].append(column)
    for table, name, column, parent, parent_column, on_delete, on_update in installed.rows(
            "SELECT k.table_name, k.constraint_name, k.column_name, k.referenced_table_name, k.referenced_column_name, "
            "r.delete_rule, r.update_rule FROM information_schema.key_column_usage k "
            "JOIN information_schema.referential_constraints r ON r.constraint_schema = k.constraint_schema "
            "AND r.table_name = k.table_name AND r.constraint_name = k.constraint_name "
            "WHERE k.constraint_schema = DATABASE() AND k.referenced_table_name IS NOT NULL "
            "ORDER BY k.table_name, k.constraint_name, k.ordinal_position"):
        rules = [{"NO ACTION": "RESTRICT"}.get(rule, rule) for rule in (on_delete, on_update)]
        key = found.setdefault(("foreign key", f"{table}.{name}"), ([], parent, [], *rules))
        key[0].append(column)
        key[2].append(parent_column)
    return found


@pytest.fixture(scope="module")
def definitions(mariadb, installed, baseline):
    folder = baseline.FOLDER / "postgres" / "schema.sql"
    statements = folder.read_text(encoding="utf-8").strip("\n").split(baseline.SEPARATOR)
    return postgres_definitions(statements), mariadb_definitions(installed)


def different(expected: dict, actual: dict) -> set:
    names = {key for key in expected.keys() | actual.keys() if expected.get(key) != actual.get(key)}
    limited = {key for key in names if key[0] == "type" and expected.get(key) == "longtext"
               and str(actual.get(key)).startswith("varchar")}
    return names - limited | {("length", name) for _kind, name in limited}


def test_definitions_differ_exactly_where_it_is_listed(definitions, differences):
    expected, actual = definitions
    found, listed = different(expected, actual), set(differences) - BEHAVIOUR

    details = {key: (expected.get(key), actual.get(key)) for key in sorted(found - listed)}
    assert details == {}
    assert sorted(listed - found) == []
    assert BEHAVIOUR <= set(differences)


def test_a_changed_definition_is_found(definitions):
    expected, actual = definitions
    assert set(CHANGEABLE) <= expected.keys() - different(expected, actual)
    for key in CHANGEABLE:
        assert key in different(expected, {**actual, key: "changed"})


def test_listed_lengths_are_the_installed_ones(definitions, differences):
    _expected, actual = definitions
    wrong = [name for (kind, name), reason in differences.items() if kind == "length"
             and reason.split(";")[0].lower() != actual["type", name]]

    assert wrong == []


def test_listed_defaults_are_the_time_in_utc(definitions, differences):
    _expected, actual = definitions

    assert {actual[key].lower() for key in differences if key[0] == "default"} == {UTC_TIME}


def test_a_generated_column_is_the_key_of_its_unique_index(definitions):
    _expected, actual = definitions
    generated = [name.split(".", 1) for kind, name in actual if kind == "column"]

    assert len(generated) == 10
    for table, column in generated:
        unique, columns, _condition = actual["index", f"{table}.{column.removeprefix('_g_')}"]
        assert unique and column in columns


def test_every_table_compares_text_by_bytes(mariadb, installed):
    tables = installed.rows("SELECT DISTINCT engine, table_collation FROM information_schema.tables "
                            "WHERE table_schema = DATABASE() AND table_type = 'BASE TABLE' "
                            "AND table_name <> 'alembic_version'")
    columns = installed.rows("SELECT DISTINCT c.collation_name FROM information_schema.columns c "
                             "JOIN information_schema.tables t USING (table_schema, table_name) "
                             "WHERE table_schema = DATABASE() AND t.table_type = 'BASE TABLE' "
                             "AND table_name <> 'alembic_version' AND c.collation_name IS NOT NULL")

    assert [tuple(row) for row in tables] == [("InnoDB", "utf8mb4_nopad_bin")]
    assert [tuple(row) for row in columns] == [("utf8mb4_nopad_bin",)]


def test_every_check_can_be_dropped_by_its_name(mariadb, installed):
    levels = installed.rows("SELECT level, COUNT(*) FROM information_schema.check_constraints "
                            "WHERE constraint_schema = DATABASE() GROUP BY level")

    assert [level for level, _count in levels] == ["Table"]
