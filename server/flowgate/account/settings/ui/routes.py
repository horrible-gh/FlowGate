"""GET/PATCH /api/v1/me/ui-settings — the logged-in user's non-chat UI settings (0452).

The address carries no user identifier.  The user comes from the token and only from the
token, so there is no URL that could name somebody else's settings in the first place —
safer than building one and then guarding it (the same choice 0362 made for
/me/chat-settings).

Both handlers are plain ``def``.  The store underneath is synchronous, and an ``async``
handler reaching it would block the event loop for every other request; the static guard
in tests/test_event_loop_blocking_0279.py enforces this.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict

from flowgate.account.identity.auth.middleware import get_current_user
from flowgate.account.settings.ui import service as ui_settings_service

router = APIRouter(tags=["UiSettings"])


class UiSettingsPatch(BaseModel):
    """Whatever the request actually sent, untouched.

    Every field is ``Any`` and extras are kept rather than dropped, because the two
    judgements this endpoint must make are "was this key sent at all" and "is this value
    one we know" — and a typed model answers neither: it would coerce ``"30"`` into a
    valid 30 and quietly swallow a misspelled key that L0003 §2-8 wants answered with a
    422.  ``model_dump(exclude_unset=True)`` therefore yields exactly the keys the client
    wrote, unknown ones included, and the service judges them.
    """

    model_config = ConfigDict(extra="allow")

    ai_finished_card_retention_minutes: Any = None
    # The Designer's three dock sizes, in px.
    designer_left_width: Any = None
    designer_right_width: Any = None
    designer_bottom_height: Any = None
    voice_action: Any = None
    voice_service: Any = None
    voice_model: Any = None
    voice_realtime: Any = None
    # The Designer's six font size values, in percent (F160-3).
    designer_font_scale_all: Any = None
    designer_font_scale_chat: Any = None
    designer_font_scale_document: Any = None
    designer_font_scale_panel: Any = None
    designer_font_scale_code: Any = None
    designer_font_scale_terminal: Any = None
    # The Designer's tab visibility (true = hidden) and the layout density it starts in (F160-4).
    designer_tab_hidden_project: Any = None
    designer_tab_hidden_file: Any = None
    designer_tab_hidden_palette: Any = None
    designer_tab_hidden_conversation: Any = None
    designer_tab_hidden_git: Any = None
    designer_start_density: Any = None
    # The right-hand tab order and the tools taken out into floating windows, comma-joined keys (F163-3).
    designer_right_tab_order: Any = None
    designer_right_tab_floating: Any = None


def _invalid_request(exc: ui_settings_service.UiSettingsError) -> JSONResponse:
    # Same envelope as the neighbouring settings routes, plus the field name so the
    # screen can mark the control that is wrong.
    return JSONResponse(
        status_code=422,
        content={
            "ok": False,
            "error": {
                "code": "invalid_request",
                "field": exc.field,
                "message": exc.message,
            },
        },
    )


@router.get("/me/ui-settings")
def get_my_ui_settings(user=Depends(get_current_user)):
    # Safe variant: a store that cannot be read must not take the finished-card feature
    # down with it.
    return ui_settings_service.settings_response_safe(user["user_id"])


@router.patch("/me/ui-settings")
def patch_my_ui_settings(body: UiSettingsPatch, user=Depends(get_current_user)):
    patch = body.model_dump(exclude_unset=True)
    try:
        return ui_settings_service.save_ui_settings(user["user_id"], patch)
    except ui_settings_service.UiSettingsError as exc:
        return _invalid_request(exc)
