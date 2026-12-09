"""Per-user, non-chat UI settings — the finished-card retention, the
Designer's three dock sizes (see "Designer dock sizes" below), its taskbar style and its
six font size values (see "Designer font size" below).

Three things live here and nowhere else:

* **The numbers.** the earlier implementation is the single source of truth for the nine values a user
  may pick and for the default.  No screen and no schema (DB0004 §0-2) restates them;
  the GET/PATCH envelope ships the domain so the settings screen draws the server's list
  instead of holding a copy that eventually disagrees.
* **Reading.**  ``resolve_ui_settings`` is the only reader.  Two readers with two
  different repairs would show one value on the screen and apply another.
* **Saving.**  ``save_ui_settings`` validates, writes the sent fields only, and answers
  with a *fresh read* rather than an echo, so a value the server had to repair is on the
  screen immediately.

Two traps are worth naming because both are easy to reintroduce:

``-1`` is a full member of the domain ("never expires"), not a lower bound.  The
normalizer is therefore a **membership test**, never a range clamp — a clamp would
quietly turn the choice somebody made into 30 minutes.

And the direction of forgiveness is asymmetric on purpose: a value
*arriving* in a PATCH is refused with a 422, but a value already *sitting* in storage
is quietly replaced by the default on the way out and the call proceeds.  A setting must
never be able to stop finished cards from working.
"""
from __future__ import annotations

import logging
from typing import Any, Optional

from flowgate.account.settings.repository import user_designer_layout as designer_layout_store
from flowgate.account.settings.repository import user_ui_settings as ui_settings_store
from flowgate.account.settings.repository import user_designer_theme as designer_theme_store
from flowgate.account.settings.repository import user_designer_font_scale as font_scale_store
from flowgate.account.settings.repository import user_designer_view as designer_view_store
from flowgate.infra.db.connection import now_iso
from flowgate.workspace.voice import preferences as voice_preferences

_log = logging.getLogger(__name__)

# ── the earlier implementation numeric parameters ───────────────────────────────────────────
# The closed list, in the order the screen draws it.  -1 = never expires,
# 0 = no finished card at all; the rest are minutes.
RETENTION_DOMAIN_MINUTES = (-1, 0, 30, 60, 120, 180, 360, 720, 1440)
RETENTION_DEFAULT_MINUTES = -1
RETENTION_NEVER = -1
RETENTION_IMMEDIATE = 0

# ── the earlier implementation identifiers ──────────────────────────────────────────────────
# The stored column name, the response field name and the client type's key are all this
# one string.  A translation table between layers is the accident, not the safeguard.
RETENTION_FIELD = "ai_finished_card_retention_minutes"

# ── Designer dock sizes ─────────────────────────────────────────────────────
# Left panel width, right panel width and bottom panel height of the Designer, in px.
# Unlike the retention these are ranges, not a closed list: the minimum is the smallest
# size the screen lets a panel be dragged to, the maximum only keeps nonsense out.  The
# screen shows a stored size smaller when the window has no room for it and never writes
# that smaller size back, so no "fits the window" rule belongs here.
#
# They live in their own table (migration 206).  ``is_default`` therefore keeps meaning
# "never chose a retention": dragging a panel does not create the retention row.
DESIGNER_LEFT_WIDTH_FIELD = "designer_left_width"
DESIGNER_RIGHT_WIDTH_FIELD = "designer_right_width"
DESIGNER_BOTTOM_HEIGHT_FIELD = "designer_bottom_height"
DESIGNER_SIZE_MAX = 4000

# field -> (stored column, default, minimum, maximum)
DESIGNER_SIZE_FIELDS = {
    DESIGNER_LEFT_WIDTH_FIELD: ("left_width", 280, 200, DESIGNER_SIZE_MAX),
    DESIGNER_RIGHT_WIDTH_FIELD: ("right_width", 300, 240, DESIGNER_SIZE_MAX),
    DESIGNER_BOTTOM_HEIGHT_FIELD: ("bottom_height", 320, 160, DESIGNER_SIZE_MAX),
}

