"""The import graph of the server: built once per session from the shared ``sources``."""
from __future__ import annotations

import ast
from collections import defaultdict

import pytest


def module_of(path: str) -> tuple[str, bool]:
    """``flowgate/a/b.py`` -> ``("flowgate.a.b", False)``; ``flowgate/a/__init__.py`` -> ``("flowgate.a", True)``."""
    parts = path[: -len(".py")].split("/")
    package = parts[-1] == "__init__"
    return ".".join(parts[:-1] if package else parts), package


def is_type_checking(test: ast.expr) -> bool:
    name = test.attr if isinstance(test, ast.Attribute) else getattr(test, "id", "")
    return name == "TYPE_CHECKING"


class ImportGraph:
    """Imports of every server module: ``(target module, line, runs at import time)``.

    A ``from x import y`` where ``x.y`` is a module of the server targets that module, otherwise ``x``.
    An import inside a function or an ``if TYPE_CHECKING`` block does not run at import time.
    """

    def __init__(self, sources):
        self.sources = sources
        self.known = {module_of(path)[0]: path for path in sources.text}
        self.packages = {module for path in sources.text for module, package in [module_of(path)] if package}
        self._edges: dict[str, list[tuple[str, int, bool]]] = {}


    @staticmethod
    def module(path: str) -> str:
        return module_of(path)[0]

    def edges(self, path: str) -> list[tuple[str, int, bool]]:
        if path not in self._edges:
            tree = self.sources.tree(path)
            self._edges[path] = self.imports_of(tree, *module_of(path)) if tree else []
        return self._edges[path]

    def imports_of(self, tree: ast.Module, module: str, is_package: bool) -> list[tuple[str, int, bool]]:
        base = module if is_package else module.rpartition(".")[0]
        found: list[tuple[str, int, bool]] = []

        def add(node, runtime: bool) -> None:
            if isinstance(node, ast.Import):
                targets = [alias.name for alias in node.names]
            else:
                parts = base.split(".")
                head = parts[: len(parts) - (node.level - 1)] if node.level else []
                if node.module:
                    head += node.module.split(".")
                source = ".".join(head)
                targets = [source] if not node.names or all(alias.name == "*" for alias in node.names) else []
                for alias in node.names:
                    if alias.name != "*":
                        named = f"{source}.{alias.name}"
                        targets.append(named if named in self.known else source)
            for target in dict.fromkeys(targets):
                found.append((target, node.lineno, runtime))

        def visit(node, runtime: bool) -> None:
            for child in ast.iter_child_nodes(node):
                handle(child, runtime)

        def handle(child, runtime: bool) -> None:
            if isinstance(child, (ast.Import, ast.ImportFrom)):
                add(child, runtime)
            elif isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                visit(child, False)
            elif isinstance(child, ast.If) and is_type_checking(child.test):
                for statement in child.body:
                    handle(statement, False)
                for statement in child.orelse:
                    handle(statement, runtime)
            else:
                visit(child, runtime)

        visit(tree, True)
        return found

    def module_graph(self) -> dict[str, set[str]]:
        """Import-time edges between server modules, with the edge every import has to the packages above it.

        Importing ``a.b.c`` runs ``a/__init__`` and ``a/b/__init__`` first, so a module also depends on
        the ``__init__`` of every package that contains its target, except the packages it sits in itself:
        those are already running when the module is imported.
        """
        graph: dict[str, set[str]] = defaultdict(set)
        for path in self.sources.text:
            module = module_of(path)[0]
            graph[module]
            for target, _line, runtime in self.edges(path):
                if not runtime or target not in self.known:
                    continue
                parts = target.split(".")
                for size in range(1, len(parts) + 1):
                    owner = ".".join(parts[:size])
                    if owner in self.known and module != owner and not module.startswith(owner + "."):
                        graph[module].add(owner)
        return graph


@pytest.fixture(scope="session")
def imports(sources) -> ImportGraph:
    return ImportGraph(sources)
