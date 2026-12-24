"""Writes made with SQLAlchemy Core, read from source and spelled as the SQL text the table checks look for.

``sa.update(tables.t).where(_t.id == x).values(state='done')`` reads as ``UPDATE t SET state = 'done' WHERE id = ?``:
string constants keep their value, everything else is ``?``, and the order is the one in the code. What cannot be
spelled is named in ``Write.unread``; the verb and the table are always there. ``tests/architecture`` makes sure
that every write has the shape this module reads.
"""
from __future__ import annotations

import ast
from collections import Counter
from typing import NamedTuple

VERBS = {"insert": "INSERT INTO", "update": "UPDATE", "delete": "DELETE FROM"}
RUNNERS = {"_execute", "_execute_affected", "insert_isolated"}
_COMPARISONS = {ast.Eq: "=", ast.NotEq: "<>", ast.Lt: "<", ast.LtE: "<=", ast.Gt: ">", ast.GtE: ">="}


class Write(NamedTuple):
    line: int
    table: str
    text: str
    unread: tuple[str, ...]
    run_in_place: bool   # the statement is an argument of the call that runs it


def parents_of(tree: ast.AST) -> dict[int, ast.AST]:
    return {id(child): node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}


def bound_names(tree: ast.AST) -> Counter:
    """How often a module binds each name, in any scope."""
    found: Counter = Counter()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            found.update(alias.asname or alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.Name) and not isinstance(node.ctx, ast.Load):
            found[node.id] += 1
        elif isinstance(node, ast.arg):
            found[node.arg] += 1
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            found[node.name] += 1
        elif isinstance(node, (ast.ExceptHandler, ast.MatchAs, ast.MatchStar)) and node.name:
            found[node.name] += 1
        elif isinstance(node, ast.MatchMapping) and node.rest:
            found[node.rest] += 1
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            found.update(node.names)
    return found


def member_of(node: "ast.AST | None", owner: str) -> "str | None":
    """``name`` when ``node`` is ``<owner>.name``."""
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == owner:
        return node.attr
    return None


def uses_sqlalchemy(tree: ast.AST) -> bool:
    return any(isinstance(node, ast.Import) and any(alias.name == "sqlalchemy" and alias.asname == "sa"
                                                    for alias in node.names) for node in ast.walk(tree))


def write_functions(tree: ast.AST) -> list[ast.Attribute]:
    """Every place that names ``sa.insert``, ``sa.update`` or ``sa.delete``, called or not."""
    return [node for node in ast.walk(tree) if member_of(node, "sa") in VERBS] if uses_sqlalchemy(tree) else []


def names_table(tree: ast.AST, table: str) -> bool:
    return any(member_of(node, "tables") == table for node in ast.walk(tree))


def defined_tables(tree: ast.Module) -> set[str]:
    """Tables of a definition module: ``name = table("name", ...)`` at its top."""
    return {node.targets[0].id for node in tree.body
            if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name)
            and isinstance(node.value, ast.Call) and isinstance(node.value.func, ast.Name)
            and node.value.func.id == "table" and node.value.args and isinstance(node.value.args[0], ast.Constant)
            and node.value.args[0].value == node.targets[0].id}


def _column_groups(tree: ast.Module) -> dict[str, str]:
    """``{name: table}`` of ``name = tables.<table>.c`` at the top of a module, for names bound only there."""
    bound = bound_names(tree)
    found = {}
    for node in tree.body:
        if (isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name)
                and isinstance(node.value, ast.Attribute) and node.value.attr == "c"
                and member_of(node.value.value, "tables") and bound[node.targets[0].id] == 1):
            found[node.targets[0].id] = member_of(node.value.value, "tables")
    return found


class _Reader:
    """Spells the statement that starts at one call of a write function."""

    def __init__(self, table: str, groups: dict[str, str]):
        self.table, self.groups = table, groups
        self.assigned: list[tuple[str, str]] = []
        self.conditions: list[str] = []
        self.unread: list[str] = []

    def column(self, node: ast.AST) -> "str | None":
        if not isinstance(node, ast.Attribute):
            return None
        group = node.value
        if isinstance(group, ast.Name):
            return node.attr if self.groups.get(group.id) == self.table else None
        own = isinstance(group, ast.Attribute) and group.attr == "c" and member_of(group.value, "tables") == self.table
        return node.attr if own else None

    @staticmethod
    def value(node: ast.AST) -> str:
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return "'" + node.value.replace("'", "''") + "'"
        return "?"

    def condition(self, node: ast.AST) -> "str | None":
        if isinstance(node, ast.Compare) and len(node.ops) == 1:
            column, sign, right = self.column(node.left), _COMPARISONS.get(type(node.ops[0])), node.comparators[0]
            if column and sign and not _is_none(right):
                return f"{column} {sign} {self.value(right)}"
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and len(node.args) == 1:
            column, asked = self.column(node.func.value), node.func.attr
            if column and not node.keywords:
                if asked in ("is_", "is_not") and _is_none(node.args[0]):
                    return f"{column} IS NULL" if asked == "is_" else f"{column} IS NOT NULL"
                if asked == "in_":
                    return f"{column} IN (?)"
        return None

    def step(self, verb: str, method: str, call: ast.Call) -> None:
        if method == "values" and verb != "delete" and not call.args and all(word.arg for word in call.keywords):
            self.assigned += [(word.arg, self.value(word.value)) for word in call.keywords]
        elif method == "where" and verb != "insert" and not call.keywords:
            for argument in call.args:
                text = self.condition(argument)
                if text is None:
                    self.unread.append(f"where({ast.unparse(argument)})")
                else:
                    self.conditions.append(text)
        else:
            self.unread.append(f".{method}(...)")

    def text(self, verb: str) -> str:
        parts = [f"{VERBS[verb]} {self.table}"]
        if verb == "insert" and self.assigned:
            parts.append(f"({', '.join(name for name, _ in self.assigned)}) "
                         f"VALUES ({', '.join(value for _, value in self.assigned)})")
        elif self.assigned:
            parts.append("SET " + ", ".join(f"{name} = {value}" for name, value in self.assigned))
        if self.conditions:
            parts.append("WHERE " + " AND ".join(self.conditions))
        return " ".join(parts)


def _is_none(node: ast.AST) -> bool:
    return isinstance(node, ast.Constant) and node.value is None


def writes(tree: "ast.Module | None") -> list[Write]:
    """One entry per called write function whose table is ``tables.<name>``."""
    functions = write_functions(tree) if tree is not None else []
    if not functions:
        return []
    parents, groups, found = parents_of(tree), _column_groups(tree), []
    for function in functions:
        call = parents[id(function)]
        if not (isinstance(call, ast.Call) and call.func is function and call.args):
            continue
        table = member_of(call.args[0], "tables")
        if table is None:
            continue
        reader = _Reader(table, groups)
        if len(call.args) > 1 or call.keywords:
            reader.unread.append(f"sa.{function.attr}(...) with more than a table")
        statement, above = call, parents.get(id(call))
        while isinstance(above, ast.Attribute):
            step = parents.get(id(above))
            if not (isinstance(step, ast.Call) and step.func is above):
                reader.unread.append(f".{above.attr}")
                break
            reader.step(function.attr, above.attr, step)
            statement, above = step, parents.get(id(step))
        in_place = (isinstance(above, ast.Call) and isinstance(above.func, ast.Attribute)
                    and above.func.attr in RUNNERS and statement in above.args)
        found.append(Write(function.lineno, table, reader.text(function.attr), tuple(reader.unread), in_place))
    return found