# Validation order is fixed so a request with several bad fields always reports the same
# one.
TASKBAR_STYLE_FIELD = "designer_taskbar_style"
TASKBAR_STYLE_DOMAIN = ("flowgate", "modern", "dock", "classic")
TASKBAR_STYLE_DEFAULT = "flowgate"

# ── Designer font size ─────────────────────────────────────────────────────
# The Preferences window's six rows: overall and the chat / document / panel / code / terminal areas, in percent. A
# closed list like the retention (membership, never a clamp); the screen draws the list from ``domain()``. They live in
# their own table (migration 226) so a font size never creates the retention row.
FONT_SCALE_DOMAIN = (85, 90, 100, 110, 120, 135, 150)
FONT_SCALE_DEFAULT = 100
# field -> stored column
FONT_SCALE_FIELDS = {
    "designer_font_scale_all": "scale_all",
    "designer_font_scale_chat": "scale_chat",
    "designer_font_scale_document": "scale_document",
    "designer_font_scale_panel": "scale_panel",
    "designer_font_scale_code": "scale_code",
    "designer_font_scale_terminal": "scale_terminal",
}
# ── Designer tab visibility and start density ───────────────────────────────
# The Preferences window's show-tabs / layout-density tabs. Each of the five tabs has its own boolean ("hidden", default False = shown),
# so no list-valued field is needed; the start density is a closed list like the retention (membership, never a clamp).
# ``freeform`` is the server's name for the Designer's "free" density (no card step). They live in their own table
# (migration 227) so hiding a tab or choosing a density never creates the retention row.
TAB_HIDDEN_DEFAULT = False
# field -> stored column
TAB_HIDDEN_FIELDS = {
    "designer_tab_hidden_project": "hide_project",
    "designer_tab_hidden_file": "hide_file",
    "designer_tab_hidden_palette": "hide_palette",
    "designer_tab_hidden_conversation": "hide_conversation",
    "designer_tab_hidden_git": "hide_git",
}
START_DENSITY_FIELD = "designer_start_density"
START_DENSITY_DOMAIN = ("wide", "normal", "narrow", "freeform")
START_DENSITY_DEFAULT = "normal"
START_DENSITY_COLUMN = "start_density"
# ── Designer right-hand tab order and floating tabs ─────────────────────────
# The right dock's four tools are conversation / palette / git / file. Two comma-joined strings on the same row (migration
# 228): the order of the tabs (all four keys exactly once) and the tools taken out into floating windows (a duplicate-free
# subset, empty allowed, stored in RIGHT_TAB_KEYS order). A string, not a list, so no whitespace is tolerated and a stored
# value that breaks the rule reads back as the default (membership, never a repair of the contents).
RIGHT_TAB_KEYS = ("conversation", "palette", "git", "file")
RIGHT_TAB_ORDER_FIELD = "designer_right_tab_order"
RIGHT_TAB_FLOATING_FIELD = "designer_right_tab_floating"
RIGHT_TAB_ORDER_DEFAULT = ",".join(RIGHT_TAB_KEYS)
RIGHT_TAB_FLOATING_DEFAULT = "file"
# field -> stored column
RIGHT_TAB_FIELDS = {
    RIGHT_TAB_ORDER_FIELD: "right_tab_order",
    RIGHT_TAB_FLOATING_FIELD: "right_tab_floating",
}
RIGHT_TAB_DEFAULTS = {
    RIGHT_TAB_ORDER_FIELD: RIGHT_TAB_ORDER_DEFAULT,
    RIGHT_TAB_FLOATING_FIELD: RIGHT_TAB_FLOATING_DEFAULT,
}
# field -> stored column, for everything the user_designer_view row holds.
DESIGNER_VIEW_FIELDS = {**TAB_HIDDEN_FIELDS, START_DENSITY_FIELD: START_DENSITY_COLUMN, **RIGHT_TAB_FIELDS}
# The font and view fields come last so the field an existing multi-field request reports stays the same.
PATCH_FIELDS = (
    RETENTION_FIELD, *DESIGNER_SIZE_FIELDS, TASKBAR_STYLE_FIELD, *voice_preferences.DEFAULTS, *FONT_SCALE_FIELDS,
    *DESIGNER_VIEW_FIELDS,
)


