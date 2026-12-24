"""SQLAlchemy Core statements of ``server/flowgate`` keep to the shapes ``testkit.core_writes`` reads.

``test_table_writers.py`` checks who writes which table from the text of the statements, so a write that cannot be
read must fail here instead of passing there unseen. The allowed shapes are listed and everything else fails:

* ``import sqlalchemy as sa`` and ``from flowgate.infra.db import tables`` at the top of the file, under those names;
* ``sa.<name>`` with a name of ``SA_NAMES``; ``sa.insert``, ``sa.update`` and ``sa.delete`` only called in place on
  ``tables.<table>``;
* ``tables.<table>`` only as an argument of an ``sa`` function or a join, or in front of ``.c``;
* a write to a table of ``GUARDED`` is an argument of the call that runs it, with columns and conditions spelled out.
"""
import ast
from pathlib import PurePosixPath

import pytest

from testkit import core_writes
from testkit.core_writes import VERBS, member_of

DB = "flowgate/infra/db/"
DEFINITIONS = DB + "tables.py"
BASE_FILES = {DB + "sqlalchemy_db.py", DB + "core_sql.py", DEFINITIONS}
SQLALCHEMY, TABLES, CORE_SQL = "sqlalchemy", "flowgate.infra.db.tables", "flowgate.infra.db.core_sql"
SA_NAMES = {*VERBS, "select", "func", "case", "and_", "or_", "not_", "exists", "null", "distinct", "union", "union_all"}
JOINS = {"join", "outerjoin", "select_from"}
WAYS_BACK = {"table", "froms", "get_final_froms", "columns_clause_froms"}
COMPUTED = {"getattr", "setattr", "vars", "globals", "locals", "__dict__"}
GUARDED = {"tokens", "graph_run_token_map", "graph_node_role_slots", "graph_node_role_init", "graph_stage_assignments",
           "ai_role_invocations", "user_ai_role_defaults"}


def within(name: str, package: str) -> bool:
    return name == package or name.startswith(package + ".")


def package_of(path: str) -> str:
    return ".".join(PurePosixPath(path).parent.parts)


def imported(node: "ast.Import | ast.ImportFrom", path: str) -> list[tuple]:
    """``(full name, imported name or None, new name or None)`` per alias, relative imports resolved."""
    if isinstance(node, ast.Import):
        return [(alias.name, None, alias.asname) for alias in node.names]
    package = package_of(path).split(".")
    base = package[:len(package) - node.level + 1] if node.level else []
    module = ".".join([*base, *([node.module] if node.module else [])])
    return [(f"{module}.{alias.name}", alias.name, alias.asname) for alias in node.names]


