"""Rules of the database revisions: checked on the real folder and shown on temporary ones.

A revision is a data file: its ids, ``rollback`` and three lists of statements, which ``upgrade()`` hands to the
driver. ``code_ok`` says that the previous release still works on the changed database, so a revision may carry it
only when every statement is of a form known to be harmless.
"""
import ast
import re
import shutil

import pytest

from db_migration.engine import create_migration_engine
from db_migration.errors import RevisionFolderError
from db_migration.revisions import SCRIPT_LOCATION, read_revisions
from db_migration.runner import run_revisions
from db_migration.target import Target
from testkit.seed import migrations as migration_seed
from tools import new_db_revision

BASELINE = "baseline"
KINDS = ("sqlite", "mysql", "postgres")
FIELDS = {"revision", "down_revision", "rollback", *KINDS}
UNREADABLE = object()
VERSION = re.compile(r"[0-9]{4}(0[1-9]|1[0-2])(0[1-9]|[12][0-9]|3[01])_([01][0-9]|2[0-3])[0-5][0-9]_[0-9a-z]{4}")
VERSION_COLUMN = 32
CODE = ast.dump(ast.parse('''
from alembic import op

from db_migration.statements import run_statements


def upgrade() -> None:
    connection = op.get_bind()
    statements = {"sqlite": sqlite, "mysql": mysql, "mariadb": mysql, "postgresql": postgres}
    run_statements(connection, statements[connection.dialect.name])
'''))
FORBIDDEN_NAMES = {"autocommit_block", "executescript", "downgrade"}
FORBIDDEN_IMPORTS = {"flowgate", "config"}

# MySQL runs what is in /*! */ and /*M! */, so those are not comments.
_QUOTED = r"""--[^\n]*|/\*(?!M?!).*?\*/|(\$\w*\$).*?\1|"[^"]*"|`[^`]*`|"""
PLAIN = re.compile(_QUOTED + r"'(?:[^']|'')*'", re.S)
WITH_ESCAPES = re.compile(_QUOTED + r"'(?:[^'\\]|\\.|'')*'", re.S)
TRANSACTION = re.compile(r"""(?:^|; )(?:BEGIN|START TRANSACTION|ROLLBACK|ABORT)\b|^END\b"""
                         r"""|(?<!["`\w])(?<!\bON )COMMIT\b(?!["`])""", re.I)

NAME = r'(?:\w+|"\w+"|`\w+`)'
VALUE = r"(?:''(?:::\w+)?|[-+]?\d+(?:\.\d+)?|TRUE|FALSE|CURRENT_TIMESTAMP(?: \( \d* ?\))?|NOW \( \))"
TYPE = (r"(?:TEXT|(?:TINY|MEDIUM|LONG)TEXT|(?:VAR)?CHAR|CHARACTER VARYING|(?:TINY|SMALL|MEDIUM|BIG)?INT|INTEGER|BOOLEAN"
        r"|REAL|FLOAT|DOUBLE(?: PRECISION)?|NUMERIC|DECIMAL|DATE|DATETIME|TIME|TIMESTAMP|TIMESTAMPTZ|JSONB?|UUID"
        r"|BYTEA|(?:TINY|MEDIUM|LONG)?BLOB)(?: \( \d+(?: , \d+)? \))?(?: UNSIGNED)?(?: WITH(?:OUT)? TIME ZONE)?")
OPTION = rf"(?:NOT NULL|NULL|DEFAULT (?:NULL|{VALUE})|COLLATE {NAME}|CHARACTER SET \w+|COMMENT ''|AFTER {NAME}|FIRST)"
NEW_COLUMN = re.compile(rf"(?:COLUMN )?(?:IF NOT EXISTS )?{NAME} {TYPE}((?: {OPTION})*)", re.I)
ALTER_TABLE = re.compile(rf"ALTER TABLE (?:IF EXISTS )?{NAME} ADD (.+)", re.I)
INDEXED = rf"{NAME}(?: \( \d+ \))?(?: ASC| DESC)?(?: NULLS FIRST| NULLS LAST)?"
CREATE_INDEX = re.compile(rf"CREATE (UNIQUE )?INDEX (?:IF NOT EXISTS )?{NAME} ON ({NAME}) (?:USING (?:BTREE|HASH) )?"
                          rf"\( {INDEXED}(?: , {INDEXED})* \)(?: WHERE (.+))?", re.I)