def resolve_taskbar_style(user_id: Optional[str]) -> str:
    if user_id:
        try:
            row = designer_theme_store.get(user_id)
            value = row.get("taskbar_style") if row else None
            if isinstance(value, str) and value in TASKBAR_STYLE_DOMAIN:
                return value
        except Exception:
            _log.warning("designer theme unavailable; answering default (user_id=%s)", user_id)
    return TASKBAR_STYLE_DEFAULT


class UiSettingsError(ValueError):
    """A PATCH field the server refuses.  Carries the field name so the screen can put
    the message next to the control that is wrong."""

    def __init__(self, field: str, message: str):
        super().__init__(message)
        self.field = field
        self.message = message


def defaults() -> dict:
    """The settings of somebody who has never saved (branch 4).

    ``updated_at`` is None here and NOT NULL in the table on purpose: the null is the
    shape of "there is no row", not the value of a column (DB0004 §2-6).
    """
    return {
        RETENTION_FIELD: RETENTION_DEFAULT_MINUTES,
        **designer_size_defaults(),
        TASKBAR_STYLE_FIELD: TASKBAR_STYLE_DEFAULT,
        **voice_preferences.DEFAULTS,
        **font_scale_defaults(),
        **designer_view_defaults(),
        "updated_at": None,
    }


def domain() -> dict:
    """The choices the response carries so no screen holds its own copy.

    The retention is a list of choices; a Designer size is a ``{"min", "max"}`` range.
    """
    return {
        RETENTION_FIELD: list(RETENTION_DOMAIN_MINUTES),
        TASKBAR_STYLE_FIELD: list(TASKBAR_STYLE_DOMAIN),
        "voice_action": ["text", "audio"],
        "voice_realtime": [False, True],
        **{
            field: {"min": minimum, "max": maximum}
            for field, (_column, _default, minimum, maximum) in DESIGNER_SIZE_FIELDS.items()
        },
        **{field: list(FONT_SCALE_DOMAIN) for field in FONT_SCALE_FIELDS},
        **{field: [False, True] for field in TAB_HIDDEN_FIELDS},
        START_DENSITY_FIELD: list(START_DENSITY_DOMAIN),
        **{field: list(RIGHT_TAB_KEYS) for field in RIGHT_TAB_FIELDS},
    }


def font_scale_defaults() -> dict:
    """The Designer font size of somebody who never changed it (100 everywhere)."""
    return {field: FONT_SCALE_DEFAULT for field in FONT_SCALE_FIELDS}


def normalize_font_scale(value: Any) -> int:
    """Repair a stored font size on the way out: anything outside the closed list is the default."""
    if value is None or isinstance(value, bool) or not isinstance(value, int):
        return FONT_SCALE_DEFAULT
    return value if value in FONT_SCALE_DOMAIN else FONT_SCALE_DEFAULT


def read_font_scales(user_id: Optional[str]) -> tuple[dict, bool]:
    """(the six font size values, whether the store could be read).  Never fails and never writes.

    No row and a strange stored value are answers (100); an unreadable store is not: the values are still the
    defaults so nothing stops working, but ``False`` lets the envelope say so (``unavailable``), so the
    Preferences window offers a retry instead of taking 100 as the saved size and drawing it.
    """
    if not user_id:
        return font_scale_defaults(), True
    try:
        row = font_scale_store.get(user_id)
    except Exception:
        _log.warning("designer font scale unavailable; answering defaults (user_id=%s)", user_id)
        return font_scale_defaults(), False
    if row is None:
        return font_scale_defaults(), True
    return {field: normalize_font_scale(row.get(column)) for field, column in FONT_SCALE_FIELDS.items()}, True


def resolve_font_scales(user_id: Optional[str]) -> dict:
    """The six font size values for a user.  Never fails and never writes (the Designer size rule)."""
    return read_font_scales(user_id)[0]


