"""Whether a database of the previous method has the structure of the baseline.

The baseline is built from its statements beside the database (a schema that is rolled back in PostgreSQL, a
memory database for SQLite), and the two catalogs are compared by name and definition. Nothing here writes to
the database, and no result holds a value of a row.
"""
from __future__ import annotations

import enum
import os
import re
import sqlite3
import uuid
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Collection, Iterable, Iterator, Mapping, Sequence

from sqlalchemy.engine import Connection
from sqlalchemy.exc import SQLAlchemyError

from db_migration.engine import create_migration_engine
from db_migration.errors import DatabaseUnavailable, MigrationError, UnreadableDatabase, driver_message
from db_migration.lock import is_sqlite_busy
from db_migration.revisions import SCRIPT_LOCATION
from db_migration.state import SEQUENCE, TABLE, VERSION_TABLE, VIEW
from db_migration.statements import run_statements
from db_migration.target import POSTGRES, SQLITE, Target, check_schema

ALLOWED_DIFFERENCES = SCRIPT_LOCATION / "allowed_differences.txt"

COLUMN, INDEX, TRIGGER = "column", "index", "trigger"
PRIMARY_KEY, UNIQUE, FOREIGN_KEY, CHECK = "primary key", "unique", "foreign key", "check"
ROW = "row"         # a row the server cannot work without
RECORD = "record"   # a file name in the ledger of the previous method that no file has

# Without one of these the server fails, whoever deleted it: (table, column) -> values.
REQUIRED_ROWS = {
    ("projects", "project_id"): ("__SYSTEM__",),
    ("roles", "role_id"): ("role_admin",),
    ("rbac_state", "state_key"): ("global",),
    ("ai_run_id_contract", "singleton"): ("1",),
    ("tr_self_check_capacity_lock", "lock_id"): ("host_capacity",),
    ("system_settings_lock", "lock_id"): ("env_variables", "commands", "system_paths"),
    ("command_queue_lock", "lock_id"): ("command_queue",),
}

Key = tuple[str, str]   # kind, name
Rows = Callable[[str], Sequence[Any]]


class Problem(enum.Enum):
    MISSING = "missing"
    DIFFERENT = "different"
    EXTRA = "only in the database"


@dataclass(frozen=True)
class Difference:
    problem: Problem
    kind: str
    name: str
    expected: str = ""   # the definition in the baseline
    found: str = ""      # the definition in the database

    def __str__(self) -> str:
        text = f"{self.problem.value}: {self.kind} {self.name}"
        if self.problem is Problem.DIFFERENT:
            return f"{text}: [{self.expected}] in the baseline, [{self.found}] in the database"
        definition = self.expected or self.found
        return f"{text}: [{definition}]" if definition else text


@dataclass(frozen=True)
class Allowed:
    kind: str
    name: str
    reason: str


@dataclass(frozen=True)
class Comparison:
    differences: tuple[Difference, ...]   # any of them stops the handover
    warnings: tuple[str, ...] = ()
    allowed: tuple[Difference, ...] = ()


@dataclass(frozen=True)
class Structure:
    definitions: Mapping[Key, str] = field(default_factory=dict)
    tables: Mapping[Key, str] = field(default_factory=dict)   # the table each of them belongs to, or ""


class AllowedDifferencesError(MigrationError):
    """The list holds what it must not. ``comparison`` is there when a comparison showed it."""

    def __init__(self, message: str, comparison: "Comparison | None" = None):
        super().__init__(message)
        self.comparison = comparison


def compare_database(target: Target, statements: Iterable[str], *, allowed: Collection[Allowed] = (),
                     unknown_records: Iterable[str] = ()) -> Comparison:
    """Compare the database with the structure that ``statements`` build; one item is one statement.

    ``unknown_records``: the names in the ledger that no file has. Raises ``AllowedDifferencesError`` when
    ``allowed`` names something the database lacks or has in another form.
    """
    if isinstance(statements, str):
        raise TypeError("statements must be a list of statements, not one string")
    statements = tuple(statements)
    if target.kind not in (SQLITE, POSTGRES):
        raise MigrationError(f"The structure of a {target.kind} database cannot be compared")
    with _connected(target, read_only=target.kind == SQLITE) as (connection, seen):
        if target.kind == SQLITE:
            differences, warnings = _compare_sqlite(connection, statements)
        else:
            differences, warnings = _compare_postgres(connection, statements, seen.schema)
    differences += [Difference(Problem.EXTRA, RECORD, name) for name in sorted(unknown_records)]
    return _set_allowed_apart(differences, warnings, allowed)


