"""AI Evaluation API.

An evaluation names a target AI and a judge AI. The judge prepares a real task in Scratch,
the target performs it, and the judge scores it per criterion with a review. An evaluation set
fixes the task; a human review may be added to a completed evaluation.

Evaluations and sets belong to no project (the discussion ): one list for every signed-in user on the
AI 관리 screen, the same way the system AI they evaluate is shared.

Who may act follows the owner of the evaluated AI: a system AI's evaluation is run,
cancelled and human-reviewed by an administrator (system.settings.manage) and read by everyone;
evaluation sets are administrator-managed for the same reason. A user's own AI (also a remote
CLI on their Agent) is evaluated by its owner only, with a system AI or their own AI as judge;
such an evaluation is read and cancelled by its creator (an administrator may cancel it too).
Another user's own AI as target or judge answers 403 evaluation_provider_not_owned.
"""
from __future__ import annotations

import logging
from functools import partial

from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from flowgate.account.identity.auth.middleware import get_current_user
from flowgate.ai.providers.repository import ai_providers
from flowgate.account.identity.rbac import decorators as _rbac
from flowgate.account.identity.rbac.decorators import require_permission
from flowgate.ai.evaluation import service as service

router = APIRouter(tags=["AiEvaluation"])
logger = logging.getLogger(__name__)


