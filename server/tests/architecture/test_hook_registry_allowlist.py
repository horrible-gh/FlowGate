"""A5: every registration hook / port left after 1c names who calls it upward and why.

``hook_registry_allowlist.toml`` lists them. Every module under ``server/flowgate`` that defines a module-level
``register*`` function and either keeps a module-level ``_*handler`` / ``_*handlers`` store or is named
``*_hooks.py`` / ``*_ports.py`` must be listed, and every entry must name its module, its caller and implementation
domains and its reason.
"""
from __future__ import annotations

import ast
import re
import tomllib
from pathlib import Path

import pytest

pytestmark = [pytest.mark.fast, pytest.mark.area("guard")]

SERVER_DIR = Path(__file__).resolve().parents[2]
FLOWGATE_DIR = SERVER_DIR / "flowgate"
ALLOWLIST = Path(__file__).with_name("hook_registry_allowlist.toml")
FIELDS = ("module", "caller_domains", "implementation_domains", "reason")
HANDLER_STORE = re.compile(r"_\w*handlers?")


def _entries() -> list[dict]:
    return tomllib.loads(ALLOWLIST.read_text(encoding="utf-8"))["port"]


def _blank(value) -> bool:
    if isinstance(value, list):
        return not value or any(not isinstance(v, str) or not v.strip() for v in value)
    return not isinstance(value, str) or not value.strip()


def _is_handler_store(node: ast.stmt) -> bool:
    if isinstance(node, ast.Assign):
        targets = node.targets
    elif isinstance(node, ast.AnnAssign):
        targets = [node.target]
    else:
        return False
    return any(isinstance(t, ast.Name) and HANDLER_STORE.fullmatch(t.id) for t in targets)


def _registry_modules() -> set[str]:
    found = set()
    for path in FLOWGATE_DIR.rglob("*.py"):
        if "__pycache__" in path.parts:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8-sig"), filename=str(path))
        if not any(isinstance(node, ast.FunctionDef) and node.name.startswith("register") for node in tree.body):
            continue
        if path.stem.endswith(("_hooks", "_ports")) or any(_is_handler_store(node) for node in tree.body):
            found.add(".".join(path.relative_to(SERVER_DIR).with_suffix("").parts))
    return found


def test_every_entry_names_its_direction_and_reason():
    problems = [f"{entry.get('module')}: {field}" for entry in _entries() for field in FIELDS
                if _blank(entry.get(field))]
    assert problems == []


def test_entries_are_unique_and_exist():
    modules = [entry["module"] for entry in _entries()]
    assert len(modules) == len(set(modules))
    missing = [m for m in modules if not (SERVER_DIR / Path(*m.split("."))).with_suffix(".py").is_file()]
    assert missing == []


def test_every_remaining_registry_module_is_listed():
    listed = {entry["module"] for entry in _entries()}
    assert sorted(_registry_modules() - listed) == []