def read_structure(target: Target) -> Structure:
    if target.kind not in (SQLITE, POSTGRES):
        raise MigrationError(f"The structure of a {target.kind} database cannot be read")
    with _connected(target, read_only=True) as (connection, seen):
        rows = _rows_of(connection)
        if target.kind == SQLITE:
            return _read_sqlite(rows)
        _look_only_in(connection, seen.schema)
        return _read_postgres(rows)


def structure_differences(expected: Structure, found: Structure) -> list[Difference]:
    """What of ``expected`` is missing or different in ``found``, and what ``found`` has besides.

    A table on one side only stands for its columns and constraints. The foreign keys, indexes and triggers of
    a table only in ``found`` are still named, because they can act on other tables or take a name.
    """
    def goes_with_its_table(key: Key, side: Structure, other: Structure) -> bool:
        table = (TABLE, side.tables[key])
        return key != table and table in side.definitions and table not in other.definitions

    differences = []
    for key in sorted({*expected.definitions, *found.definitions}):
        kind, name = key
        wanted, actual = expected.definitions.get(key), found.definitions.get(key)
        if wanted == actual:
            continue
        if actual is None:
            if not goes_with_its_table(key, expected, found):
                differences.append(Difference(Problem.MISSING, kind, name, expected=wanted))
        elif wanted is None:
            if kind in (FOREIGN_KEY, INDEX, TRIGGER) or not goes_with_its_table(key, found, expected):
                differences.append(Difference(Problem.EXTRA, kind, name, found=actual))
        else:
            differences.append(Difference(Problem.DIFFERENT, kind, name, wanted, actual))
    return differences


# ── the list of allowed differences ──────────────────────────────────────────

_WORD = r"[\w$]+"
_NAMES = {
    **dict.fromkeys((TABLE, VIEW, INDEX, SEQUENCE), _WORD),
    **dict.fromkeys((COLUMN, CHECK), rf"{_WORD}\.{_WORD}"),
    **dict.fromkeys((PRIMARY_KEY, TRIGGER), rf"{_WORD}(\.{_WORD})?"),
    **dict.fromkeys((UNIQUE, FOREIGN_KEY), rf"{_WORD}(\.{_WORD}|\({_WORD}(, {_WORD})*\))"),
    RECORD: r"[\w.-]+\.sql",
}


