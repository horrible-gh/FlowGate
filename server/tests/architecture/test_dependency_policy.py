"""What the server may import, and what it pins.

* No server module imports a package whose license is GPL, LGPL or AGPL (``psycopg2`` excepted, its notice is
  shipped). A license expression is read with its brackets and ``AND``/``OR`` binding: it is usable when one
  choice has no copyleft license and names a permissive one, and restricted when every choice keeps one.
* ``requirements.txt`` pins one exact version per package and each target lock (Linux, Windows; Python 3.12) pins
  the same version with hashes, plus the packages only that target needs.
"""
import ast
import importlib.metadata as metadata
import re
from email.message import Message

import pytest
from packaging.markers import default_environment
from packaging.requirements import Requirement

from testkit import db as testdb

SERVER = testdb.SERVER_DIR
EXCEPTIONS = {"psycopg2", "psycopg2-binary"}
KNOWN_RESTRICTED = {"unidecode", "text_unidecode", "chardet", "fuzzywuzzy", "Levenshtein", "MySQLdb", "pylint"}
COPYLEFT = re.compile(r"\b(?:A?GPL|LGPL)(?:\b|[-v])|GNU (?:Lesser |Affero |Library )?General Public", re.I)
PERMISSIVE = re.compile(r"MIT|BSD-[23]-Clause|ISC|Apache-2\.0")
TOKEN = re.compile(r"[()]|[^\s()]+")


