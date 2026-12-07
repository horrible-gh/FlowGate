"""Resolve changed server paths to the test folders that cover them.

The test tree mirrors the server packages two levels deep, so the folder is derived from the
path itself; there is no lookup table.

    flowgate/flow/graph/run/stop.py   -> tests/flow/graph
    flowgate/shared/slug.py           -> tests/shared
    flowgate/app/..., routers/..., *.py at the server root -> tests/boot
    sql/migrations/...                -> tests/migrations
    tests/<path>                      -> that path (tests/testkit -> tests/architecture)
"""
from __future__ import annotations

from pathlib import Path, PurePosixPath

import pytest

# Server packages that are one level deep; every other package is <top>/<sub>.
ONE_LEVEL_PACKAGES = ("card_commands", "shared")
# Test folders that do not mirror a flowgate package.
BOOT_FOLDER = "boot"
EXTRA_FOLDERS = (BOOT_FOLDER, "migrations", "architecture", "e2e")


def server_relative(raw: str) -> PurePosixPath:
    value = (raw or "").strip().replace("\\", "/")
    if value.startswith("./"):
        value = value[2:]
    if value.startswith("server/"):
        value = value[len("server/"):]
    path = PurePosixPath(value)
    if not value or path.is_absolute() or ".." in path.parts or ":" in value:
        raise ValueError(f"expected a path relative to server/: {raw!r}")
    return path


def folder_for(raw: str, server_dir: Path) -> Path:
    """The test folder (or test path) that covers one changed path. Does not check existence."""
    parts = server_relative(raw).parts
    tests = Path(server_dir) / "tests"
    if parts[0] == "tests":
        if len(parts) > 1 and parts[1] == "testkit":
            return tests / "architecture"
        return Path(server_dir).joinpath(*parts)
    if parts[0] == "flowgate" and len(parts) > 1:
        top = parts[1]
        if top == "app":
            return tests / BOOT_FOLDER
        if top in ONE_LEVEL_PACKAGES or len(parts) < 3:
            return tests / top
        if parts[2].endswith(".py") and not (Path(server_dir) / "flowgate" / top / parts[2]).is_dir():
            return tests / top   # a module directly under the top package
        return tests / top / parts[2]
    if parts[0] == "sql":
        return tests / "migrations"
    return tests / BOOT_FOLDER


def resolve_changed(raw: str, server_dir: Path) -> list[Path]:
    """Existing test folders for a comma-separated list of changed paths, in first-seen order.

    Raises ``ValueError`` for a path that cannot be mapped or whose test folder does not exist yet.
    """
    targets: list[Path] = []
    for entry in (raw or "").split(","):
        if not entry.strip():
            continue
        target = folder_for(entry, server_dir)
        if not target.exists():
            relative = target.relative_to(server_dir).as_posix()
            raise ValueError(f"no tests for {entry.strip()}: {relative} does not exist")
        if target not in targets:
            targets.append(target)
    if not targets:
        raise ValueError("--changed needs at least one path")
    return targets


def pytest_addoption(parser):
    group = parser.getgroup("flowgate")
    group.addoption(
        "--changed", action="store", default=None,
        help="Comma-separated changed paths relative to server/; runs the test folders that cover them.",
    )


def pytest_configure(config):
    raw = config.getoption("--changed", default=None)
    if raw is None or getattr(config, "workerinput", None) is not None:
        return
    server_dir = Path(__file__).resolve().parents[3]
    try:
        targets = [str(path) for path in resolve_changed(raw, server_dir)]
    except ValueError as exc:
        raise pytest.UsageError(f"--changed: {exc}") from exc
    source = getattr(config, "args_source", None)
    explicit = source is not None and getattr(source, "name", "") == "ARGS"
    config.args[:] = ([*config.args, *targets] if explicit else targets)
