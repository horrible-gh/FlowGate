"""Where the server keeps the records of a storage root: message images, audio and texts, attachment requests and
commit reflections.

They are under ``records/<kind>/``. Older ones are under ``work/_<kind>/``, with the same folders and file names
below it, until ``_tools/records_migrate.py`` moves them. New files are written under ``records/`` only; a read takes
the file under ``records/`` and otherwise the older one; a removal takes both, the older one first.
"""
from __future__ import annotations

import os
from pathlib import Path

MESSAGE_IMAGES = "message_images"
MESSAGE_AUDIO = "message_audio"
MESSAGE_TEXTS = "message_texts"
ATTACHMENT_REQUESTS = "attachment_requests"
COMMIT_REFLECTIONS = "commit_reflections"
KINDS = (MESSAGE_IMAGES, MESSAGE_AUDIO, MESSAGE_TEXTS, ATTACHMENT_REQUESTS, COMMIT_REFLECTIONS)


def folder(root: Path, kind: str) -> Path:
    return Path(root) / "records" / kind


def older_folder(root: Path, kind: str) -> Path:
    return Path(root) / "work" / f"_{kind}"


def locations(root: Path, kind: str, *parts: str) -> tuple[Path, Path]:
    """``(records path, older path)`` of one record."""
    return folder(root, kind).joinpath(*parts), older_folder(root, kind).joinpath(*parts)


def pick(current: Path, older: Path) -> Path:
    """The path to read. Anything at ``current``, a link too, counts as there, so it is never passed over."""
    return older if not os.path.lexists(current) and os.path.lexists(older) else current
