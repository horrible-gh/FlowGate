"""GET/PATCH /api/v1/me/chat-settings — the logged-in user's chat settings.

The address carries no user identifier.  The user comes from the token and only from
the token, so there is no URL that could name somebody else's settings in the first
place — safer than building one and then guarding it.

Both handlers are plain ``def``.  The store underneath is synchronous, and an ``async``
handler reaching it would block the event loop for every other request; the
static guard in tests/test_event_loop_blocking_0279.py enforces this.
"""
from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict

from flowgate.interaction.chat.session import backends

from flowgate.account.identity.auth.middleware import get_current_user
from flowgate.interaction.chat.runtime import settings as chat_settings_service

router = APIRouter(tags=["ChatSettings"])


class ChatSettingsPatch(BaseModel):
    """Whatever the request actually sent, untouched.

    Every field is ``Any`` and extras are kept rather than dropped, because the two
    judgements this endpoint must make are "was this key sent at all" and "is this
    value one we know" — and a typed model answers neither: it would coerce ``"20"``
    into a valid 20 and quietly swallow a misspelled key that L0010 §2-2 wants
    answered with a 422.  ``model_dump(exclude_unset=True)`` therefore yields exactly
    the keys the client wrote, unknown ones included, and the service judges them.
    """

    model_config = ConfigDict(extra="allow")

    send_action: Any = None
    context_mode: Any = None
    context_turns: Any = None
    timeout_seconds: Any = None
    timeout_minutes: Any = None
    command_timeout_seconds: Any = None
    card_followup_limit: Any = None
    provider_id: Any = None


def _invalid_request(exc: chat_settings_service.ChatSettingsError) -> JSONResponse:
    # Same envelope as the neighbouring settings routes (project_settings._source_mode_error),
    # plus the field name so the screen can mark the box that is wrong (scenario 7).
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


def _scope_field(patch: dict) -> str:
    """The field a scope the PATCH cannot use is reported on: the first scoped field it sends
    (PATCH_FIELDS order), so an AI pick with a half scope names provider_id."""
    for field in ("source_access_mode", "provider_id"):
        if field in patch:
            return field
    return "source_access_mode"


def _settings_scope(user: dict, project_id: Optional[str], group_id: Optional[str], field: str = "source_access_mode"):
    if project_id is None and group_id is None:
        return None
    if not project_id or not group_id:
        raise chat_settings_service.ChatSettingsError(field, "project_id and group_id must be supplied together.")
    # Use the conversation adapters and its document-read permission, as activity does.
    if not backends.has_permission(user, "project.document.read", project_id):
        raise HTTPException(status_code=403, detail="Forbidden")
    if backends.get_project(project_id) is None:
        raise HTTPException(status_code=404, detail="Project not found")
    group = backends.get_group(group_id)
    if group is None:
        raise HTTPException(status_code=404, detail="Group not found")
    if str(group.get("project_id") or "") != project_id:
        raise chat_settings_service.ChatSettingsError(field, "group does not belong to the project.")
    return project_id, group_id


@router.get("/me/chat-settings")
def get_my_chat_settings(user=Depends(get_current_user), project_id: Optional[str] = None, group_id: Optional[str] = None):
    try:
        scope = _settings_scope(user, project_id, group_id)
        return chat_settings_service.settings_response(user["user_id"], scope)
    except chat_settings_service.ChatSettingsError as exc:
        return _invalid_request(exc)


@router.patch("/me/chat-settings")
def patch_my_chat_settings(body: ChatSettingsPatch, user=Depends(get_current_user), project_id: Optional[str] = None, group_id: Optional[str] = None):
    patch = body.model_dump(exclude_unset=True)
    try:
        scope = _settings_scope(user, project_id, group_id, _scope_field(patch))
        return chat_settings_service.save_chat_settings(user["user_id"], patch, scope)
    except chat_settings_service.ChatSettingsError as exc:
        return _invalid_request(exc)
