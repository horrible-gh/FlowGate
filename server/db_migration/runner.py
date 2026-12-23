"""Applying the revisions with Alembic."""
from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator

from alembic.runtime.environment import EnvironmentContext
from alembic.script import ScriptDirectory
from sqlalchemy.engine import Engine

from db_migration.backup import back_up, prune_backups
from db_migration.engine import create_migration_engine
from db_migration.errors import RevisionFailed, driver_message
from db_migration.foreign_keys import ViolationGuard
from db_migration.revisions import SCRIPT_LOCATION, alembic_config
from db_migration.state import Judgement, State
from db_migration.target import SQLITE

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class AppliedRevision:
    revision: str
    seconds: float


@dataclass(frozen=True)
class Applied:
    revisions: tuple[AppliedRevision, ...]
    backup: "Path | None" = None


def apply_revisions(judgement: Judgement, location: "str | os.PathLike[str]" = SCRIPT_LOCATION) -> Applied:
    """Bring a ``BEHIND`` or ``EMPTY`` database to the head it was judged against. The caller holds the lock.

    A SQLite database that is behind is backed up first; its old backups go once the head is reached.
    """
    if judgement.state not in (State.BEHIND, State.EMPTY):
        raise ValueError(f"nothing to apply to a database that is {judgement.state.name}")
    target, goal = judgement.target, judgement.head
    log.info("%s: %s -> %s", target.describe(), judgement.version or "empty", goal)
    saved = back_up(target.path, goal) if target.kind == SQLITE and judgement.state is State.BEHIND else None
    applied = run_revisions(create_migration_engine(target), goal, location)
    if saved is not None:
        try:
            prune_backups(target.path, goal)
        except OSError as error:
            log.warning("old backups of %s could not be removed: %s", target.path, error)
    return Applied(tuple(applied), saved)


def run_revisions(engine: Engine, goal: str,
                  location: "str | os.PathLike[str]" = SCRIPT_LOCATION) -> list[AppliedRevision]:
    """Run what is missing up to ``goal``, each revision in its own transaction. Raises ``RevisionFailed``."""
    applied: list[AppliedRevision] = []
    running: "str | None" = None
    config = alembic_config(location, engine=engine)

    def steps(current: Any, _context: Any) -> Iterator[Any]:
        nonlocal running
        # Alembic asks for the next step after it committed the one before.
        for step in script._upgrade_revs(goal, current):
            running, started = step.revision.revision, time.monotonic()
            if step.from_revisions and engine.dialect.name != "sqlite" \
                    and getattr(step.revision.module, "rollback", "restore") != "code_ok":
                log.warning("%s: going back to an earlier version needs a backup made before this revision", running)
            yield step
            applied.append(AppliedRevision(running, time.monotonic() - started))
            log.info("applied %s in %.2fs", running, applied[-1].seconds)
        running = None

    try:
        script = ScriptDirectory.from_config(config)
        if engine.dialect.name == "sqlite":
            with engine.connect() as connection:
                config.attributes["on_version_apply"] = ViolationGuard(connection.connection.driver_connection).check
        with EnvironmentContext(config, script, fn=steps, destination_rev=goal):
            script.run_env()
    except Exception as error:   # a revision is code and can fail in any way
        failed = f"Revision {running} failed" if running else "The revisions could not be run"
        log.error("%s: %s", failed, driver_message(error))
        raise RevisionFailed(f"{failed} ({driver_message(error)})", running, applied) from error
    return applied