CONDITION = re.compile(rf"{NAME}|''|\d+(?:\.\d+)?|[<>=!]+|[(),]")
BEFORE_BRACKET = {"WHERE", "AND", "OR", "NOT", "IN", "("}
CREATE_TABLE = re.compile(rf"CREATE TABLE (IF NOT EXISTS )?({NAME}) (\( .+)", re.I)
TABLE_OPTIONS = re.compile(r"(?: (?:,|STRICT|WITHOUT ROWID|COMMENT(?: =)? ''"
                           r"|(?:DEFAULT )?(?:ENGINE|CHARSET|CHARACTER SET|COLLATE)(?: =)? \w+))*", re.I)


def tokens(statement: str, quoted: "re.Pattern[str]" = PLAIN) -> str:
    """The statement with one space between its parts, without comments and without what is in its strings."""
    def shorten(match):
        text = match[0]
        if text[0] in "-/'$":
            return {"'": "''", "$": " '' "}.get(text[0], " ")
        return text if re.fullmatch(r"\w+", text[1:-1]) else '"?"'

    return " ".join(re.sub(r"[<>=!]+|[(),;]", r" \g<0> ", quoted.sub(shorten, statement)).split())


def controls_transaction(statement: str) -> bool:
    return any(TRANSACTION.search(tokens(statement, quoted)) for quoted in (PLAIN, WITH_ESCAPES))


def table_key(name: str) -> str:
    return name.lower() if name[0] not in '"`' else name[1:-1]


def is_plain_condition(condition: str) -> bool:
    parts = ["WHERE", *condition.split()]
    return all(CONDITION.fullmatch(part) for part in parts) and all(
        before.upper() in BEFORE_BRACKET for before, part in zip(parts, parts[1:]) if part == "(")


def ends_after_its_brackets(definition: str) -> bool:
    """Whether only harmless table options follow the bracket that closes the first one."""
    depth, parts = 0, definition.split()
    for position, part in enumerate(parts):
        depth += (part == "(") - (part == ")")
        if depth == 0:
            return bool(TABLE_OPTIONS.fullmatch("".join(f" {rest}" for rest in parts[position + 1:])))
    return False


def is_harmless(statement: str, new_tables: set) -> bool:
    """A new table, a column the previous release need not fill, or an index that refuses no row.

    ``new_tables`` collects the tables made so far; a unique index is harmless on those only. Any other form counts
    as harmful, also when it only cannot be judged.
    """
    if re.search(r"[\\$]|/\*M?!", statement):
        return False
    text = re.sub(r"(?: ;)+$", "", tokens(statement))
    if match := CREATE_TABLE.fullmatch(text):
        if not match[1]:   # with IF NOT EXISTS it may be a table that was there before
            new_tables.add(table_key(match[2]))
        return ends_after_its_brackets(match[3])
    if match := CREATE_INDEX.fullmatch(text):
        return (not match[1] or table_key(match[2]) in new_tables) and (not match[3] or is_plain_condition(match[3]))
    if match := ALTER_TABLE.fullmatch(text):
        columns = [NEW_COLUMN.fullmatch(column) for column in re.split(" , ADD ", match[1], flags=re.I)]
        return all(column and ("NOT NULL" not in column[1].upper() or re.search(r"DEFAULT (?!NULL)", column[1], re.I))
                   for column in columns)
    return False


def assigned_literals(tree: ast.Module) -> dict:
    found = {}
    for node in tree.body:
        if isinstance(node, ast.Assign):
            try:
                value = ast.literal_eval(node.value)
            except (ValueError, TypeError):
                value = UNREADABLE
            for target in node.targets:
                name = getattr(target, "id", ast.unparse(target))
                found[name] = UNREADABLE if name in found else value
    return found


def forbidden_code(tree: ast.Module) -> set:
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            modules = [node.module or ""] if isinstance(node, ast.ImportFrom) else [alias.name for alias in node.names]
            found |= {f"import of {name}" for name in modules if name.split(".")[0] in FORBIDDEN_IMPORTS}
        names = {getattr(node, field, None) for field in ("id", "attr", "name", "value")}
        found |= {name for name in FORBIDDEN_NAMES if name in names}
    return found


def is_statement_list(value) -> bool:
    return isinstance(value, list) and all(isinstance(item, str) and item.strip() for item in value)