class Shape:
    """The rules on one file; ``problems`` holds ``<path>:<line>: <rule>: <detail>``."""

    def __init__(self, path: str, tree: ast.Module, tables: set):
        self.path, self.tree, self.tables = path, tree, tables
        self.nodes = list(ast.walk(tree))
        self.parents = core_writes.parents_of(tree)
        self.base = path in BASE_FILES
        self.owners: set[str] = set()      # of "sa" and "tables", the names that mean the two modules here
        self.uses_core = False
        self.problems: list[str] = []
        self.check_imports()
        self.check_dynamic_code()
        for node in self.nodes:
            if isinstance(node, ast.Attribute) and node.attr in WAYS_BACK:
                self.add("way-back", node, f".{node.attr}")
        if self.uses_core:
            self.check_computed_names()
        if self.base:
            self.check_base_file()
        elif self.uses_core:
            self.check_module_use()
            self.check_guarded_writes()

    def add(self, rule: str, node, detail: str) -> None:
        self.problems.append(f"{self.path}:{getattr(node, 'lineno', 1)}: {rule}: {detail}")

    def called(self, node) -> "ast.Call | None":
        call = self.parents.get(id(node))
        return call if isinstance(call, ast.Call) and call.func is node else None

    def check_imports(self) -> None:
        for node in self.nodes:
            if isinstance(node, ast.Attribute) and node.attr in ("sa", "tables"):
                self.add("import", node, f".{node.attr} of another module")
            if not isinstance(node, (ast.Import, ast.ImportFrom)):
                continue
            at_top = node in self.tree.body
            for whole, name, new_name in imported(node, self.path):
                allowed = name not in ("sa", "tables")
                if within(whole, SQLALCHEMY):
                    self.uses_core = True
                    self.owners.add("sa")
                    allowed = self.base or (at_top and (whole, name, new_name) == (SQLALCHEMY, None, "sa"))
                elif within(whole, TABLES):
                    self.uses_core = True
                    self.owners.add("tables")
                    allowed = at_top and name == "tables" and new_name is None
                elif within(whole, CORE_SQL):
                    allowed = self.path == DB + "connection.py"
                if not allowed:
                    self.add("import", node, whole)
        loaded = {node.id for node in self.nodes if isinstance(node, ast.Name)} & {"sa", "tables"}
        if loaded and not self.base:
            bound = core_writes.bound_names(self.tree)
            for name in sorted(loaded):
                if bound[name] == 0 or (name in self.owners and bound[name] > 1):
                    self.add("import", None, f"{name} is bound {bound[name]} times")

    def check_module_use(self) -> None:
        for node in self.nodes:
            above = self.parents.get(id(node))
            if isinstance(node, ast.Name) and node.id in self.owners and isinstance(node.ctx, ast.Load):
                if not (isinstance(above, ast.Attribute) and isinstance(above.ctx, ast.Load)):
                    self.add("module-use", node, node.id)
            name, table = member_of(node, "sa"), member_of(node, "tables")
            if name and "sa" in self.owners:
                call = self.called(node)
                if name not in SA_NAMES:
                    self.add("name", node, f"sa.{name}")
                elif name in VERBS and not (call and call.args and member_of(call.args[0], "tables")):
                    self.add("write-call", node, f"sa.{name}")
            if table and "tables" in self.owners and not (table in self.tables and self.in_place(node, above)):
                self.add("table-place", node, f"tables.{table}")

    @staticmethod
    def in_place(node, above) -> bool:
        if isinstance(above, ast.Attribute):
            return above.attr == "c"
        return (isinstance(above, ast.Call) and node in above.args and isinstance(above.func, ast.Attribute)
                and (member_of(above.func, "sa") is not None or above.func.attr in JOINS))

    def check_computed_names(self) -> None:
        for node in self.nodes:
            name = node.id if isinstance(node, ast.Name) else getattr(node, "attr", None)
            if name in COMPUTED:
                self.add("computed-name", node, name)

    def check_dynamic_code(self) -> None:
        for node in self.nodes:
            name = node.id if isinstance(node, ast.Name) else getattr(node, "attr", None)
            if isinstance(node, ast.Name) and name in ("eval", "exec"):
                self.add("dynamic-code", node, name)
            elif name in ("import_module", "__import__"):
                call = self.called(node)
                if call is None or not self.is_known_import(call):
                    self.add("dynamic-code", node, ast.unparse(call or node))
            elif isinstance(node, ast.ImportFrom):
                for whole, _name, new_name in imported(node, self.path):
                    if whole == "importlib.import_module" and new_name:
                        self.add("dynamic-code", node, whole)

    def is_known_import(self, call: ast.Call) -> bool:
        """The start of the module name is in the source and cannot lead to one of the modules watched here."""
        argument, start, whole = (call.args[0] if call.args else None), "", True
        for piece in argument.values if isinstance(argument, ast.JoinedStr) else [argument]:
            if isinstance(piece, ast.Constant) and isinstance(piece.value, str):
                start += piece.value
            elif isinstance(piece, ast.FormattedValue) and getattr(piece.value, "id", "") == "__package__":
                start += package_of(self.path)
            else:
                whole = False
                break
        if not start or start.startswith("."):
            return False
        return not any(within(start, target) or (not whole and target.startswith(start))
                       for target in (SQLALCHEMY, TABLES, CORE_SQL))

    def check_base_file(self) -> None:
        for node in self.nodes:
            names = [alias.name for alias in node.names] if isinstance(node, ast.ImportFrom) else [
                getattr(node, "id", None), getattr(node, "attr", None)]
            if set(names) & set(VERBS):
                self.add("write-call", node, "write function in a base file")

    def check_guarded_writes(self) -> None:
        read, named = core_writes.writes(self.tree), core_writes.write_functions(self.tree)
        if len(read) != len(named):
            self.add("write-call", None, f"{len(named)} write functions, {len(read)} read")
        for write in read:
            if write.table in GUARDED and (write.unread or not write.run_in_place):
                where = ", ".join(write.unread) or "not an argument of the call that runs it"
                self.problems.append(f"{self.path}:{write.line}: guarded-write: {write.text}: {where}")