def designer_view_defaults() -> dict:
    """The tab visibility and start density of somebody who never changed them (every tab shown, start at normal)."""
    return {
        **{field: TAB_HIDDEN_DEFAULT for field in TAB_HIDDEN_FIELDS},
        START_DENSITY_FIELD: START_DENSITY_DEFAULT,
        **RIGHT_TAB_DEFAULTS,
    }


def normalize_tab_hidden(value: Any) -> bool:
    """Repair a stored hidden flag on the way out: 0 / 1 (or a bool) mean what they say, anything else is "shown"."""
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    return TAB_HIDDEN_DEFAULT


def normalize_start_density(value: Any) -> str:
    """Repair a stored start density on the way out: anything outside the closed list is the default."""
    if isinstance(value, str) and value in START_DENSITY_DOMAIN:
        return value
    return START_DENSITY_DEFAULT


def parse_right_tab_keys(value: Any) -> Optional[list]:
    """The keys of a comma-joined tab string, or None when it is not one.

    A string of known keys with no duplicates and no stray characters (a space, a trailing comma, an empty
    item).  The empty string is the empty list.  Whether the list is the right size is the caller's rule.
    """
    if not isinstance(value, str):
        return None
    if value == "":
        return []
    keys = value.split(",")
    if any(key not in RIGHT_TAB_KEYS for key in keys) or len(set(keys)) != len(keys):
        return None
    return keys


def canonical_right_tab_order(value: Any) -> Optional[str]:
    """The tab order as stored (all four keys, once each, in the order given), or None when it breaks the rule."""
    keys = parse_right_tab_keys(value)
    if keys is None or len(keys) != len(RIGHT_TAB_KEYS):
        return None
    return ",".join(keys)


def canonical_right_tab_floating(value: Any) -> Optional[str]:
    """The floating tools as stored (a subset, sorted into RIGHT_TAB_KEYS order), or None when it breaks the rule."""
    keys = parse_right_tab_keys(value)
    if keys is None:
        return None
    return ",".join(key for key in RIGHT_TAB_KEYS if key in keys)


def normalize_right_tab_order(value: Any) -> str:
    """Repair a stored tab order on the way out: anything that breaks the rule is the default."""
    return canonical_right_tab_order(value) or RIGHT_TAB_ORDER_DEFAULT


def normalize_right_tab_floating(value: Any) -> str:
    """Repair a stored floating list on the way out: anything that breaks the rule is the default ("" is a valid answer)."""
    canonical = canonical_right_tab_floating(value)
    return RIGHT_TAB_FLOATING_DEFAULT if canonical is None else canonical


def read_designer_view(user_id: Optional[str]) -> tuple[dict, bool]:
    """(the five tab flags and the start density, whether the store could be read).  Never fails and never writes.

    Same contract as ``read_font_scales``: no row and a strange stored value are answers (shown / normal); an unreadable
    store is not — the values are still the defaults so nothing stops working, but ``False`` lets the envelope say so
    (``unavailable``) and the Preferences window offer a retry instead of drawing the defaults as the saved choice.
    """
    if not user_id:
        return designer_view_defaults(), True
    try:
        row = designer_view_store.get(user_id)
    except Exception:
        _log.warning("designer view unavailable; answering defaults (user_id=%s)", user_id)
        return designer_view_defaults(), False
    if row is None:
        return designer_view_defaults(), True
    view = {field: normalize_tab_hidden(row.get(column)) for field, column in TAB_HIDDEN_FIELDS.items()}
    view[START_DENSITY_FIELD] = normalize_start_density(row.get(START_DENSITY_COLUMN))
    view[RIGHT_TAB_ORDER_FIELD] = normalize_right_tab_order(row.get(RIGHT_TAB_FIELDS[RIGHT_TAB_ORDER_FIELD]))
    view[RIGHT_TAB_FLOATING_FIELD] = normalize_right_tab_floating(row.get(RIGHT_TAB_FIELDS[RIGHT_TAB_FLOATING_FIELD]))
    return view, True


