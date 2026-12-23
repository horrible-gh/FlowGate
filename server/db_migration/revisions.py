"""The revision files of this version of the code; no database is involved."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from alembic.config import Config
from alembic.script import ScriptDirectory

from db_migration.errors import RevisionFolderError

SCRIPT_LOCATION = Path(__file__).resolve().parents[1] / "sql" / "migrations" / "alembic"


@dataclass(frozen=True)
class Revisions:
    heads: tuple[str, ...]
    known: frozenset[str]


def alembic_config(location: "str | os.PathLike[str]" = SCRIPT_LOCATION, **attributes: Any) -> Config:
    """What Alembic's own commands take. ``env.py`` needs ``engine`` and accepts ``on_version_apply``."""
    config = Config(attributes=attributes)
    config.set_main_option("script_location", str(location).replace("%", "%%"))
    return config


def read_revisions(location: "str | os.PathLike[str]" = SCRIPT_LOCATION) -> Revisions:
    try:
        script = ScriptDirectory.from_config(alembic_config(location))
        heads = tuple(sorted(script.get_heads()))
        known = frozenset(revision.revision for revision in script.walk_revisions())
    except Exception as error:   # a revision file is code and can fail in any way
        raise RevisionFolderError(f"The revisions in {location} cannot be read "
                                  f"({type(error).__name__}: {error})") from error
    if not heads:
        raise RevisionFolderError(f"There is no revision in {location}")
    return Revisions(heads, known)