def parsed(text: str) -> "ast.Module | None":
    try:
        return ast.parse(text)
    except SyntaxError:
        return None


def problems(path: str, tree: "ast.Module | None", tables: set) -> list[str]:
    if tree is None:
        return [f"{path}:1: unreadable: the file does not parse"]
    return Shape(path, tree, tables).problems


def test_server_code_keeps_to_the_shapes(sources):
    whole = sources.with_skipped_folders("flowgate")
    tables, paths = core_writes.defined_tables(whole.tree(DEFINITIONS)), whole.paths("flowgate/")

    assert [line for path in paths for line in problems(path, whole.tree(path), tables)] == []
    assert tables and len(paths) > 800
    assert "flowgate/infra/storage/paths.py" in paths


# ── made-up files ────────────────────────────────────────────────────────────

SAMPLE = "flowgate/flow/sample.py"
KNOWN = {"tokens", "graph_node_role_init", "graph_node_role_slots", "ai_groups"}
HEAD = "import sqlalchemy as sa\nfrom flowgate.infra.db import tables\n_i = tables.graph_node_role_init.c\n"
ROLE_INIT = "store._execute(sa.update(tables.graph_node_role_init)"

VIOLATIONS = {
    "write function under another name": (
        HEAD + "u = sa.update\nu(tables.graph_node_role_init).values(state='invalid')", "write-call table-place"),
    "module in a variable": (HEAD + "s = sa\ns.delete(tables.tokens)", "module-use table-place"),
    "module name bound again": (HEAD + "def f(other):\n    sa = other\n    return sa.select(1)", "import"),
    "module name as a parameter": (HEAD + "def f(tables):\n    return tables.tokens.c", "import"),
    "function imported by name": ("from sqlalchemy import update", "import"),
    "module imported under another name": ("import sqlalchemy as db", "import"),
    "part of the package imported": ("import sqlalchemy.sql.expression as sa", "import"),
    "import inside a function": ("def f():\n    import sqlalchemy as sa\n    return sa.null()", "import"),
    "tables under another name": ("from flowgate.infra.db import tables as t", "import"),
    "one table imported by name": ("from flowgate.infra.db.tables import tokens", "import"),
    "sa taken from another module": ("from flowgate.flow.other import sa\nsa.delete(1)", "import"),
    "sa through another module": ("from flowgate.flow import other\nother.sa.delete(other.tables.tokens)", "import"),
    "sa from a star import": ("from flowgate.flow.other import *\nsa.delete(1)", "import"),
    "statement compiler outside the store": ("from flowgate.infra.db import core_sql", "import"),
    "getattr on the module": (HEAD + "getattr(sa, 'update')(1)", "module-use computed-name"),
    "vars of the module": (HEAD + "vars(sa)['update'](1)", "module-use computed-name"),
    "getattr with a constant name": (HEAD + "getattr(error, 'orig', None)", "computed-name"),
    "attrgetter on the module": (HEAD + "attrgetter('update')(sa)", "module-use"),
    "methodcaller on a table": (HEAD + "methodcaller('insert')(tables.tokens)", "table-place"),
    "partial": (HEAD + "add = partial(sa.insert, tables.tokens)", "write-call table-place"),
    "write function as an argument": (HEAD + "run(sa.delete, 1)", "write-call"),
    "write function in a dict": (HEAD + "MAKE = {'add': sa.insert}", "write-call"),
    "write function chosen by a condition": (HEAD + "(sa.insert if new else sa.update)(tables.tokens)", "write-call"),
    "write function as a default value": (HEAD + "def f(make=sa.insert):\n    return make", "write-call"),
    "table in a variable": (HEAD + "t = tables.tokens\nsa.insert(t)", "write-call table-place"),
    "table handed to a helper": (
        HEAD + "def add(table):\n    return sa.insert(table)\nadd(tables.tokens)", "write-call table-place"),
    "write method of a table": (HEAD + "tables.tokens.insert()", "table-place"),
    "table that is not defined": (HEAD + "sa.select(tables.nothing)", "table-place"),
    "table taken back from a column": (HEAD + "tables.tokens.c.token_id.table.delete()", "way-back"),
    "name outside the list": (HEAD + "sa.text('x')", "name"),
    "eval": ("eval('1')", "dynamic-code"),
    "exec": ("exec('x = 1')", "dynamic-code"),
    "SQLAlchemy imported at run time": ("importlib.import_module('sqlalchemy').delete", "dynamic-code"),
    "tables imported at run time": ("__import__('flowgate.infra.db.tables')", "dynamic-code"),
    "run-time import of an unknown module": ("importlib.import_module(name)", "dynamic-code"),
    "run-time import that may reach the tables": ("import_module(f'flowgate.infra.{name}')", "dynamic-code"),
    "guarded write in a variable": (
        HEAD + "s = sa.insert(tables.tokens).values(token_id='a')\nstore._execute(s)", "guarded-write"),
    "guarded write with unpacked values": (
        HEAD + "store._execute(sa.insert(tables.tokens).values(**row))", "guarded-write"),
    "guarded write with values from a variable": (
        HEAD + "store._execute(sa.insert(tables.tokens).values(row))", "guarded-write"),
    "guarded write from a select": (
        HEAD + "store._execute(sa.insert(tables.tokens).from_select(names, query))", "guarded-write"),
    "guarded write with an or": (
        HEAD + ROLE_INIT + ".where(sa.or_(_i.state == 'a', _i.state == 'b')).values(state='c'))", "guarded-write"),
    "guarded write on the columns of another table": (
        HEAD + ROLE_INIT + ".where(tables.tokens.c.kind == 'a').values(state='c'))", "guarded-write"),
    "file that does not parse": ("def broken(:", "unreadable"),
}


