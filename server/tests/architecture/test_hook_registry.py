"""Every registration hook (port) of the server names who calls it from below and why it stays.

``allowlist/structure/hook_registry.toml`` lists them. A module that defines a module-level ``register*``
function and either keeps a module-level ``_*handler`` / ``_*handlers`` store or is named ``*_hooks.py`` /
``*_ports.py`` is a registry module: it must be listed, and each entry must name its caller domains, its
implementation domains and its reason. The list only shrinks: an entry that the committed version does not
have fails, and so does an entry for a module that is no longer a registry module.
"""
import ast
import os
import re
import sys
import tomllib
from collections import Counter
from pathlib import Path

import pytest

from testkit import rules

LIST = Path(__file__).resolve().parent / "allowlist" / "structure" / "hook_registry.toml"
SERVER = Path(__file__).resolve().parents[2]
FIELDS = ("module", "caller_domains", "implementation_domains", "reason")
HANDLER_STORE = re.compile(r"_\w*handlers?")


def entries_of(text: str) -> list[dict]:
    return tomllib.loads(text)["port"]


def is_blank(value) -> bool:
    if isinstance(value, list):
        return not value or any(not isinstance(item, str) or not item.strip() for item in value)
    return not isinstance(value, str) or not value.strip()


def is_handler_store(node: ast.stmt) -> bool:
    if isinstance(node, ast.Assign):
        targets = node.targets
    elif isinstance(node, ast.AnnAssign):
        targets = [node.target]
    else:
        return False
    return any(isinstance(target, ast.Name) and HANDLER_STORE.fullmatch(target.id) for target in targets)


def is_registry_module(path: str, tree: ast.Module) -> bool:
    if not any(isinstance(node, ast.FunctionDef) and node.name.startswith("register") for node in tree.body):
        return False
    return Path(path).stem.endswith(("_hooks", "_ports")) or any(is_handler_store(node) for node in tree.body)


def registry_modules(sources) -> set[str]:
    """Dotted module names of the registry modules (the ports) under ``flowgate/``."""
    found = set()
    for path in sources.paths("flowgate/"):
        tree = sources.tree(path)
        if tree is not None and is_registry_module(path, tree):
            found.add(path[: -len(".py")].replace("/", "."))
    return found


@pytest.fixture(scope="module")
def entries() -> list[dict]:
    return entries_of(LIST.read_text(encoding="utf-8"))


def test_every_entry_names_its_direction_and_reason(entries):
    problems = [f"{entry.get('module')}: {field}" for entry in entries for field in FIELDS if is_blank(entry.get(field))]

    assert problems == []


def test_entries_are_unique_and_their_modules_exist(entries):
    modules = [entry["module"] for entry in entries]

    assert len(modules) == len(set(modules))
    assert [module for module in modules if not (SERVER / Path(*module.split("."))).with_suffix(".py").is_file()] == []


def test_every_registry_module_is_listed(sources, entries):
    assert sorted(registry_modules(sources) - {entry["module"] for entry in entries}) == []


def test_every_listed_module_is_still_a_registry_module(sources, entries):
    assert sorted({entry["module"] for entry in entries} - registry_modules(sources)) == []


def test_list_gained_no_entry_since_the_committed_version(entries):
    previous = rules.previous_allowlist_text(LIST, os.environ.get("FLOWGATE_ALLOWLIST_BASE") or None)
    before = {entry["module"] for entry in entries_of(previous)} if previous is not None else None

    gained = sorted({entry["module"] for entry in entries} - before) if before is not None else []

    assert gained == []


def parsed(text: str) -> ast.Module:
    return ast.parse(text)


def test_module_named_hooks_with_a_register_function_is_a_registry_module():
    assert is_registry_module("flowgate/a/run_hooks.py", parsed("def register(name, handler):\n    pass\n"))


def test_module_with_a_handler_store_and_a_register_function_is_a_registry_module():
    source = "_handlers = {}\n\n\ndef register_handler(name, handler):\n    _handlers[name] = handler\n"

    assert is_registry_module("flowgate/a/runs.py", parsed(source))


def test_annotated_handler_store_is_found():
    source = "_run_handler: object = None\n\n\ndef register(handler):\n    pass\n"

    assert is_registry_module("flowgate/a/runs.py", parsed(source))


@pytest.mark.parametrize("source", [
    "_handlers = {}\n",
    "def register(name):\n    pass\n",
    "def run():\n    pass\n\n\ndef helper():\n    pass\n",
])
def test_module_missing_a_part_of_the_pattern_is_not_a_registry_module(source):
    assert not is_registry_module("flowgate/a/runs.py", parsed(source))


def test_registry_function_inside_a_class_does_not_count():
    source = "class Hub:\n    def register(self, handler):\n        pass\n"

    assert not is_registry_module("flowgate/a/run_hooks.py", parsed(source))


@pytest.mark.parametrize("value, blank", [("", True), ("  ", True), ([], True), (["a", ""], True), ("why", False), (["a"], False)])
def test_blank_field_values_are_recognised(value, blank):
    assert is_blank(value) is blank


def non_stdlib_imports(path: str, tree: ast.Module) -> dict[str, int]:
    """``{"<path>::<module>": count}`` for every import, at any depth, of a module outside the standard library."""
    found: Counter = Counter()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            names = ["." * node.level + (node.module or "")]
        else:
            continue
        for name in names:
            if name.startswith(".") or name.split(".")[0] not in sys.stdlib_module_names:
                found[f"{path}::{name}"] += 1
    return dict(found)


def test_port_modules_import_only_the_standard_library(sources, ratchet):
    found: dict[str, int] = {}
    for module in sorted(registry_modules(sources)):
        path = module.replace(".", "/") + ".py"
        found.update(non_stdlib_imports(path, sources.tree(path)))

    ratchet.check("port_stdlib_imports", found)


@pytest.mark.parametrize("text, found", [
    ("from __future__ import annotations\nimport logging\nfrom typing import Any\n", {}),
    ("from flowgate.ai.prompt import selection\n", {"m.py::flowgate.ai.prompt": 1}),
    ("def late():\n    import flowgate.infra.db\n    import flowgate.infra.db\n", {"m.py::flowgate.infra.db": 2}),
    ("from . import sibling\n", {"m.py::.": 1}),
    ("import os, requests\n", {"m.py::requests": 1}),
])
def test_imports_outside_the_standard_library_of_a_port_are_found(text, found):
    assert non_stdlib_imports("m.py", ast.parse(text)) == found
