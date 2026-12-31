"""Agent program files a signed-in person may download.

The six targets are fixed. A file is served from
``<storage root>/agent-programs/<target>/<file>`` (the folder layout of the Agent
build bundle), and a path is built only from this table, never from a request value.
The build files are put there by the operator; they are not part of the source.
"""
from __future__ import annotations

from pathlib import Path

from flowgate.infra.storage.paths import get_storage_root

PROGRAMS = {
    "windows-amd64": "flowgate-agent.exe",
    "windows-arm64": "flowgate-agent.exe",
    "darwin-arm64": "flowgate-agent",
    "darwin-amd64": "flowgate-agent",
    "linux-amd64": "flowgate-agent",
    "linux-arm64": "flowgate-agent",
}


def program_file(target: str) -> Path | None:
    """The file of ``target``, or None for an unknown target or a file that is not there."""
    filename = PROGRAMS.get(target)
    if filename is None:
        return None
    path = get_storage_root() / "agent-programs" / target / filename
    return path if path.is_file() else None


def list_programs() -> list[dict]:
    """The targets whose file exists, with the size read from the file."""
    found = []
    for target, filename in PROGRAMS.items():
        path = program_file(target)
        if path is not None:
            found.append({"target": target, "filename": filename, "size": path.stat().st_size})
    return found