def revision_problems(tree: ast.Module) -> list:
    values = assigned_literals(tree)
    revision, after, rollback = (values.get(name) for name in ("revision", "down_revision", "rollback"))
    lists = {kind: values[kind] for kind in KINDS if is_statement_list(values.get(kind))}
    problems = [f"forbidden: {name}" for name in sorted(forbidden_code(tree))]
    if isinstance(revision, str) and len(revision) > VERSION_COLUMN:
        problems.append(f"the version number is longer than {VERSION_COLUMN} characters")
    if rollback not in ("code_ok", "restore"):
        problems.append("rollback is neither code_ok nor restore")
    if revision == BASELINE:
        constants = [node.value for node in ast.walk(tree) if isinstance(node, ast.Constant)]
        texts = [value for value in constants if isinstance(value, str)]
    else:
        texts = [statement for statements in lists.values() for statement in statements]
        code = [node for node in tree.body if not isinstance(node, ast.Assign)]
        if ast.get_docstring(tree) is not None:
            code = code[1:]
        if not VERSION.fullmatch(str(revision)):
            problems.append("the version number is not <yyyymmdd>_<hhmm>_<4 characters>")
        problems += [f"{kind} is not a literal list of statements" for kind in KINDS if kind not in lists]
        if set(values) != FIELDS or ast.dump(ast.Module(code, [])) != CODE:
            problems.append("there is other code than in script.py.mako")
        if isinstance(after, tuple):
            if len(set(after)) != 2 or len(after) != 2:
                problems.append("a merge has two earlier versions")
            if texts:
                problems.append("a merge has no statements")
        elif not isinstance(after, str):
            problems.append("down_revision is not an earlier version")
    problems += [f"forbidden: transaction control in {text[:60]!r}" for text in texts if controls_transaction(text)]
    if rollback == "code_ok":
        if len(lists) < len(KINDS):
            problems.append("code_ok, but the statements cannot be judged")
        for kind, statements in lists.items():
            new_tables = set()
            problems += [f"code_ok, but not known to be harmless ({kind}): {statement[:60]!r}"
                         for statement in statements if not is_harmless(statement, new_tables)]
    return problems


def folder_problems(folder) -> list:
    problems, seen = [], {}
    for path in sorted((folder / "versions").glob("*.py")):
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except SyntaxError:   # read_revisions reports it
            continue
        problems += [f"{path.name}: {problem}" for problem in revision_problems(tree)]
        revision = assigned_literals(tree).get("revision")
        if isinstance(revision, str) and revision in seen:
            problems.append(f"{path.name}: the version number of {seen[revision]}")
        seen[str(revision)] = path.name
    try:
        heads = read_revisions(folder).heads
    except RevisionFolderError as error:
        return [*problems, str(error)]
    return problems if len(heads) == 1 else [*problems, f"{len(heads)} heads: {', '.join(heads)}"]


def test_revisions_follow_the_rules():
    assert folder_problems(SCRIPT_LOCATION) == []


@pytest.fixture
def folder(tmp_path):
    copy = tmp_path / "alembic"
    shutil.copytree(SCRIPT_LOCATION / "baseline", copy / "baseline")
    (copy / "versions").mkdir()
    for name in ("env.py", "script.py.mako", f"versions/{BASELINE}.py"):
        shutil.copyfile(SCRIPT_LOCATION / name, copy / name)
    return copy


def edit(path, old, new):
    text = path.read_text(encoding="utf-8")
    assert text.count(old) == 1
    path.write_text(text.replace(old, new), encoding="utf-8")


def revision_with(folder, *statements, kind="postgres", rollback="restore"):
    path = new_db_revision.create_revision("change", folder)
    edit(path, f"\n{kind} = []", f"\n{kind} = {list(statements)!r}")
    edit(path, 'rollback = "restore"', f'rollback = "{rollback}"')
    return path


def branches(folder, *names) -> set:
    paths = [new_db_revision.create_revision(name, folder) for name in names]
    for path in paths:
        text = path.read_text(encoding="utf-8")
        path.write_text(re.sub(r"(?m)^down_revision = .*$", f"down_revision = {BASELINE!r}", text), encoding="utf-8")
    return {path.name[:18] for path in paths}


def apply(folder, scratch) -> list:
    engine = create_migration_engine(Target("sqlite", path=str(scratch.path)))
    return [step.revision for step in run_revisions(engine, read_revisions(folder).heads[0], folder)]


def test_new_revision_passes_and_is_applied(folder, tmp_path):
    assert new_db_revision.main(["add_user_note"], folder) == 0
    [first] = (folder / "versions").glob("*_add_user_note.py")

    assert re.fullmatch(r"\d{8}_\d{4}_\w{4}_add_user_note\.py", first.name)
    assert folder_problems(folder) == []
    with migration_seed.open_scratch("sqlite", tmp_path) as scratch:
        assert apply(folder, scratch) == [BASELINE, first.name[:18]]
        second = revision_with(folder, "CREATE TABLE user_note (id INTEGER)", kind="sqlite", rollback="code_ok")
        assert folder_problems(folder) == []
        assert apply(folder, scratch) == [second.name[:18]]
        assert "user_note" in scratch.schema()["tables"]