def resolve_designer_view(user_id: Optional[str]) -> dict:
    """The tab visibility and start density for a user.  Never fails and never writes."""
    return read_designer_view(user_id)[0]


def designer_size_defaults() -> dict:

    """The Designer sizes of somebody who never dragged a panel (280 / 300 / 320)."""
    return {field: spec[1] for field, spec in DESIGNER_SIZE_FIELDS.items()}


def normalize_designer_size(field: str, value: Any) -> int:
    """Repair a stored Designer size on the way out: outside the range means the default."""
    _column, default, minimum, maximum = DESIGNER_SIZE_FIELDS[field]
    if value is None or isinstance(value, bool) or not isinstance(value, int):
        return default
    if value < minimum or value > maximum:
        return default
    return value


def resolve_designer_sizes(user_id: Optional[str]) -> dict:
    """The three Designer sizes for a user.  Never fails and never writes.

    No row, an unreadable store or a strange stored value all answer the default: a size
    must not be able to stop the settings from being read (the same rule as the retention).
    """
    if not user_id:
        return designer_size_defaults()
    try:
        row = designer_layout_store.get(user_id)
    except Exception:
        _log.warning("designer layout unavailable; answering defaults (user_id=%s)", user_id)
        return designer_size_defaults()
    if row is None:
        return designer_size_defaults()
    return {
        field: normalize_designer_size(field, row.get(spec[0]))
        for field, spec in DESIGNER_SIZE_FIELDS.items()
    }


def normalize_retention_minutes(value: Any) -> int:
    """Repair a stored retention on the way out.

    Membership, not range.  ``-1`` is a legitimate choice and ``bool`` is not an integer
    here: Python would happily let ``True`` through ``isinstance(value, int)`` and then
    compare equal to 1, which is not in the domain anyway — but the explicit rejection
    keeps that accident from depending on the domain's contents.
    """
    if value is None or isinstance(value, bool) or not isinstance(value, int):
        return RETENTION_DEFAULT_MINUTES
    if value not in RETENTION_DOMAIN_MINUTES:
        return RETENTION_DEFAULT_MINUTES
    return value


def resolve_ui_settings(user_id: Optional[str]) -> tuple[dict, bool]:
    """Return (settings, is_default) for a user.

    The repair stays in memory: if reading wrote its correction back, the value that
    caused the trouble would already be gone by the time anybody looked at the table
    (DB0004 §2-4).  Reading also never creates a row — that absence is the answer to
    "has this person ever saved" (DB0004 §5-2).
    """
    settings, is_default, _unavailable = _resolve(user_id)
    return settings, is_default


def _resolve(user_id: Optional[str]) -> tuple[dict, bool, list]:
    """``resolve_ui_settings`` plus the settings fields whose store could not be read (answered with defaults)."""
    if not user_id:
        # Nobody to look up.  Same treatment as somebody who has never saved, rather
        # than a second definition of the default living somewhere else.
        return defaults(), True, []

    # ``is_default`` and ``updated_at`` are the retention row's alone; the Designer sizes
    # come from their own row and do not change either.
    row = ui_settings_store.get(user_id)
    font_scales, font_scales_read = read_font_scales(user_id)
    designer_view, designer_view_read = read_designer_view(user_id)
    unavailable = [] if font_scales_read else list(FONT_SCALE_FIELDS)
    if not designer_view_read:
        unavailable += list(DESIGNER_VIEW_FIELDS)
    sizes = {
        **resolve_designer_sizes(user_id),
        TASKBAR_STYLE_FIELD: resolve_taskbar_style(user_id),
        **voice_preferences.resolve(user_id),
        **font_scales,
        **designer_view,
    }
    if row is None:
        return {**defaults(), **sizes}, True, unavailable

    return {
        RETENTION_FIELD: normalize_retention_minutes(row.get(RETENTION_FIELD)),
        **sizes,
        "updated_at": row.get("updated_at"),
    }, False, unavailable


