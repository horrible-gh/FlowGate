"""Work-plan to sequence: the numeric parameters, the fixed sets, and the note and provider checks.

Moved out of ``sequence`` unchanged; ``sequence`` imports every name back, so callers keep importing from there.
"""
from __future__ import annotations

import logging
from typing import Any, Optional

from flowgate.workspace.document.repository.document_type_labels import get_type_name
from flowgate.workspace.document.core.constants import (
    STEP_NOTE_MAX_CHARS,
    WORK_PLAN_STEP_TYPES,
)
from flowgate.flow.workflow.decision.service import AUTO_REPORT_MAP
from flowgate.flow.workplan.plan.service import PROVIDER_ID_PATTERN

# The logger keeps the name of the module these functions were moved from, so log records do not change.
_log = logging.getLogger("flowgate.flow.workplan.plan.sequence")

# ── numeric parameters ──────────────────────────────────────────
# the value is read from the canonical one in documents.constants. The name
# is kept so existing callers (tests included) can still ask via wpseq.NOTE_MAX_CHARS.
NOTE_MAX_CHARS = STEP_NOTE_MAX_CHARS
PROVIDER_NAME_MAX_CHARS = 191
POUR_ROWS_MAX = 100
UNDO_DEPTH = 1
PLACEABLE_MIN = 1

# ── fixed sets ──────────────────────────────────────────────────
PLACEABLE_TYPES = WORK_PLAN_STEP_TYPES
# AUTO_ROW_MAP is not a second copy of the instruction→report pairing: the earlier implementation requires one
# side to be the original and the other to read it, because a drift between the two would make
# the rows we pour differ from the rows the save path writes.
AUTO_ROW_MAP = dict(AUTO_REPORT_MAP)
INSTRUCTION_TYPES = frozenset(AUTO_ROW_MAP)
AUTO_ROW_TYPES = frozenset(AUTO_ROW_MAP.values())
SERVER_ASSEMBLED_TYPES = frozenset({"TSR"})

MODES = ("append", "replace_after")

_CONTROL_CHARS = {chr(code) for code in range(0x20)} | {chr(0x7F)}


class InvalidMode(ValueError):
    """The caller asked for a mode that is neither append nor replace_after."""


class NoteTooLong(ValueError):
    """The one-line note being saved exceeds the cap.

    The old behaviour was a silent truncation: a user could save 1,000 characters and only 200
    survived, while the screen reported success. It now rejects instead of truncating, carrying
    the fact in the same shape the work-plan save already uses for ``note_too_long`` (code + max + actual length).
    """

    code = "note_too_long"

    def __init__(self, length: int, max_chars: int = NOTE_MAX_CHARS):
        super().__init__(f"note_too_long:{length}>{max_chars}")
        self.length = int(length)
        self.max_chars = int(max_chars)


def _int(value: Any, default: Optional[int] = None) -> Optional[int]:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def label_of(code: str, locale: str = "ko") -> str:
    return get_type_name(code, locale) or code


# ── the earlier implementation ───────────────────────────────────────────────────────────────

def normalize_note(raw: Any, *, strict: bool = False) -> str:
    """Trim a step note down to what a sequence row may carry.

    "Absent" and "empty string" are not distinguished: both come back as "". Keeping the
    distinction would flip the stored value on every save round-trip for no visible gain.

    **no silent truncation.** The old implementation dropped characters past
    the cap without a word and the save appeared to succeed. Nothing is truncated now:

    * ``strict=True`` (the save path) raises :class:`NoteTooLong` and rejects past the cap.
    * ``strict=False`` (display paths such as reads and prompt assembly) returns it as is. A
      reader must not blow up over legacy data, and a read that shrinks the value would be the
      same kind of silent loss.
    """
    if raw is None or not isinstance(raw, str):
        return ""
    text = "".join(ch for ch in raw if ch not in _CONTROL_CHARS)
    text = text.strip()
    if strict and len(text) > NOTE_MAX_CHARS:
        raise NoteTooLong(len(text))
    return text


def normalize_provider(raw_id: Any, raw_name: Any) -> tuple[Optional[str], Optional[str]]:
    """Normalize a provider pair read from a plan or an existing sequence row."""
    provider_id = None
    if isinstance(raw_id, str):
        provider_id = "".join(ch for ch in raw_id if ch not in _CONTROL_CHARS).strip() or None
    provider_name = None
    if isinstance(raw_name, str):
        provider_name = "".join(ch for ch in raw_name if ch not in _CONTROL_CHARS).strip() or None
        if provider_name:
            provider_name = provider_name[:PROVIDER_NAME_MAX_CHARS]
    if provider_id is None:
        if provider_name:
            _log.warning("dropping workflow sequence provider name without an id")
        return None, None
    if not PROVIDER_ID_PATTERN.fullmatch(provider_id):
        _log.warning("dropping malformed workflow sequence provider id: %r", raw_id)
        return None, None
    return provider_id, provider_name


def _provider_unavailable(provider_id: Optional[str], provider_view: Any) -> bool:
    """Would the apply path refuse this id?

    Deliberately the same condition, word for word, as
    ``work_plan_apply_service._usable_provider``: an id the registry does not know, or a
    row switched off through either flag. Pouring used to check only the id *format*, so
    the same unregistered id sailed through the pour screen, landed in the sequence, and
    was stopped only later on apply. The two paths disagreeing IS the defect, so they are
    written to the one rule here.

    Fail-open on purpose. ``provider_view`` follows the three-valued contract
    ``workflow_decision_service.provider_view_of`` returns: with no view, or a view that
    could not be read (``readable`` is not True), nothing is refused. "The settings were
    unreadable" is not a reason to erase what a person chose.
    """
    if provider_id is None:
        return False
    if not isinstance(provider_view, dict) or provider_view.get("readable") is not True:
        return False
    row = (provider_view.get("providers") or {}).get(str(provider_id))
    if row is None:
        return True
    return row.get("enabled", True) is False or row.get("is_enabled", True) is False


def resolve_step_provider(
    step: dict, plan: dict, *, provider_view: Optional[dict] = None,
) -> tuple[Optional[str], Optional[str]]:
    provider_id = step.get("provider_id")
    provider_name = step.get("provider_display_name")
    if provider_id and not provider_name:
        for candidate in plan.get("provider_candidates") or []:
            if candidate.get("provider_id") == provider_id:
                provider_name = candidate.get("display_name")
                break
    provider_id, provider_name = normalize_provider(provider_id, provider_name)
    # After the format check, never before it: a malformed id must keep being reported as
    # malformed rather than as "not registered".
    if _provider_unavailable(provider_id, provider_view):
        _log.warning("dropping unregistered workflow sequence provider id: %r", provider_id)
        return None, None
    return provider_id, provider_name
