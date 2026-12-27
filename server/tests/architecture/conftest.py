"""Shared state of the structure checks: the server source is read once per session.

Every rule that scans server code takes ``sources`` (text and syntax trees, each read or parsed at
most once) instead of walking the disk itself. Known violations of a rule are kept in
``allowlist/structure/<rule>.txt``; ``ratchet`` compares what a rule finds with that list and the
list can only shrink.
"""
from __future__ import annotations

import ast
import copy
import os
from pathlib import Path

import pytest

from testkit import rules

SERVER = Path(__file__).resolve().parents[2]
ALLOWLIST = Path(__file__).resolve().parent / "allowlist" / "structure"
# Folders that hold no server source: environments, caches and runtime artifacts.
SKIP_DIRS = {"__pycache__", ".venv", "venv", "node_modules", "storage", "logs", ".git", ".pytest_cache"}


class ServerSources:
    """Every Python file under ``server/`` as ``{path relative to server/: text}``, read once."""

    def __init__(self, server: Path):
        self.server = server
        self.text: dict[str, str] = {}
        for folder, dirs, files in os.walk(server):
            dirs[:] = sorted(name for name in dirs if name not in SKIP_DIRS)
            for name in sorted(files):
                if name.endswith(".py"):
                    path = Path(folder) / name
                    self.text[path.relative_to(server).as_posix()] = path.read_text(encoding="utf-8-sig")
        self._trees: dict[str, ast.Module] = {}
        self.unparsable: dict[str, str] = {}

    def with_skipped_folders(self, package: str) -> "ServerSources":
        """These files plus the ones of ``package`` in folders named like ``SKIP_DIRS`` (``infra/storage``)."""
        whole = copy.copy(self)
        whole.text = dict(self.text)
        for file in sorted((self.server / package).rglob("*.py")):
            path = file.relative_to(self.server).as_posix()
            if path not in whole.text:
                whole.text[path] = file.read_text(encoding="utf-8-sig")
        return whole

    def paths(self, prefix: str = "") -> list[str]:
        return [path for path in self.text if path.startswith(prefix)]

    def tree(self, path: str) -> "ast.Module | None":
        if path not in self._trees and path not in self.unparsable:
            try:
                self._trees[path] = ast.parse(self.text[path], filename=path)
            except SyntaxError as error:
                self.unparsable[path] = f"{error.msg} (line {error.lineno})"
        return self._trees.get(path)


class Ratchet:
    """Compare what a rule finds with its allowlist file; the list may only shrink.

    A list line is ``<key><TAB><count>``. A rule finds ``{key: count}``. Reported lines:
    ``+`` a finding the list does not cover, ``-`` a listed entry the code no longer has (or has
    fewer of), ``!`` an entry or a count that is larger than in the committed version of the file.
    """

    def __init__(self, folder: Path):
        self.folder = folder

    def path(self, name: str) -> Path:
        return self.folder / f"{name}.txt"

    @staticmethod
    def parse(text: str) -> tuple[dict[str, int], list[str]]:
        listed: dict[str, int] = {}
        errors = []
        for number, line in enumerate(text.splitlines(), start=1):
            if not line.strip() or line.startswith("#"):
                continue
            key, _, count = line.rpartition("\t")
            if not key or not count.isdigit() or int(count) < 1 or key in listed:
                errors.append(f"! line {number}: not '<key><TAB><count>' or a repeated key")
                continue
            listed[key] = int(count)
        return listed, errors

    def listed(self, name: str) -> tuple[dict[str, int], list[str]]:
        path = self.path(name)
        return self.parse(path.read_text(encoding="utf-8")) if path.is_file() else ({}, [])

    def problems(self, name: str, found: dict[str, int], previous_text: "str | None" = None) -> list[str]:
        listed, lines = self.listed(name)
        for key in sorted(found):
            if key not in listed:
                lines.append(f"+ {key}\t{found[key]}")
            elif found[key] > listed[key]:
                lines.append(f"+ {key}\t{found[key]} (listed {listed[key]})")
        for key in sorted(listed):
            if key not in found:
                lines.append(f"- {key}")
            elif found[key] < listed[key]:
                lines.append(f"- {key}\t{listed[key]} -> {found[key]}")
        if previous_text is not None:
            before, _ = self.parse(previous_text)
            for key in sorted(listed):
                if listed[key] > before.get(key, 0):
                    lines.append(f"! {key}: {before.get(key, 0)} -> {listed[key]}: the list may only shrink")
        return lines

    def check(self, name: str, found: dict[str, int]) -> None:
        """Fail with the lines to change in ``allowlist/structure/<name>.txt``."""
        previous = rules.previous_allowlist_text(self.path(name), os.environ.get("FLOWGATE_ALLOWLIST_BASE") or None)
        lines = self.problems(name, found, previous)
        if lines:
            pytest.fail(f"allowlist/structure/{name}.txt ({len(found)} found):\n" + "\n".join(lines), pytrace=False)


@pytest.fixture(scope="session")
def sources() -> ServerSources:
    return ServerSources(SERVER)


@pytest.fixture(scope="session")
def ratchet() -> Ratchet:
    return Ratchet(ALLOWLIST)