def resolve_ui_settings_safe(user_id: Optional[str]) -> dict:
    """Settings for callers that must never fail because of a setting.

    A failed lookup here would surface as "the finished cards stopped working", with
    nothing pointing at this table as the cause.  One warning line per call — a stack
    trace would bury the very line that explains it.
    """
    try:
        settings, _is_default = resolve_ui_settings(user_id)
        return settings
    except Exception:
        _log.warning("ui settings unavailable; falling back to defaults (user_id=%s)", user_id)
        return defaults()


def validate_patch(patch: dict) -> None:
    """Raise UiSettingsError on the first bad field, in PATCH_FIELDS order.

    Unknown keys are refused rather than ignored.  Silently dropping one is how "I saved
    it and nothing changed" happens, and that leaves no trace to follow afterwards.
    """
    for key in patch:
        if key not in PATCH_FIELDS:
            raise UiSettingsError(key, f"unknown field: {key}.")

    for field in PATCH_FIELDS:
        if field not in patch:
            continue
        value = patch[field]
        if field == TASKBAR_STYLE_FIELD:
            if not isinstance(value, str) or value not in TASKBAR_STYLE_DOMAIN:
                raise UiSettingsError(field, f"{field} must be one of: {', '.join(TASKBAR_STYLE_DOMAIN)}.")
            continue
        if field in voice_preferences.DEFAULTS:
            if not voice_preferences.valid(field, value):
                raise UiSettingsError(field, f"Invalid {field} value.")
            continue
        if field in TAB_HIDDEN_FIELDS:
            if not isinstance(value, bool):
                raise UiSettingsError(field, f"{field} must be true or false.")
            continue
        if field == START_DENSITY_FIELD:
            if not isinstance(value, str) or value not in START_DENSITY_DOMAIN:
                raise UiSettingsError(field, f"{field} must be one of: {', '.join(START_DENSITY_DOMAIN)}.")
            continue
        if field == RIGHT_TAB_ORDER_FIELD:
            if canonical_right_tab_order(value) is None:
                raise UiSettingsError(
                    field, f"{field} must list each of {RIGHT_TAB_ORDER_DEFAULT} exactly once, comma-separated, without spaces."
                )
            continue
        if field == RIGHT_TAB_FLOATING_FIELD:
            if canonical_right_tab_floating(value) is None:
                raise UiSettingsError(
                    field,
                    f"{field} must be a comma-separated subset of {RIGHT_TAB_ORDER_DEFAULT} without repeats or spaces (empty allowed).",
                )
            continue
        if field in FONT_SCALE_FIELDS:
            if isinstance(value, bool) or not isinstance(value, int) or value not in FONT_SCALE_DOMAIN:
                raise UiSettingsError(
                    field, f"{field} must be one of " + ", ".join(str(v) for v in FONT_SCALE_DOMAIN) + "."
                )
            continue
        if value is None:
            raise UiSettingsError(field, f"{field} must not be null.")
        if isinstance(value, bool) or not isinstance(value, int):
            raise UiSettingsError(field, f"{field} must be an integer.")
        if field in DESIGNER_SIZE_FIELDS:
            _column, _default, minimum, maximum = DESIGNER_SIZE_FIELDS[field]
            if value < minimum or value > maximum:
                raise UiSettingsError(
                    field, f"{field} must be between {minimum} and {maximum}."
                )
            continue
        if value not in RETENTION_DOMAIN_MINUTES:
            # The list comes from §1-1 rather than the sentence, so the message cannot
            # outlive the domain it describes.
            raise UiSettingsError(
                field,
                f"{field} must be one of "
                + ", ".join(str(v) for v in RETENTION_DOMAIN_MINUTES)
                + ".",
            )