@pytest.mark.parametrize("names", [("one", "two"), ("one", "two", "three")])
def test_merge_joins_two_heads_and_is_applied(folder, tmp_path, names):
    joined = branches(folder, *names)
    assert [problem for problem in folder_problems(folder) if problem.startswith(f"{len(names)} heads: ")]

    for _ in names[1:]:
        assert new_db_revision.main(["--merge"], folder) == 0
    merges = {path.name[:18] for path in (folder / "versions").glob("*_merge.py")}

    assert folder_problems(folder) == []
    with migration_seed.open_scratch("sqlite", tmp_path) as scratch:
        applied = apply(folder, scratch)
    assert applied[0] == BASELINE and sorted(applied[1:]) == sorted(joined | merges)


@pytest.mark.parametrize("heads, arguments, reason", [
    (1, ["--merge"], "only one head"), (2, ["add_note"], "2 heads"),
    (1, ["Add-Note"], "not a name"), (1, ["note\u00e9"], "not a name"), (1, ["a" * 81], "not a name")])
def test_tool_says_why_it_stops_and_writes_nothing(folder, capsys, heads, arguments, reason):
    branches(folder, *("one", "two")[:heads])
    before = sorted((folder / "versions").glob("*.py"))

    assert new_db_revision.main(arguments, folder) == 1

    assert reason in capsys.readouterr().err
    assert sorted((folder / "versions").glob("*.py")) == before


CALL = "    run_statements(connection, statements["


@pytest.mark.parametrize("old, new, problem", [
    ('rollback = "restore"\n', "", "rollback is neither"),
    ('rollback = "restore"', 'rollback = "maybe"', "rollback is neither"),
    ('rollback = "restore"', "rollback = (", "cannot be read"),
    ("\nmysql = []", "", "mysql is not a literal list"),
    ("\nmysql = []", "\nmysql = 'DROP TABLE a'", "mysql is not a literal list"),
    ("\nmysql = []", "\nmysql = ['DROP TABLE a'] * 2", "mysql is not a literal list"),
    ("\nmysql = []", "\nmysql = []\nmysql = ['DROP TABLE a']", "mysql is not a literal list"),
    ("\nmysql = []", "\nmysql = []\nmysql.append('DROP TABLE a')", "other code"),
    (CALL, "    op.drop_table('a')\n" + CALL, "other code"),
    (CALL, "    with op.get_context().autocommit_block():\n    " + CALL, "forbidden: autocommit_block"),
    (CALL, "    connection.connection.executescript('')\n" + CALL, "forbidden: executescript"),
    (CALL, "    from flowgate.infra import db\n" + CALL, "forbidden: import of flowgate.infra"),
    (CALL, "    import config\n" + CALL, "forbidden: import of config"),
    ("\n\ndef upgrade", "\n\ndef downgrade():\n    pass\n\n\ndef upgrade", "forbidden: downgrade"),
    ("down_revision = 'baseline'", "down_revision = None", "2 heads"),
    ("down_revision = 'baseline'", "down_revision = ('baseline',)", "two earlier versions"),
    ("down_revision = 'baseline'", "down_revision = 'gone'", "cannot be read")])
def test_broken_rule_is_reported(folder, old, new, problem):
    edit(new_db_revision.create_revision("change", folder), old, new)

    assert [found for found in folder_problems(folder) if problem in found]


@pytest.mark.parametrize("version, problem", [
    ("add_note", "is not <yyyymmdd>"), ("20271301_0930_a1b2", "is not <yyyymmdd>"),
    ("20270105_0930_a1b2" + "x" * 15, "longer than 32")])
def test_wrong_version_number_is_reported(folder, version, problem):
    path = new_db_revision.create_revision("change", folder)
    edit(path, path.name[:18], version)

    assert [found for found in folder_problems(folder) if problem in found]


def test_merge_with_statements_is_reported(folder):
    branches(folder, "one", "two")
    edit(new_db_revision.merge_heads(folder), "\nsqlite = []", "\nsqlite = ['DROP TABLE a']")

    assert [problem.split(": ")[1] for problem in folder_problems(folder)] == ["a merge has no statements"]


def test_exception_for_the_baseline_covers_nothing_else(folder):
    path = folder / "versions" / f"{BASELINE}.py"
    edit(path, 'rollback = "restore"', 'rollback = "code_ok"')
    edit(path, '"DROP TABLE IF EXISTS migrations"', '"COMMIT"')
    shutil.copyfile(path, path.with_name("other.py"))

    found = "\n".join(folder_problems(folder))

    for problem in ("cannot be judged", "transaction control in 'COMMIT'", "the version number of baseline.py"):
        assert problem in found