def read_allowed_differences(path: "str | os.PathLike[str]" = ALLOWED_DIFFERENCES) -> tuple[Allowed, ...]:
    """The entries of the file: ``kind | exact name | reason``, one a line; ``#`` starts a comment line."""
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError) as error:
        raise AllowedDifferencesError(f"{path} cannot be read ({error})") from error
    entries: dict[Key, Allowed] = {}
    for number, line in enumerate(lines, 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        kind, name, reason = ([part.strip() for part in line.split("|", 2)] + ["", ""])[:3]
        if kind not in _NAMES:
            problem = f"{kind!r} is not one of {', '.join(sorted(_NAMES))}"
        elif not re.fullmatch(_NAMES[kind], name):
            problem = f"{name!r} is not the exact name of a {kind}"
        elif not reason:
            problem = "there is no reason"
        elif (kind, name) in entries:
            problem = f"{kind} {name} is there twice"
        else:
            entries[kind, name] = Allowed(kind, name, reason)
            continue
        raise AllowedDifferencesError(f"{path}, line {number}: {problem}")
    return tuple(entries.values())


def _set_allowed_apart(differences: Sequence[Difference], warnings: Sequence[str],
                       allowed: Collection[Allowed]) -> Comparison:
    listed = {(entry.kind, entry.name) for entry in allowed}
    named = [difference for difference in differences if (difference.kind, difference.name) in listed]
    accepted = tuple(difference for difference in named if difference.problem is Problem.EXTRA)
    comparison = Comparison(tuple(difference for difference in differences if difference not in accepted),
                            tuple(warnings), accepted)
    wrong = [str(difference) for difference in named if difference.problem is not Problem.EXTRA]
    if wrong:
        raise AllowedDifferencesError("Only what is in the database alone can be an allowed difference, not "
                                      + "; ".join(wrong), comparison)
    return comparison


# ── connections ──────────────────────────────────────────────────────────────

@contextmanager
def _connected(target: Target, *, read_only: bool) -> Iterator[tuple[Connection, Target]]:
    """A connection inside a transaction that is always rolled back, and the target as it sees it."""
    engine = create_migration_engine(target, read_only=read_only)
    failures = (SQLAlchemyError, engine.dialect.loaded_dbapi.Error)
    try:
        connection = engine.connect()
    except failures as error:
        raise DatabaseUnavailable(f"No connection to {target.describe()} ({driver_message(error)})") from error
    try:
        seen = check_schema(connection.connection.driver_connection, target)
        connection.begin()
        yield connection, seen
    except failures as error:
        original = getattr(error, "orig", None) or error
        passing = getattr(error, "connection_invalidated", False) or is_sqlite_busy(original)
        raise (DatabaseUnavailable if passing else UnreadableDatabase)(
            f"{target.describe()} cannot be compared ({driver_message(error)})") from error
    finally:
        connection.close()


def _rows_of(connection: Connection) -> Rows:
    return lambda sql: connection.exec_driver_sql(sql, execution_options={"no_parameters": True}).fetchall()


def _quoted(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _not_built(number: int, reason: str) -> MigrationError:
    return MigrationError(f"The baseline cannot be built for the comparison: statement {number}: {reason}")


def _missing_rows(rows: Rows, found: Structure) -> list[Difference]:
    return [Difference(Problem.MISSING, ROW, f"{table}.{value}")
            for (table, column), values in REQUIRED_ROWS.items() if (COLUMN, f"{table}.{column}") in found.definitions
            for value in values if not rows(f"SELECT 1 FROM {table} WHERE {column} = '{value}'")]


def _of_baseline(missing_rows: Iterable[Difference], expected: Structure) -> list[Difference]:
    return [row for row in missing_rows if (TABLE, row.name.partition(".")[0]) in expected.definitions]


class _Collected:
    """Gathers a structure; what shares a name is joined, so that none of it is lost."""

    def __init__(self) -> None:
        self._found: dict[Key, set[str]] = {}
        self._tables: dict[Key, str] = {}

    def add(self, kind: str, name: str, table: str, definition: str) -> None:
        if table == VERSION_TABLE:   # Alembic's own table; no baseline creates it
            return
        self._found.setdefault((kind, name), set()).add(definition)
        self._tables[kind, name] = table

    def structure(self) -> Structure:
        return Structure({key: "; ".join(sorted(texts)) for key, texts in self._found.items()}, self._tables)


# ── PostgreSQL ───────────────────────────────────────────────────────────────

# The catalog functions leave out the schema of whatever the search_path finds. With only the schema that is read
# in it, a name looks the same in every schema.
_RELATIONS = """
WITH relation AS (
    SELECT c.oid, c.relname, c.relkind FROM pg_catalog.pg_class c
    JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
    WHERE n.nspname = current_schema()
    AND NOT EXISTS (SELECT 1 FROM pg_catalog.pg_depend e WHERE e.classid = 'pg_catalog.pg_class'::regclass
                    AND e.objid = c.oid AND e.deptype = 'e')
)
"""
_SEQUENCES = """
FROM relation s JOIN pg_catalog.pg_sequence q ON q.seqrelid = s.oid
LEFT JOIN pg_catalog.pg_depend d ON d.classid = 'pg_catalog.pg_class'::regclass AND d.objid = s.oid
    AND d.refclassid = 'pg_catalog.pg_class'::regclass AND d.deptype IN ('a', 'i') AND d.refobjsubid > 0
LEFT JOIN pg_catalog.pg_class o ON o.oid = d.refobjid
LEFT JOIN pg_catalog.pg_attribute a ON a.attrelid = o.oid AND a.attnum = d.refobjsubid
"""
# Each gives kind, name, table and definition. The definitions of columns, checks, views and indexes are SQL that
# _parsed_again() can run.
_POSTGRES_QUERIES = tuple(_RELATIONS + query for query in (f"""
SELECT '{TABLE}', relname, relname, CASE relkind WHEN 'r' THEN '' WHEN 'p' THEN 'PARTITIONED' ELSE 'FOREIGN' END
FROM relation WHERE relkind IN ('r', 'p', 'f')
""", f"""
SELECT '{VIEW}', relname, '', CASE relkind WHEN 'm' THEN 'MATERIALIZED ' ELSE '' END || pg_get_viewdef(oid)
FROM relation WHERE relkind IN ('v', 'm')
""", f"""
SELECT '{COLUMN}', r.relname || '.' || a.attname, r.relname, concat_ws(' ', format_type(a.atttypid, a.atttypmod),
    CASE WHEN a.attcollation <> t.typcollation THEN 'COLLATE ' || quote_ident(l.collname) END,
    CASE a.attidentity WHEN 'a' THEN 'GENERATED ALWAYS AS IDENTITY'
        WHEN 'd' THEN 'GENERATED BY DEFAULT AS IDENTITY' END,
    CASE a.attgenerated WHEN '' THEN 'DEFAULT ' || pg_get_expr(d.adbin, d.adrelid)
        ELSE 'GENERATED ALWAYS AS (' || pg_get_expr(d.adbin, d.adrelid) || ')'
            || CASE a.attgenerated WHEN 's' THEN ' STORED' ELSE ' VIRTUAL' END END,
    CASE WHEN a.attnotnull THEN 'NOT NULL' END)
FROM relation r JOIN pg_catalog.pg_attribute a ON a.attrelid = r.oid AND a.attnum > 0 AND NOT a.attisdropped
JOIN pg_catalog.pg_type t ON t.oid = a.atttypid
LEFT JOIN pg_catalog.pg_collation l ON l.oid = a.attcollation
LEFT JOIN pg_catalog.pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum
WHERE r.relkind IN ('r', 'p', 'f')
""", f"""
SELECT CASE c.contype WHEN 'p' THEN '{PRIMARY_KEY}'
        WHEN 'f' THEN '{FOREIGN_KEY}' WHEN 'c' THEN '{CHECK}' ELSE '{UNIQUE}' END,
    r.relname || '.' || c.conname, r.relname, pg_get_constraintdef(c.oid)
FROM relation r JOIN pg_catalog.pg_constraint c ON c.conrelid = r.oid WHERE c.contype IN ('p', 'u', 'x', 'f', 'c')
""", f"""
SELECT '{INDEX}', i.relname, r.relname,
    replace(pg_get_indexdef(i.oid, 0, true), ' INDEX ' || quote_ident(i.relname) || ' ON ', ' INDEX ON ')
    || CASE WHEN x.indisvalid THEN '' ELSE ' INVALID' END
FROM relation r JOIN pg_catalog.pg_index x ON x.indrelid = r.oid JOIN pg_catalog.pg_class i ON i.oid = x.indexrelid
WHERE NOT EXISTS (SELECT 1 FROM pg_catalog.pg_constraint c WHERE c.conindid = i.oid AND c.contype IN ('p', 'u', 'x'))
""", f"""
SELECT '{TRIGGER}', r.relname || '.' || g.tgname, r.relname,
    pg_get_triggerdef(g.oid, true)
    || CASE g.tgenabled WHEN 'O' THEN '' ELSE ' (firing mode ' || g.tgenabled::text || ')' END
FROM relation r JOIN pg_catalog.pg_trigger g ON g.tgrelid = r.oid WHERE NOT g.tgisinternal
""", f"""
SELECT '{SEQUENCE}', s.relname, coalesce(o.relname, ''), concat_ws(' ',
    'OWNED BY ' || coalesce(o.relname || '.' || a.attname, 'NONE'), 'AS ' || format_type(q.seqtypid, NULL),
    'INCREMENT ' || q.seqincrement, 'MINVALUE ' || q.seqmin, 'MAXVALUE ' || q.seqmax,
    CASE WHEN q.seqcycle THEN 'CYCLE' END)
{_SEQUENCES}"""))
_OWNED_SEQUENCES = (f"{_RELATIONS} SELECT s.relname, o.relname, a.attname, q.seqincrement {_SEQUENCES} "
                    "WHERE o.oid IS NOT NULL")

_POSTGRES_TOKEN = re.compile(r"""
    (?P<skip>\s+|--[^\r\n]*|/\*.*?\*/)
  | (?P<escaped>[uU]&(?=['"]))
  | (?P<text>[eE]'(?:[^'\\]|\\.|'')*'|'(?:[^']|'')*'|\$(?P<tag>(?:[^\W\d]\w*)?)\$.*?\$(?P=tag)\$)
  | (?P<quoted>"(?:[^"]|"")*")
  | (?P<word>[^\W\d][\w$]*)
  | (?P<sign>::|.)
""", re.X | re.S)
_TRANSACTION_WORDS = {"abort", "begin", "commit", "end", "prepare", "rollback", "start"}
_BUILDING = re.compile(r"(create (table|view|sequence|trigger|(unique )?index|or replace view)|alter (table|sequence)"
                       r"|comment on|insert into|update|select)\b")
_SEQUENCE_NAME = re.compile(r"""'(?:"([^"]+)"|([^\W\d][\w$]*))(\..*)?'""", re.S)
# The other volatile functions are refused: one may change a sequence or a setting, or run SQL out of a string.
_HARMLESS = {"clock_timestamp", "gen_random_uuid", "random"}
_OUTSIDE = """
SELECT nspname, '' FROM pg_catalog.pg_namespace WHERE nspname NOT IN ('pg_catalog', 'information_schema')
UNION ALL SELECT '', proname FROM pg_catalog.pg_proc WHERE pronamespace = 'pg_catalog'::regnamespace
    AND provolatile = 'v' AND prorettype <> 'pg_catalog.trigger'::regtype
"""


def _compare_postgres(connection: Connection, statements: Sequence[str],
                      schema: str) -> tuple[list[Difference], list[str]]:
    rows = _rows_of(connection)
    run_statements(connection, ["SET LOCAL standard_conforming_strings = on"])
    outside = _Outside(rows)
    for number, statement in enumerate(statements, 1):
        if reason := outside.reached_by(statement):
            raise _not_built(number, reason)
    allowed, database = rows("SELECT has_database_privilege(current_database(), 'CREATE'), current_database()")[0]
    if not allowed:
        raise MigrationError(f"The comparison needs the CREATE privilege on the database {database}: it builds the "
                             "baseline in a schema of its own and rolls it back")
    _look_only_in(connection, schema)
    found = _read_postgres(rows)
    missing_rows, warnings = _missing_rows(rows, found), _sequences_behind(rows)

    workspace = f"flowgate_compare_{uuid.uuid4().hex[:12]}"
    run_statements(connection, [f"CREATE SCHEMA {workspace}"])
    _look_only_in(connection, workspace)
    for number, statement in enumerate(statements, 1):
        try:
            run_statements(connection, [statement])
        except SQLAlchemyError as error:
            raise _not_built(number, driver_message(error)) from error
    _look_only_in(connection, workspace)
    expected = _read_postgres(rows)
    differences = _without_other_spellings(connection, structure_differences(expected, found), expected, workspace,
                                           outside)
    return differences + _of_baseline(missing_rows, expected), warnings


class _Outside:
    """What a statement must not reach: a rollback does not bring back the value of a sequence.

    With only the workspace in the search_path a plain name stays inside it. So a statement may only build, name no
    other schema, and call no function that acts on anything else.
    """

    def __init__(self, rows: Rows) -> None:
        found = rows(_OUTSIDE)
        self._schemas = {schema for schema, _function in found if schema}
        self._acting = {function for _schema, function in found if function} - _HARMLESS

    def reached_by(self, statement: str) -> str:
        """Why ``statement`` must not run, or an empty text."""
        tokens = []   # the name, if it is one, and the text
        for match in _POSTGRES_TOKEN.finditer(statement):
            kind, text = match.lastgroup, match.group()
            if kind == "escaped":
                return "it has Unicode escapes"
            if kind == "quoted":
                tokens.append((text[1:-1].replace('""', '"'), text))
            elif kind != "skip":
                tokens.append((text.lower() if kind == "word" else "", text))
        return self._not_building(tokens) or self._leaving(tokens)

    @staticmethod
    def _not_building(tokens: Sequence[tuple[str, str]]) -> str:
        parts: list[list[str]] = [[]]
        for name, text in tokens:
            if text == ";":
                parts.append([])
            else:
                parts[-1].append(name or text)
        for part in filter(None, parts):
            if part[0] in _TRANSACTION_WORDS:
                return "it controls the transaction"
            if not _BUILDING.match(" ".join(part[:4])) or ("set", "schema") in zip(part, part[1:]):
                return "it is not a statement that builds a baseline"
        return ""

    def _leaving(self, tokens: Sequence[tuple[str, str]]) -> str:
        for position, (name, _text) in enumerate(tokens):
            after = [text for _name, text in tokens[position + 1:position + 6]]
            if name in self._schemas and after[:1] == ["."]:
                return f"it names the schema {name}"
            if name not in self._acting or after[:1] != ["("]:
                continue
            if name not in ("nextval", "setval"):
                return f"it calls {name}()"
            sequence = _SEQUENCE_NAME.fullmatch("".join(after[1:2]))
            if sequence and sequence[3]:
                return f"it names the schema {sequence[1] or sequence[2]}"
            behind = after[4:] if [text.lower() for text in after[2:4]] == ["::", "regclass"] else after[2:]
            if not sequence or behind[:1] not in ([")"], [","]):
                return f"it calls {name}() without the plain name of a sequence"
        return ""


def _look_only_in(connection: Connection, schema: str) -> None:
    run_statements(connection, [f"SET LOCAL search_path TO {_quoted(schema)}"])


def _read_postgres(rows: Rows) -> Structure:
    collected = _Collected()
    for query in _POSTGRES_QUERIES:
        for kind, name, table, definition in rows(query):
            collected.add(kind, name, table, definition)
    return collected.structure()


def _sequences_behind(rows: Rows) -> list[str]:
    warnings = []
    for sequence, table, column, increment in rows(_OWNED_SEQUENCES):
        highest_number = f"SELECT max({_quoted(column)}) FROM {_quoted(table)}"
        last, used, highest = rows(f"SELECT last_value, is_called, ({highest_number}) FROM {_quoted(sequence)}")[0]
        if increment > 0 and isinstance(highest, int) and highest >= last + (increment if used else 0):
            warnings.append(f"sequence {sequence} is behind the highest number in {table}.{column}")
    return sorted(warnings)


def _without_other_spellings(connection: Connection, differences: Sequence[Difference], expected: Structure,
                             workspace: str, outside: _Outside) -> list[Difference]:
    """Leave out what differs only in how PostgreSQL writes it down.

    ``status IN ('a', 'b')`` on a varchar column is shown in another form once its dump was restored. Parsing both
    sides again brings them to the same form.
    """
    unsure = [difference for difference in differences
              if difference.problem is Problem.DIFFERENT and difference.kind in (COLUMN, CHECK, VIEW, INDEX)]
    if not unsure:
        return list(differences)
    wanted, actual = (_parsed_again(connection, {(one.kind, one.name): getattr(one, side) for one in unsure},
                                    expected.tables, workspace, outside) for side in ("expected", "found"))
    same = {key for key in wanted if wanted[key] == actual.get(key)}
    return [difference for difference in differences if (difference.kind, difference.name) not in same]


def _parsed_again(connection: Connection, definitions: Mapping[Key, str], tables: Mapping[Key, str],
                  workspace: str, outside: _Outside) -> dict[Key, str]:
    """How PostgreSQL shows ``definitions`` after creating them anew beside the baseline; refused ones are left out."""
    created: dict[Key, Key] = {}
    beside = connection.begin_nested()
    for number, (key, text) in enumerate(definitions.items()):
        kind, table, name = key[0], tables[key], f"{workspace}_{number}"
        statement = {COLUMN: f"ALTER TABLE {_quoted(table)} ADD COLUMN {name} {text}",
                     CHECK: f"ALTER TABLE {_quoted(table)} ADD CONSTRAINT {name} {text}",
                     VIEW: f"CREATE VIEW {name} AS {text}",
                     INDEX: text.replace(" INDEX ON ", f" INDEX {name} ON ", 1)}[kind]
        if outside.reached_by(statement):   # a new column calls its default for each row of the baseline
            continue
        try:
            with connection.begin_nested():
                run_statements(connection, [statement])
        except SQLAlchemyError:
            continue
        created[key] = (kind, f"{table}.{name}" if kind in (COLUMN, CHECK) else name)
    shown = _read_postgres(_rows_of(connection)).definitions
    beside.rollback()
    return {key: shown[new] for key, new in created.items()}


# ── SQLite ───────────────────────────────────────────────────────────────────

_TOKEN = re.compile(r"""
    (?P<skip>\s+|--[^\n]*|/\*.*?(?:\*/|\Z))
  | (?P<text>[xX]?'(?:[^']|'')*')
  | (?P<quoted>"(?:[^"]|"")*"|`(?:[^`]|``)*`|\[[^\]]*\])
  | (?P<word>[^\W\d][\w$]*|\d[\w.]*)
  | (?P<sign><>|!=|<=|>=|==|\|\||<<|>>|->>|->|.)
""", re.X | re.S)
_CLAUSE_WORDS = {"constraint", "primary", "not", "null", "unique", "check", "default", "collate", "references",
                 "generated", "as", "foreign"}
_KEY_TRAITS = re.compile(r" (?=on (?:delete|update) |match |not deferrable|(?<!not )deferrable)")
_KEY_DEFAULTS = {"", "on delete no action", "on update no action", "not deferrable"}


def _compare_sqlite(connection: Connection, statements: Sequence[str]) -> tuple[list[Difference], list[str]]:
    rows = _rows_of(connection)
    found = _read_sqlite(rows)
    with closing(sqlite3.connect(":memory:", isolation_level=None)) as memory:
        memory.setlimit(sqlite3.SQLITE_LIMIT_ATTACHED, 0)   # no statement can open the file of the database
        for number, statement in enumerate(statements, 1):
            try:
                memory.execute(statement)
            except sqlite3.Error as error:
                raise _not_built(number, driver_message(error)) from error
        expected = _read_sqlite(lambda sql: memory.execute(sql).fetchall())
    return structure_differences(expected, found) + _of_baseline(_missing_rows(rows, found), expected), []


def _read_sqlite(rows: Rows) -> Structure:
    """SQLite keeps the text of each statement and has no catalog of checks, so the text is taken apart.

    Names are lower case, as SQLite does not tell them apart by case.
    """
    objects = rows("SELECT type, name, tbl_name, sql FROM sqlite_master "
                   "WHERE sql IS NOT NULL AND substr(name, 1, 7) <> 'sqlite_'")
    columns = {name: [row[1].lower() for row in rows(f"PRAGMA table_xinfo({_quoted(name)})")]
               for kind, name, _table, _sql in objects if kind == TABLE}
    names = {name.lower() for _kind, name, _table, _sql in objects}.union(*columns.values())
    collected = _Collected()
    for kind, name, table, sql in objects:
        tokens = _tokens(sql, names)
        if kind == TABLE and tokens[1] == TABLE:
            _add_sqlite_table(collected, name.lower(), tokens, columns[name])
        else:
            collected.add(kind, name.lower(), "" if kind == VIEW else table.lower(), _text(tokens))
    return collected.structure()


def _tokens(sql: str, names: Collection[str]) -> list[str]:
    """The tokens without comments; outside of strings in lower case, and without quotes that change nothing."""
    tokens = []
    for match in _TOKEN.finditer(sql):
        text = match.group()
        if match.lastgroup == "skip":
            continue
        if match.lastgroup == "quoted":
            name = text[1:-1].replace(text[-1] * 2, text[-1])
            if text[0] == '"' and name.lower() not in names:
                text = _quoted(name)   # SQLite takes an unknown name in double quotes for a string
            else:
                plain = re.fullmatch(r"[^\W\d][\w$]*", name) and name.lower() not in _CLAUSE_WORDS
                text = name.lower() if plain else _quoted(name.lower())
        elif match.lastgroup != "text":
            text = text.lower()
        tokens.append(text)
    return tokens


def _text(tokens: Sequence[str]) -> str:
    text, before = "", "("
    for token in tokens:
        text += token if before in ("(", ".") or token in (")", ",", ".") else f" {token}"
        before = token
    return text


def _in_parentheses(tokens: Sequence[str]) -> tuple[list[list[str]], list[str]]:
    """``tokens`` start with a parenthesis: what the commas in it separate, and what follows it."""
    items: list[list[str]] = [[]]
    depth = 0
    for position, token in enumerate(tokens):
        depth += (token == "(") - (token == ")")
        if depth == 0:
            return items, list(tokens[position + 1:])
        if depth == 1 and token == ",":
            items.append([])
        elif position:
            items[-1].append(token)
    raise UnreadableDatabase("A CREATE TABLE statement of the database is cut off")


def _clauses(tokens: Sequence[str]) -> list[list[str]]:
    """The type of a column, which may be empty, and then each constraint."""
    parts: list[list[str]] = [[]]
    depth = 0
    for position, token in enumerate(tokens):
        before, after = tokens[position - 1] if position else "", tokens[position + 1:position + 2]
        if (depth == 0 and token in _CLAUSE_WORDS and before not in ("not", "set", "default", "constraint", "always")
                and not (token == "not" and after == ["deferrable"])
                and not (token == "references" and parts[-1][:1] == ["foreign"])):
            parts.append([])
        depth += (token == "(") - (token == ")")
        parts[-1].append(token)
    return parts


def _add_sqlite_table(collected: _Collected, table: str, tokens: Sequence[str], columns: Sequence[str]) -> None:
    items, options = _in_parentheses(tokens[tokens.index("("):])
    collected.add(TABLE, table, table, ", ".join(sorted(_text(options).split(", "))))
    seen = []
    for item in items:
        column = ""
        if item[0] not in _CLAUSE_WORDS:
            column = item.pop(0)
            seen.append(column.strip('"').replace('""', '"'))
        kept, *constraints = _clauses(item)
        traits = []
        for clause in constraints:
            word = clause[0]
            if word == "primary":
                names, rest = _column_list(clause[2:], column)
                collected.add(PRIMARY_KEY, table, table, f"{names} {_text(rest)}".rstrip())
            elif word == "unique":
                names, rest = _column_list(clause[1:], column)
                collected.add(UNIQUE, f"{table}{names}", table, _text(rest))
            elif word == "check":
                collected.add(CHECK, f"{table}: {_text(clause[1:])}", table, "")
            elif word in ("references", "foreign"):
                names, rest = _column_list(clause[2:], column) if word == "foreign" else (f"({column})", clause)
                collected.add(FOREIGN_KEY, f"{table}{names}", table, _foreign_key(rest))
            elif word != "constraint" and clause != ["null"]:
                traits.append(_text(clause[2:] if word == "generated" else clause))
        if column:
            collected.add(COLUMN, f"{table}.{seen[-1]}", table, " ".join(filter(None, [_text(kept), *sorted(traits)])))
    if sorted(seen) != sorted(columns):
        raise UnreadableDatabase(f"The definition of the table {table} cannot be taken apart")


def _column_list(tokens: Sequence[str], column: str) -> tuple[str, list[str]]:
    if tokens[:1] != ["("]:
        return f"({column})", list(tokens)
    items, rest = _in_parentheses(tokens)
    return f"({', '.join(_text(item) for item in items)})", rest


def _foreign_key(tokens: Sequence[str]) -> str:
    parent, *traits = _KEY_TRAITS.split(_text(tokens))
    return " ".join([parent, *sorted(set(traits) - _KEY_DEFAULTS)])
