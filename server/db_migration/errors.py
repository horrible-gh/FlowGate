"""What stops a migration. ``exit_code`` is the status the process that gives up should end with."""
from __future__ import annotations

from typing import Any, Sequence

from db_migration.target import EXIT_WRONG_TARGET

EXIT_TRY_AGAIN = 1
# The service unit does not restart after this one.
EXIT_NEEDS_PERSON = EXIT_WRONG_TARGET


class MigrationError(RuntimeError):
    exit_code = EXIT_NEEDS_PERSON


class DatabaseUnavailable(MigrationError):
    """No connection, or it was lost or kept waiting while reading."""

    exit_code = EXIT_TRY_AGAIN


class LockTimeout(MigrationError):
    """Another process held the migration lock for the whole waiting time."""

    exit_code = EXIT_TRY_AGAIN


class UnreadableDatabase(MigrationError):
    """The database answered, but not what is needed to judge it."""


class RevisionFolderError(MigrationError):
    """The revision files of this version cannot be used."""


class BackupError(MigrationError):
    """No usable backup, so nothing was applied."""


class NewForeignKeyViolations(MigrationError):
    """A revision left rows without their parent that were not so before it."""

    def __init__(self, message: str, violations: Any):
        super().__init__(message)
        self.violations = violations


class RevisionFailed(MigrationError):
    """``revision`` failed (None: before the first one); the ones in ``applied`` stay applied."""

    def __init__(self, message: str, revision: "str | None", applied: Sequence[Any]):
        super().__init__(message)
        self.revision = revision
        self.applied = tuple(applied)


def driver_message(error: BaseException) -> str:
    """The driver's own text; SQLAlchemy's adds the statement."""
    original = getattr(error, "orig", None) or error
    return f"{type(original).__name__}: {str(original).strip()}"