def direct_imports(source: str):
    """Top-level names a module imports: statements, ``__import__("x")`` and ``import_module("x")``."""
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            yield from (alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and not node.level and node.module:
            yield node.module.split(".")[0]
        elif isinstance(node, ast.Call) and node.args and isinstance(node.args[0], ast.Constant):
            func = node.func
            dynamic = (isinstance(func, ast.Name) and func.id == "__import__") or (
                isinstance(func, ast.Attribute) and func.attr == "import_module")
            value = node.args[0].value
            if dynamic and isinstance(value, str) and not value.startswith("."):
                yield value.split(".")[0]


def license_choices(expression: str) -> "list[frozenset[str]] | None":
    """The licenses of each way to comply with an SPDX expression (``WITH`` > ``AND`` > ``OR``); None if malformed."""
    tokens = TOKEN.findall(expression)
    position = 0

    def peek() -> str:
        return tokens[position].upper() if position < len(tokens) else ""

    def take() -> str:
        nonlocal position
        position += 1
        return tokens[position - 1]

    def any_of():
        choices = all_of()
        while peek() == "OR":
            take()
            choices = choices + all_of()
        return choices

    def all_of():
        choices = one()
        while peek() == "AND":
            take()
            right = one()
            choices = [left | other for left in choices for other in right]
        return choices

    def one():
        if peek() == "(":
            take()
            choices = any_of()
            if peek() != ")":
                raise ValueError(expression)
            take()
            return choices
        if peek() in ("", ")", "AND", "OR", "WITH"):
            raise ValueError(expression)
        name = take()
        if peek() == "WITH":   # an exception keeps the license it amends
            take()
            if peek() in ("", "(", ")", "AND", "OR", "WITH"):
                raise ValueError(expression)
            take()
        return [frozenset([name])]

    try:
        choices = any_of()
    except ValueError:
        return None
    return choices if position == len(tokens) else None


def restricted(meta) -> bool:
    expression = meta.get("License-Expression", "") or ""
    choices = license_choices(expression) if expression.strip() else None
    if choices:
        if all(any(COPYLEFT.search(name) for name in choice) for choice in choices):
            return True
        if len(choices) > 1 and any(not any(COPYLEFT.search(name) for name in choice)
                                    and any(PERMISSIVE.fullmatch(name) for name in choice) for choice in choices):
            return False
    labels = "\n".join([expression, meta.get("License", "") or "", *(meta.get_all("Classifier") or [])])
    return bool(COPYLEFT.search(labels))


def blocked_modules() -> set[str]:
    blocked = set(KNOWN_RESTRICTED)
    for module, distributions in metadata.packages_distributions().items():
        for distribution in distributions:
            if distribution.lower() not in EXCEPTIONS and restricted(metadata.metadata(distribution)):
                blocked.add(module)
    return blocked - EXCEPTIONS


def test_server_imports_no_copyleft_package(sources):
    blocked = blocked_modules()
    violations = []
    for path in sources.paths():
        if path.startswith("tests/") or sources.tree(path) is None:
            continue
        violations += [f"{path}: {module}" for module in sorted(set(direct_imports(sources.text[path])) & blocked)]

    assert violations == []


@pytest.mark.parametrize("source", ["import unidecode as u", "from unidecode import unidecode",
                                    "importlib.import_module('unidecode')", "__import__('unidecode')"])
def test_import_detector_sees_every_import_form(source):
    assert "unidecode" in set(direct_imports(source))


def test_relative_import_is_not_a_package():
    assert list(direct_imports("from . import unidecode\nimportlib.import_module('.unidecode')")) == []


@pytest.mark.parametrize("label,expected", [
    ("GPL-3.0-only", True), ("LGPL-2.1-only", True), ("MIT", False),
    ("GPL-3.0-only OR MIT", False), ("GPL-3.0-only AND MIT", True), ("GPL-3.0-or-later", True),
    ("(GPL-3.0-only OR MIT) AND GPL-3.0-only", True), ("GPL-3.0-only AND (LGPL-2.1-only OR MIT)", True),
    ("(GPL-3.0-only OR MIT) AND Apache-2.0", False), ("MIT OR (GPL-3.0-only AND Apache-2.0)", False),
    ("GPL-2.0-only WITH Classpath-exception-2.0", True), ("LGPL-2.1-only or MIT", False),
    ("GPL-3.0-only OR LicenseRef-Proprietary", True), ("(GPL-3.0-only OR MIT", True), ("MIT OR", False),
])
def test_license_expression_is_judged_by_its_copyleft_duty(label, expected):
    meta = Message()
    meta["License-Expression"] = label

    assert restricted(meta) is expected


def test_copyleft_classifier_without_an_expression_is_restricted():
    meta = Message()
    meta["Classifier"] = "License :: OSI Approved :: GNU Lesser General Public License v3 (LGPLv3)"

    assert restricted(meta) is True


def normalized(name: str) -> str:
    return name.lower().replace("_", "-")


def exact_pin(requirement: Requirement) -> str:
    assert len(requirement.specifier) == 1, requirement
    specifier = next(iter(requirement.specifier))
    assert specifier.operator == "==" and "*" not in specifier.version, requirement
    return specifier.version


def lock_entries(text: str) -> dict:
    entries = {}
    for line in text.replace("\\\n", " ").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        declaration, *hashes = line.split("--hash=sha256:")
        requirement = Requirement(declaration.strip())
        assert hashes and all(re.fullmatch(r"[0-9a-f]{64}", value.strip()) for value in hashes), requirement
        entries[normalized(requirement.name)] = exact_pin(requirement)
    return entries


TARGETS = {"linux": ("linux", "posix", "Linux"), "windows": ("win32", "nt", "Windows")}


@pytest.mark.parametrize("target", sorted(TARGETS))
def test_target_lock_pins_every_requirement_at_its_version(target):
    platform, os_name, system = TARGETS[target]
    environment = default_environment()
    environment.update(python_version="3.12", python_full_version="3.12.0", sys_platform=platform,
                       os_name=os_name, platform_system=system)
    locked = lock_entries((SERVER / "requirements" / f"{target}-py312.lock").read_text(encoding="utf-8"))

    for line in (SERVER / "requirements.txt").read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        requirement = Requirement(line)
        version = exact_pin(requirement)
        if requirement.marker is None or requirement.marker.evaluate(environment):
            assert locked.get(normalized(requirement.name)) == version, requirement.name
    assert "unidecode" not in locked
    assert ("pywinpty" in locked) == ("psutil" in locked) == (target == "windows")
    assert ("uvloop" in locked) == (target == "linux")


def test_license_choices_follow_brackets_and_binding():
    assert license_choices("(A OR B) AND C") == [frozenset({"A", "C"}), frozenset({"B", "C"})]
    assert license_choices("A OR B AND C") == [frozenset({"A"}), frozenset({"B", "C"})]
    assert license_choices("A WITH X AND B") == [frozenset({"A", "B"})]
    assert [license_choices(text) for text in ("(A OR B", "A OR", "A B", "A WITH", "()")] == [None] * 5
