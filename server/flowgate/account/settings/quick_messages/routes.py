"""GET/POST/PATCH/DELETE /api/v1/me/quick-messages — the signed-in account's chat quick messages.

The token selects the user. The URL names no user and no project, and no project permission is checked: a person can
always add, edit, reorder and delete their own quick messages, and the same list shows in every project. Every
repository call is bound to the caller's user_id, so another account's row answers 404 exactly like a missing one.

Validation matches the project quick message routes (workspace/project/settings/routes.py, usage=chat): the title is
trimmed and must keep 1 to 12 characters, the message is trimmed and must not be blank, kind is sticky or once, and a
PATCH field sent as null is a 422. sort_order must also fit the signed 32-bit INTEGER column of all three databases
(SORT_ORDER_MIN..SORT_ORDER_MAX), else 422 before any write.

PATCH order: a missing or someone else's row is 404 before any body check. The route therefore reads the raw body
itself (as flow/workflow/pipeline/routes.py does) instead of declaring a pydantic body parameter, which FastAPI would
validate before the handler runs. Body errors keep FastAPI's usual 422 shape ({"detail": [{type, loc, msg, ...}]},
loc starting with "body"). The write itself decides existence again, so a row deleted meanwhile is still 404.

GET, POST and DELETE are plain ``def`` so they run in the thread pool: the store is synchronous. PATCH is ``async`` only
to read the raw body and hands the store work to a worker thread.
"""
from __future__ import annotations

import json
from typing import Annotated, Literal

import anyio.to_thread
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, Field, ValidationError

from flowgate.account.identity.auth.middleware import get_current_user
from flowgate.account.settings.repository import user_quick_messages as quick_messages_db

router = APIRouter(tags=["QuickMessages"])

TITLE_MAX_LENGTH = 12
NOT_FOUND = "Quick message not found"

SortOrder = Annotated[int, Field(ge=quick_messages_db.SORT_ORDER_MIN, le=quick_messages_db.SORT_ORDER_MAX)]


def _quick_message_view(row: dict) -> dict:
    """The response shape of one row (no user_id: the caller is always the owner)."""
    return {
        "id": row.get("id"),
        "title": row.get("title"),
        "message": row.get("message"),
        "kind": row.get("kind"),
        "sort_order": row.get("sort_order"),
        "updated_at": row.get("updated_at"),
    }


def _quick_message_title(title: str | None) -> str:
    title = (title or "").strip()
    if not title or len(title) > TITLE_MAX_LENGTH:
        raise HTTPException(status_code=422, detail="title must contain 1 to 12 characters")
    return title


def _not_found() -> HTTPException:
    return HTTPException(status_code=404, detail=NOT_FOUND)


def _storable_id(message_id: int) -> bool:
    """An id outside 1..ID_MAX names no row (and could not be bound by every driver): 404 without a query."""
    return 1 <= message_id <= quick_messages_db.ID_MAX


class QuickMessageCreate(BaseModel):
    title: str | None = None
    message: str | None = None
    kind: Literal["sticky", "once"] = "once"
    sort_order: SortOrder = 0


class QuickMessagePatch(BaseModel):
    title: str | None = None
    message: str | None = None
    kind: Literal["sticky", "once"] | None = None
    sort_order: SortOrder | None = None


def _body_error(errors: list[dict]) -> RequestValidationError:
    return RequestValidationError(errors)


def _patch_body(raw: bytes) -> QuickMessagePatch:
    """The PATCH body validated as QuickMessagePatch, with the 422s FastAPI would give a declared body parameter."""
    if not raw.strip():
        raise _body_error([{"type": "missing", "loc": ("body",), "msg": "Field required", "input": None}])
    try:
        data = json.loads(raw)
    except ValueError:
        raise _body_error([{"type": "json_invalid", "loc": ("body",), "msg": "JSON decode error", "input": {}}]) from None
    try:
        return QuickMessagePatch.model_validate(data)
    except ValidationError as exc:
        raise _body_error(
            [{**error, "loc": ("body", *error["loc"])} for error in exc.errors(include_url=False)]
        ) from None


@router.get("/me/quick-messages")
def list_my_quick_messages(user=Depends(get_current_user)):
    rows = quick_messages_db.list_by_user(user["user_id"])
    return {"data": [_quick_message_view(row) for row in rows]}


@router.post("/me/quick-messages", status_code=201)
def create_my_quick_message(body: QuickMessageCreate, user=Depends(get_current_user)):
    title = _quick_message_title(body.title)
    message = (body.message or "").strip()
    if not message:
        raise HTTPException(status_code=422, detail="message is required")
    row = quick_messages_db.create(
        user["user_id"], title=title, message=message, kind=body.kind, sort_order=body.sort_order
    )
    return _quick_message_view(row)


def _update_my_quick_message(user_id: str, message_id: int, raw: bytes) -> dict:
    # 1. existence (owner-bound) before any body check
    if not _storable_id(message_id) or quick_messages_db.get(user_id, message_id) is None:
        raise _not_found()
    # 2. body shape and types (JSON object, kind, sort_order range) — FastAPI-style 422
    provided = _patch_body(raw).model_dump(exclude_unset=True)
    # 3. the project route's checks, in its order
    if any(value is None for value in provided.values()):
        raise HTTPException(status_code=422, detail="message fields must not be null")
    updates: dict = {}
    if "title" in provided:
        updates["title"] = _quick_message_title(provided["title"])
    if "message" in provided:
        message = provided["message"].strip()
        if not message:
            raise HTTPException(status_code=422, detail="message must not be empty")
        updates["message"] = message
    for field in ("kind", "sort_order"):
        if field in provided:
            updates[field] = provided[field]
    # 4. the owner-bound write decides again: a row deleted since step 1 is 404
    row = quick_messages_db.update(user_id, message_id, updates)
    if row is None:
        raise _not_found()
    return _quick_message_view(row)


@router.patch("/me/quick-messages/{message_id}")
async def update_my_quick_message(message_id: int, request: Request, user=Depends(get_current_user)):
    raw = await request.body()
    user_id = user["user_id"]
    return await anyio.to_thread.run_sync(lambda: _update_my_quick_message(user_id, message_id, raw))


@router.delete("/me/quick-messages/{message_id}")
def delete_my_quick_message(message_id: int, user=Depends(get_current_user)):
    if not _storable_id(message_id) or not quick_messages_db.delete(user["user_id"], message_id):
        raise _not_found()
    return {"detail": "deleted"}