@pytest.mark.parametrize("statement, forbidden", [
    ("BEGIN", True), ("commit;", True), ("/* a */ START TRANSACTION", True), ("END", True),
    ("CREATE TABLE a (b TEXT DEFAULT 'it''s'); COMMIT", True), ("SELECT 'a\\'b'; COMMIT", True),
    ("/*! COMMIT */", True),
    ("CREATE TRIGGER t AFTER DELETE ON a BEGIN DELETE FROM b; END", False),
    ("CREATE FUNCTION f() RETURNS trigger AS $$ BEGIN RETURN NEW; END $$ LANGUAGE plpgsql", False),
    ("CREATE TEMP TABLE a (commit_sha TEXT, \"commit\" TEXT DEFAULT '; COMMIT') ON COMMIT DROP -- COMMIT", False)])
def test_transaction_control_is_found_in_the_statements(folder, statement, forbidden):
    revision_with(folder, statement)

    assert ["transaction control" in problem for problem in folder_problems(folder)] == [True] * forbidden


@pytest.mark.parametrize("statements", [
    ["CREATE TABLE note (id INTEGER PRIMARY KEY, kind TEXT NOT NULL CHECK (kind IN ('a', 'b')),"
     " owner TEXT REFERENCES users(user_id)) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;",
     'CREATE UNIQUE INDEX ux_note ON "note" (owner, kind)'],
    ["ALTER TABLE users ADD COLUMN note VARCHAR(80) NULL, ADD COLUMN rate NUMERIC(10, 2)"],
    ["ALTER TABLE users ADD note TEXT NOT NULL DEFAULT 'UNIQUE, CHECK' -- DROP TABLE users"],
    ["CREATE INDEX IF NOT EXISTS ix ON users (note, created_at DESC) WHERE note IS NOT NULL AND (state = 'a')"]])
@pytest.mark.parametrize("kind", KINDS)
def test_harmless_statements_may_be_code_ok(folder, kind, statements):
    revision_with(folder, *statements, kind=kind, rollback="code_ok")

    assert folder_problems(folder) == []


@pytest.mark.parametrize("statements", [
    ["ALTER TABLE users ADD COLUMN age INTEGER NOT NULL"],
    ["ALTER TABLE users ADD COLUMN age INTEGER DEFAULT NULL NOT NULL"],
    ["ALTER TABLE users ADD COLUMN note TEXT, ADD COLUMN age INTEGER NOT NULL"],
    ["ALTER TABLE users ADD COLUMN age INTEGER NULL CHECK (age > 0)"],
    ["ALTER TABLE users ADD CONSTRAINT age_check CHECK (age > 0)"],
    ["ALTER TABLE users ADD COLUMN mail TEXT UNIQUE"],
    ["ALTER TABLE users ADD COLUMN boss TEXT REFERENCES users(user_id)"],
    ["ALTER TABLE users ADD COLUMN age positive_number"],
    ["ALTER TABLE users ADD COLUMN age INTEGER DEFAULT next_age()"],
    ["ALTER TABLE users RENAME COLUMN name TO full_name"],
    ["CREATE UNIQUE INDEX ux ON users (name)"],
    ["CREATE TABLE IF NOT EXISTS users (name TEXT)", "CREATE UNIQUE INDEX ux ON users (name)"],
    ['CREATE TABLE "Users" (name TEXT)', "CREATE UNIQUE INDEX ux ON users (name)"],
    ["CREATE INDEX ix ON users ((1 / age))"], ["CREATE INDEX ix ON users (age) WHERE risky(age)"],
    ["CREATE TABLE note (id INTEGER) INHERITS (users)"], ["CREATE TABLE note (id INTEGER); DROP TABLE users"],
    ["CREATE TABLE note (id INTEGER) /*! ; DROP TABLE users */"],
    ["UPDATE users SET name = ''"], ["DELETE FROM users"], ["REPLACE INTO users VALUES (1)"],
    ["DROP TABLE users"], ["SELECT remove_users()"]])
def test_code_ok_is_refused_unless_every_statement_is_harmless(folder, statements):
    path = revision_with(folder, *statements, rollback="code_ok")
    assert [problem for problem in folder_problems(folder) if "not known to be harmless (postgres)" in problem]

    edit(path, 'rollback = "code_ok"', 'rollback = "restore"')
    assert folder_problems(folder) == []