def rules_hit(found: list) -> set:
    return {line.split(": ")[1] for line in found}


@pytest.mark.parametrize("case", sorted(VIOLATIONS))
def test_violation_fails_under_its_rules(case):
    source, rules = VIOLATIONS[case]

    assert set(rules.split()) <= rules_hit(problems(SAMPLE, parsed(source), KNOWN))


def test_base_file_holds_no_write_function():
    assert rules_hit(problems(DEFINITIONS, parsed("from sqlalchemy import delete, table"), KNOWN)) == {"write-call"}


def test_base_file_may_not_compute_names_either():
    source = "from sqlalchemy.exc import SQLAlchemyError\ngetattr(error, 'orig', None)"

    assert rules_hit(problems(DB + "sqlalchemy_db.py", parsed(source), KNOWN)) == {"computed-name"}


@pytest.mark.parametrize("source", [
    "from flowgate.flow.card.settings.stages import assignment as sa\nsa.update(row)\nrun(sa)",
    "tables = {}\nfor name in tables.items():\n    getattr(name, 'x')",
    "import importlib\nimportlib.import_module(f'{__package__}.{name}')\n__import__('socket')",
    HEAD + "store._fetch_all(sa.select(tables.ai_groups).join(tables.tokens, _i.state == 'x').order_by(_i.state))",
    HEAD + "s = sa.update(tables.ai_groups).values(row)\nstore._execute(s)",
])
def test_allowed_source_has_no_problem(source):
    assert problems(SAMPLE, parsed(source), KNOWN) == []


ADD = "IN" + "SERT INTO"


@pytest.mark.parametrize("statement, text", [
    ("sa.insert(tables.tokens).values(token_id=new, kind='edit')", ADD + " tokens (token_id, kind) VALUES (?, 'edit')"),
    ("sa.update(tables.graph_node_role_init).where(_i.group_id == g, _i.state == 'pending_init')"
     ".values(state='initialized', updated_at=now)",
     "UPDATE graph_node_role_init SET state = 'initialized', updated_at = ? "
     "WHERE group_id = ? AND state = 'pending_init'"),
    ("sa.delete(tables.graph_node_role_slots).where(tables.graph_node_role_slots.c.group_id == g)",
     "DELETE FROM graph_node_role_slots WHERE group_id = ?"),
    ("sa.delete(tables.graph_node_role_init).where(_i.state.is_(None), _i.role.is_not(None), _i.role.in_(roles))",
     "DELETE FROM graph_node_role_init WHERE state IS NULL AND role IS NOT NULL AND role IN (?)"),
    ("sa.update(tables.ai_groups).values(row)", "UPDATE ai_groups"),
])
def test_write_is_spelled_as_the_sql_the_table_checks_look_for(statement, text):
    tree = parsed(HEAD + f"store._execute({statement})")

    assert [write.text for write in core_writes.writes(tree)] == [text]
    assert problems(SAMPLE, tree, KNOWN) == []
