"""Request bodies of the Q&A T-API routes and the AI run provenance lookup they share.

``tapi_routes`` re-exports every name defined here.
"""
from __future__ import annotations

from typing import List, Optional, Union

from pydantic import BaseModel, field_validator, model_validator

from flowgate.workspace.question import q as q_service


# ── Request schemas ──────────────────────────────────────────────────────────

class QuestionOptionIn(BaseModel):
    """An option with what it requires before the asking card goes on when an answer selects
    it (``q_service.OPTION_REQUIREMENTS``: ``new_attempt``). Never an id: ids stay server-assigned."""
    model_config = {"extra": "forbid"}

    label: str
    requires: Optional[str] = None


class QuestionItemIn(BaseModel):
    reuse_rejection_reason: Optional[str] = None
    rejected_answer_id: Optional[int] = None
    title: Optional[str] = None
    body: str
    # Plain label strings — ids are always server-assigned, so the
    # request surface never takes one. q_service re-validates: it is the final gate for
    # callers that reach the service without passing through this route.
    # or ``{"label", "requires"}`` (``QuestionOptionIn``).
    options: List[Union[str, QuestionOptionIn]] = []

    @field_validator("body")
    @classmethod
    def body_not_empty(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("body must not be empty")
        return v

    @field_validator("options")
    @classmethod
    def options_within_limits(cls, v: list) -> list:
        if len(v) > q_service.MAX_OPTIONS:
            raise ValueError(f"options must contain at most {q_service.MAX_OPTIONS} items")
        return v


class AddQuestionsRequest(BaseModel):
    questions: List[QuestionItemIn]
    asker_kind: str = "human"

    @field_validator("questions")
    @classmethod
    def questions_not_empty(cls, v: list) -> list:
        if not v:
            raise ValueError("questions must contain at least one item")
        return v

    @field_validator("asker_kind")
    @classmethod
    def valid_asker_kind(cls, v: str) -> str:
        if v not in ("human", "ai"):
            raise ValueError("asker_kind must be 'human' or 'ai'")
        return v


class AiAnswerRequest(BaseModel):
    """[Request AI answer] body — optional. Omitted/empty ⇒ the project's provider chain."""
    provider_id: Optional[str] = None


class EscalateRequest(BaseModel):
    """[Escalate to user judgment] body — the responder's reason a human must decide. The
    question policy's item that makes it a person's (``policy_item``, kept on the item's hand-off message) is required:
    the route refuses a hand-off without it (422 ``policy_item_required``) and the item stays the AI's. Optional here only
    so that refusal is the route's own, after the encoding check."""
    reason: str
    policy_item: Optional[str] = None

    @field_validator("reason")
    @classmethod
    def reason_not_empty(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("reason must not be empty")
        return v


class RegisterAnswerRequest(BaseModel):
    body: str = ""
    author_kind: str = "human"
    selected_option_ids: List[str] = []

    @model_validator(mode="after")
    def body_or_selection_present(self) -> "RegisterAnswerRequest":
        """A blank body is only allowed when an option was picked.

        The field-level non-blank rule this replaces predates options. Picking an option
        without typing anything is now a valid answer — q_service fills body with the
        chosen label before storing, so answers.body is still never blank.
        """
        if (not self.body or not self.body.strip()) and not self.selected_option_ids:
            raise ValueError("body must not be empty")
        return self

    @field_validator("author_kind")
    @classmethod
    def valid_author_kind(cls, v: str) -> str:
        if v not in ("human", "ai"):
            raise ValueError("author_kind must be 'human' or 'ai'")
        return v


def _resolve_ai_provenance(ai_run_id: Optional[str]) -> dict:
    """The token's run/provider snapshot, unrestricted by action_scope.

    An AI worker registers a question or answer incidentally while doing whatever its
    token was actually admitted for (new/edit/review/... — there is no dedicated
    "question" action_scope), so this does not filter by scope the way the review path
    does. {} (every field null) when the token carries no run — a legacy token or the
    [Copy Mention] hand-off, which starts no run by design.

    The in-memory run record is looked up
    first and, when it yields nothing, the finished run's persisted ``ai_invoke_runs`` row —
    the same memory-then-DB order as ``inbox_routes._resolve_origin_provider_name``. The
    persisted row carries no requested provider, so requested_provider_id / fallback_used
    stay null there.
    """
    from flowgate.ai.invoke.engine.provenance import (
        resolve_persisted_run_provenance,
        resolve_run_provenance,
    )
    snapshot = resolve_run_provenance(ai_run_id, doc_id=None, allowed_action_scopes=None)
    if ai_run_id and not snapshot:
        snapshot = resolve_persisted_run_provenance(ai_run_id)
    if ai_run_id and not snapshot:
        # the run id came from the VERIFIED token, not from the body, so it
        # is evidence in its own right even when the provider half cannot be read (the
        # run finalized already, or this process never saw it). Keeping it lets the
        # asker/answer row be matched to its run — the self-answer guard and the
        # responder settle both key on exactly that id. The provider stays NULL
        # ("unconfirmed"), never guessed.
        return {"ai_run_id": ai_run_id}
    return snapshot