def save_ui_settings(user_id: Optional[str], patch: dict) -> dict:
    """Validate, write the sent columns only, and answer with a fresh read.

    An empty patch writes nothing and creates nothing: a defaults row would flip
    ``is_default`` to false for somebody who never chose anything (DB0004 §3-4).
    """
    validate_patch(patch)
    voice_preferences.save(user_id, {key: value for key, value in patch.items() if key in voice_preferences.DEFAULTS})
    # Each field goes to its own row: a size-only patch must not create the retention row
    # (that would flip ``is_default``), and a retention-only patch writes no size.
    retention = {key: value for key, value in patch.items() if key == RETENTION_FIELD}
    sizes = {
        DESIGNER_SIZE_FIELDS[key][0]: value
        for key, value in patch.items()
        if key in DESIGNER_SIZE_FIELDS
    }
    if retention and user_id:
        ui_settings_store.upsert(
            user_id,
            columns=retention,
            unset_columns={RETENTION_FIELD: RETENTION_DEFAULT_MINUTES},
            updated_at=now_iso(),
        )
    if sizes and user_id:
        designer_layout_store.upsert(
            user_id,
            columns=sizes,
            unset_columns={spec[0]: spec[1] for spec in DESIGNER_SIZE_FIELDS.values()},
            updated_at=now_iso(),
        )
    if TASKBAR_STYLE_FIELD in patch and user_id:
        designer_theme_store.save(user_id, patch[TASKBAR_STYLE_FIELD], now_iso())
    font_scales = {FONT_SCALE_FIELDS[key]: value for key, value in patch.items() if key in FONT_SCALE_FIELDS}
    if font_scales and user_id:
        font_scale_store.upsert(
            user_id,
            columns=font_scales,
            unset_columns={column: FONT_SCALE_DEFAULT for column in FONT_SCALE_FIELDS.values()},
            updated_at=now_iso(),
        )
    view = {
        # 0 / 1 in the table; the API speaks booleans.  The floating list is stored sorted into RIGHT_TAB_KEYS order.
        DESIGNER_VIEW_FIELDS[key]: (
            int(value) if key in TAB_HIDDEN_FIELDS
            else canonical_right_tab_floating(value) if key == RIGHT_TAB_FLOATING_FIELD
            else value
        )
        for key, value in patch.items()
        if key in DESIGNER_VIEW_FIELDS
    }
    if view and user_id:
        designer_view_store.upsert(
            user_id,
            columns=view,
            unset_columns={
                **{column: int(TAB_HIDDEN_DEFAULT) for column in TAB_HIDDEN_FIELDS.values()},
                START_DENSITY_COLUMN: START_DENSITY_DEFAULT,
                **{column: RIGHT_TAB_DEFAULTS[field] for field, column in RIGHT_TAB_FIELDS.items()},
            },
            updated_at=now_iso(),
        )
    return settings_response(user_id)


def settings_response(user_id: Optional[str]) -> dict:
    """The envelope both /me/ui-settings verbs answer with.

    ``unavailable`` lists the settings fields whose store could not be read and that therefore carry the default
    rather than a saved value (the six font size fields and the tab visibility / start density fields can be listed; empty when everything was read).
    """
    settings, is_default, unavailable = _resolve(user_id)
    stored_defaults = defaults()
    stored_defaults.pop("updated_at", None)
    return {
        "ok": True,
        "settings": settings,
        "is_default": is_default,
        "defaults": stored_defaults,
        "domain": domain(),
        "unavailable": unavailable,
    }


def settings_response_safe(user_id: Optional[str]) -> dict:
    """``settings_response`` that survives an unreachable store (last line).

    A 500 here would take the finished-card feature down with the settings table.  The
    fallback answers the defaults envelope and says so, so the screen still renders the
    nine choices and the store still gets a value to sweep with.
    """
    try:
        return settings_response(user_id)
    except Exception:
        _log.warning("ui settings lookup failed; answering defaults (user_id=%s)", user_id)
        return {
            "ok": True,
            "settings": defaults(),
            "is_default": True,
            "defaults": {RETENTION_FIELD: RETENTION_DEFAULT_MINUTES, **designer_size_defaults(), TASKBAR_STYLE_FIELD: TASKBAR_STYLE_DEFAULT, **voice_preferences.DEFAULTS, **font_scale_defaults(), **designer_view_defaults()},
            "domain": domain(),
            # Nothing was read: the font size and tab / density fields carry defaults, not saved values (the window offers a retry).
            "unavailable": [*FONT_SCALE_FIELDS, *DESIGNER_VIEW_FIELDS],
        }
