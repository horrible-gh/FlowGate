#!/usr/bin/env python
"""Make the file of a new database revision. No database is involved.

Run it in ``server/``::

    python tools/new_db_revision.py add_user_note
    python tools/new_db_revision.py --merge

``--merge`` joins two heads with a revision that changes nothing.
"""
from __future__ import annotations

import argparse
import os
import re
import secrets
import sys
from datetime import datetime
from pathlib import Path

SERVER = Path(__file__).resolve().parents[1]
if str(SERVER) not in sys.path:
    sys.path.insert(0, str(SERVER))

from alembic.script import ScriptDirectory  # noqa: E402
from alembic.util import CommandError  # noqa: E402

from db_migration.errors import MigrationError, RevisionFolderError  # noqa: E402
from db_migration.revisions import SCRIPT_LOCATION, alembic_config, read_revisions  # noqa: E402

MAX_NAME = 80
NAME = re.compile(rf"[a-z][a-z0-9_]{{0,{MAX_NAME - 1}}}")


def create_revision(name: str, location: "str | os.PathLike[str]" = SCRIPT_LOCATION) -> Path:
    if not NAME.fullmatch(name):
        raise ValueError(f"{name!r} is not a name of lowercase English letters, digits and _ "
                         f"(a letter first, at most {MAX_NAME})")
    heads = read_revisions(location).heads
    if len(heads) > 1:
        raise RevisionFolderError(f"There are {len(heads)} heads: {', '.join(heads)}. Merge them first with --merge.")
    return _write(name, heads, location)


def merge_heads(location: "str | os.PathLike[str]" = SCRIPT_LOCATION) -> Path:
    heads = read_revisions(location).heads
    if len(heads) == 1:
        raise RevisionFolderError(f"There is only one head, {heads[0]}: nothing to merge.")
    return _write("merge", heads[:2], location)


def _write(name: str, after: tuple[str, ...], location: "str | os.PathLike[str]") -> Path:
    config = alembic_config(location)
    config.set_main_option("truncate_slug_length", str(MAX_NAME))
    version = f"{datetime.now():%Y%m%d_%H%M}_{secrets.token_hex(2)}"
    script = ScriptDirectory.from_config(config).generate_revision(version, name.replace("_", " "), head=after)
    return Path(script.path)


def main(arguments: "list[str] | None" = None, location: "str | os.PathLike[str]" = SCRIPT_LOCATION) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    kind = parser.add_mutually_exclusive_group(required=True)
    kind.add_argument("name", nargs="?", help="what the revision does, such as add_user_note")
    kind.add_argument("--merge", action="store_true", help="join two heads")
    options = parser.parse_args(arguments)
    try:
        if options.merge:
            merge_heads(location)
        else:
            create_revision(options.name, location)
    except (ValueError, MigrationError, CommandError, OSError) as error:
        print(f"[!] {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
