"""How the AI writes the commit messages of a project: the mode and the written style in its settings.

The style is kept while the mode is default; it counts only when the mode is custom and there is text in it. Whoever
asks for the work, a commit follows the style of the project it goes into.
"""
from __future__ import annotations

import logging
from typing import Any, Optional

from flowgate.shared import commit_style
from flowgate.workspace.project.repository import projects

_log = logging.getLogger(__name__)

MODE, STYLE = FIELDS = projects.COMMIT_MESSAGE_COLUMNS
DEFAULT, CUSTOM = MODES = ("default", "custom")


def fields_of(row: Optional[dict]) -> dict:
    """The two fields of a settings row; the default for a missing row, an empty value and an unknown mode."""
    row = row or {}
    return {MODE: row.get(MODE) if row.get(MODE) in MODES else DEFAULT, STYLE: str(row.get(STYLE) or "")}


def check(fields: dict[str, Any]) -> None:
    """Raise ValueError for a value that may not be saved. A field that was not sent is not judged."""
    if MODE in fields and fields[MODE] not in MODES:
        raise ValueError(f"{MODE} must be one of: {', '.join(MODES)}")
    if STYLE not in fields:
        return
    style = fields[STYLE]
    if not isinstance(style, str):
        raise ValueError(f"{STYLE} must be a string")
    if len(style) > commit_style.STYLE_MAX:
        raise ValueError(f"{STYLE} must be at most {commit_style.STYLE_MAX} characters")
    if commit_style.has_control(style):
        raise ValueError(f"{STYLE} must not contain control characters")


def style_for_commit(project_id: Optional[str]) -> str:
    """The style the AI writes the commit messages of the project in, or "" for the default. Never raises: a setting
    that cannot be read must stop neither an AI call nor a commit."""
    if not project_id:
        return ""
    try:
        saved = fields_of(projects.get_settings(project_id))
    except Exception:  # noqa: BLE001
        _log.warning("commit message style unavailable; using the default (project_id=%s)", project_id, exc_info=True)
        return ""
    return saved[STYLE].strip() if saved[MODE] == CUSTOM else ""
