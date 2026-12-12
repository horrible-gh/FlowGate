"""System environment values saved on the System > Server start settings screen.

The screen cannot change the environment of a running process, and the values it holds
(port, folders, keys) are read before the database is reachable. So a save goes to one small
``KEY=value`` file and ``apply()`` puts that file into ``os.environ`` when the server starts,
over whatever ``.env`` or the service definition supplied. A saved value therefore applies
after a restart.

Standard library only: ``stg.py`` and ``config.py`` call ``apply()`` before anything else is
imported.
"""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

FILE_NAME = ".env.startup"
CONTAINER_FILE_NAME = ".flowgate-startup.env"
PATH_ENV = "FLOWGATE_STARTUP_ENV_FILE"

_path: Path | None = None
_applied = False


def in_container() -> bool:
    return os.path.exists("/.dockerenv")


def path() -> Path:
    """Where the file lives. Decided once per process (before ``apply`` changes the environment):
    next to ``.env``, or -- in a container, whose image folder is not kept -- on the data volume."""
    global _path
    if _path is None:
        explicit = (os.environ.get(PATH_ENV) or "").strip()
        if explicit:
            _path = Path(explicit)
        elif in_container():
            _path = Path((os.environ.get("FLOWGATE_STORAGE_DIR") or "/data").strip()) / CONTAINER_FILE_NAME
        else:
            _path = Path(__file__).resolve().parent / FILE_NAME
    return _path


def read() -> dict[str, str]:
    """The saved values ({} when there is no file or it cannot be read)."""
    try:
        text = path().read_text(encoding="utf-8")
    except OSError:
        return {}
    values: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        if key:
            values[key] = value.strip()
    return values


def write(values: dict[str, str]) -> None:
    """Replace the file in one step (a crash leaves the old file, never half of the new one)."""
    for key, value in values.items():
        if "\n" in value or "\r" in value or "=" in key or not key.strip():
            raise ValueError(f"unusable startup value for {key!r}")
    target = path()
    target.parent.mkdir(parents=True, exist_ok=True)
    body = "# Written by FlowGate (System > Server start settings). Applied when the server starts.\n"
    body += "".join(f"{key}={value}\n" for key, value in sorted(values.items()))
    handle, temp_name = tempfile.mkstemp(prefix=target.name + ".", dir=str(target.parent))
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(body)
        try:
            os.chmod(temp_name, 0o600)          # the file can hold keys
        except OSError:
            pass
        os.replace(temp_name, target)
    except BaseException:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise


def update(changes: dict[str, str | None]) -> dict[str, str]:
    """Merge ``changes`` into the file (None removes a key). Returns the saved values."""
    values = read()
    for key, value in changes.items():
        if value is None:
            values.pop(key, None)
        else:
            values[key] = value
    write(values)
    return values


def apply() -> None:
    """Put the saved values into ``os.environ`` (once per process; not under TESTING=1)."""
    global _applied
    if _applied:
        return
    _applied = True
    if os.environ.get("TESTING") == "1":
        return
    for key, value in read().items():
        os.environ[key] = value