class EvaluationStart(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target_provider_id: str
    judge_provider_id: str
    # UI locale; the judge writes the task and review in that language.
    locale: str | None = None
    evaluation_set_id: str | None = None
    # 30 | 60 | 120; omitted = 30, an explicit null is refused. Checked by the service
    # (422 invalid_request); only a sent field is passed on (see _limit).
    target_limit_min: Any = None


class HumanReview(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # 0-100; score and comment both null clears the human review.
    score: int | None = None
    comment: str | None = None


class EvaluationBatchStart(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target_provider_ids: list[str] = Field(min_length=1)
    judge_provider_id: str
    evaluation_set_id: str | None = None
    locale: str | None = None
    # Same contract as EvaluationStart.target_limit_min.
    target_limit_min: Any = None


class TaskFile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str
    content: str


class TaskChecks(BaseModel):
    model_config = ConfigDict(extra="forbid")

    files: list[TaskFile]
    # Only `python -m unittest ...`; checked by the service.
    command: str


class EvaluationSetInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Limits are checked by the service so every rejected field is reported with its reason.
    name: str
    instruction: str
    constraints: list[str] | None = None
    sample_files: list[TaskFile] | None = None
    criteria: dict[str, str] | None = None
    checks: TaskChecks | None = None
    reset_package: bool | None = None


class SaveAsSet(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str


def _error(exc: service.EvaluationError) -> JSONResponse:
    detail = {"code": exc.code, "message": exc.code.replace("_", " ").capitalize() + "."}
    if exc.evaluation_id:
        detail["evaluation_id"] = exc.evaluation_id
    if exc.errors:
        detail["errors"] = exc.errors
    return JSONResponse({"error": detail}, status_code=exc.status)


def _internal_error() -> JSONResponse:
    logger.exception("AI Evaluation request failed")
    return _error(service.EvaluationError("internal_error", 500))


_MANAGE = "system.settings.manage"


def _require_manage(user: dict) -> None:
    if not _rbac._has_permission(user, _MANAGE, None):
        raise service.EvaluationError("forbidden", 403)


def _run(fn, *args, status_code: int = 200, check=None):
    try:
        if check is not None:
            check()
        result = fn(*args)
        return JSONResponse(result, status_code=status_code) if status_code != 200 else result
    except service.EvaluationError as exc:
        return _error(exc)
    except Exception:
        return _internal_error()


def _viewer(user: dict) -> tuple[str | None, bool]:
    return user.get("user_id"), bool(_rbac._has_permission(user, _MANAGE, None))


def _own_ai(user: dict, provider_id: str) -> bool:
    """True for the caller's own AI; another user's own AI is 403."""
    row = ai_providers.get_user_row(provider_id)
    if row is None:
        return False
    if row.get("owner_user_id") != user.get("user_id"):
        raise service.EvaluationError("evaluation_provider_not_owned", 403)
    return True


def _check_target(user: dict, target_provider_id: str) -> None:
    if not _own_ai(user, target_provider_id):
        _require_manage(user)


def _check_start(user: dict, target_provider_id: str, judge_provider_id: str) -> None:
    _own_ai(user, judge_provider_id)
    _check_target(user, target_provider_id)


def _limit(body: EvaluationStart | EvaluationBatchStart) -> dict:
    """target_limit_min only when the request sent it: omitted keeps the service default (30),
    an explicit null reaches the service and is refused there like any other bad value."""
    return {"target_limit_min": body.target_limit_min} if "target_limit_min" in body.model_fields_set else {}


@router.post("/ai-evaluations")
def start_evaluation(body: EvaluationStart, user=Depends(get_current_user)):
    return _run(partial(service.start, viewer=_viewer(user), **_limit(body)),
                body.target_provider_id,
                body.judge_provider_id, user.get("user_id"), body.locale, body.evaluation_set_id,
                status_code=202,
                check=lambda: _check_start(user, body.target_provider_id, body.judge_provider_id))


@router.post("/ai-evaluations/batch")
def start_evaluation_batch(body: EvaluationBatchStart, user=Depends(get_current_user)):
    return _run(partial(service.start_batch, viewer=_viewer(user), **_limit(body)),
                body.target_provider_ids,
                body.judge_provider_id, user.get("user_id"), body.locale, body.evaluation_set_id,
                lambda target_id: _check_target(user, target_id),
                status_code=202, check=lambda: _own_ai(user, body.judge_provider_id))


@router.get("/ai-evaluation-sets")
def list_evaluation_sets(user=Depends(get_current_user)):
    return _run(service.list_sets)


@router.post("/ai-evaluation-sets")
def create_evaluation_set(body: EvaluationSetInput, user=Depends(require_permission(_MANAGE))):
    return _run(service.create_set, body.model_dump(), user.get("user_id"), status_code=201)


@router.put("/ai-evaluation-sets/{set_id}")
def update_evaluation_set(set_id: str, body: EvaluationSetInput, user=Depends(require_permission(_MANAGE))):
    return _run(service.update_set, set_id, body.model_dump())


@router.delete("/ai-evaluation-sets/{set_id}")
def delete_evaluation_set(set_id: str, user=Depends(require_permission(_MANAGE))):
    return _run(service.delete_set, set_id)


@router.get("/ai-evaluations")
def evaluation_history(target_provider_id: str | None = None,
                       limit: int = Query(default=20, ge=1, le=100), cursor: str | None = None,
                       user=Depends(get_current_user)):
    return _run(partial(service.history, viewer=_viewer(user)), target_provider_id, limit, cursor)


@router.get("/ai-evaluations/groups")
def evaluation_groups(limit: int = Query(default=20, ge=1, le=50), cursor: str | None = None,
                      q: str | None = None, target_provider_id: str | None = None,
                      user=Depends(get_current_user)):
    return _run(partial(service.groups, viewer=_viewer(user)), limit, cursor, q, target_provider_id)


@router.get("/ai-evaluations/{evaluation_id}")
def evaluation_detail(evaluation_id: str, user=Depends(get_current_user)):
    return _run(partial(service.detail, viewer=_viewer(user)), evaluation_id)


@router.post("/ai-evaluations/{evaluation_id}/cancel")
def cancel_evaluation(evaluation_id: str, user=Depends(get_current_user)):
    return _run(partial(service.cancel, viewer=_viewer(user)), evaluation_id)


@router.post("/ai-evaluations/{evaluation_id}/save-as-set")
def save_evaluation_as_set(evaluation_id: str, body: SaveAsSet, user=Depends(require_permission(_MANAGE))):
    return _run(service.save_as_set, evaluation_id, body.name, user.get("user_id"), status_code=201)


@router.put("/ai-evaluations/{evaluation_id}/human-review")
def human_review(evaluation_id: str, body: HumanReview, user=Depends(require_permission(_MANAGE))):
    return _run(partial(service.human_review, viewer=_viewer(user)), evaluation_id, body.score,
                body.comment, user.get("user_id"))
