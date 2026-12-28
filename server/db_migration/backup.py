"""Copies of a SQLite database made before it is changed."""
from __future__ import annotations

import logging
import os
import re
import sqlite3
import stat
from contextlib import closing, suppress
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, NamedTuple

from db_migration.engine import SQLITE_WAIT_SECONDS, sqlite_address
from db_migration.errors import BackupError, driver_message

log = logging.getLogger(__name__)

RECENT_BACKUPS = 3
_MOVES = os.name == "nt"   # publishing takes the temporary name away; elsewhere it adds a second name
_NAME = re.compile(r"\.before-(?P<goal>.+)-(?P<made>\d{8}T\d{12}Z)\.bak(?P<partial>\.partial.*)?")


class Backup(NamedTuple):
    made: str        # UTC, sorts by time
    goal: str
    path: Path


def back_up(path: str, goal: str, moment: "datetime | None" = None) -> Path:
    """Copy the database at ``path`` to ``<path>.before-<goal>-<moment>.bak`` and check the copy.

    An existing file is never replaced, and a copy that is not finished never has that name. A name that is
    taken, also at the last moment, makes the backup use the next microsecond.
    """
    moment = moment or datetime.now(timezone.utc)
    partial: "Path | None" = None   # only while the temporary name is this call's
    try:
        partial = _first_free(path, goal, moment, ".partial", _create)
        _copy(path, partial)
        os.chmod(partial, stat.S_IMODE(os.stat(path).st_mode))
        saved = _first_free(path, goal, moment, "", lambda name: _publish(partial, name))
        if _MOVES:
            partial = None   # the rename freed the name: what is there now is another call's
    except (OSError, sqlite3.Error, BackupError) as error:
        raise BackupError(f"The backup of {path} failed ({driver_message(error)})") from error
    finally:
        if partial is not None:
            for suffix in ("-journal", "-wal", "-shm", ""):   # the name itself goes last
                with suppress(OSError):   # prune_backups deletes what stays behind
                    Path(f"{partial}{suffix}").unlink(missing_ok=True)
    log.info("backup of %s: %s", path, saved)
    return saved


def _first_free(path: str, goal: str, moment: datetime, suffix: str, take: Callable[[Path], None]) -> Path:
    """The first name from ``moment`` on that ``take`` gets; it raises ``FileExistsError`` for a taken one."""
    while True:
        name = Path(f"{path}.before-{goal}-{moment:%Y%m%dT%H%M%S%fZ}.bak{suffix}")
        try:
            take(name)
            return name
        except FileExistsError:
            moment += timedelta(microseconds=1)


def _create(name: Path) -> None:
    os.close(os.open(name, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))


def _publish(partial: Path, saved: Path) -> None:
    """Give the finished copy its name in one step that fails when the name is taken."""
    if _MOVES:
        os.rename(partial, saved)
    else:
        os.link(partial, saved)   # os.rename would replace the file there


def _copy(path: str, partial: Path) -> None:
    with closing(sqlite3.connect(sqlite_address(path, "rw"), uri=True, timeout=SQLITE_WAIT_SECONDS)) as source, \
            closing(sqlite3.connect(partial)) as copy:
        # backup() itself waits without end for a locked database; this read gives up.
        source.execute("BEGIN")
        source.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()
        source.backup(copy)
        source.rollback()
        problems = [row[0] for row in copy.execute("PRAGMA integrity_check")]
        if problems != ["ok"]:
            raise BackupError(f"integrity check: {problems[0]}")


def _files(path: str) -> list[tuple[re.Match, Path]]:
    folder, name = os.path.split(path)
    found = [(_NAME.fullmatch(entry[len(name):]), Path(folder, entry))
             for entry in os.listdir(folder or ".") if entry.startswith(name)]
    return [(match, file) for match, file in found if match]


def list_backups(path: str) -> list[Backup]:
    """The backups of the database at ``path``, oldest first."""
    return sorted(Backup(match["made"], match["goal"], file) for match, file in _files(path) if not match["partial"])


def prune_backups(path: str, goal: str) -> list[Path]:
    """Keep the first backup made for ``goal`` and the most recent ones; delete the others and unfinished copies.

    Only after ``goal`` is reached: until then the first backup is the way back.
    """
    backups = list_backups(path)
    keep = {backup.path for backup in backups[-RECENT_BACKUPS:]}
    keep.update(backup.path for backup in [b for b in backups if b.goal == goal][:1])
    removed = [file for _match, file in _files(path) if file not in keep]
    for file in removed:
        file.unlink()
        log.info("old backup removed: %s", file)
    return removed
