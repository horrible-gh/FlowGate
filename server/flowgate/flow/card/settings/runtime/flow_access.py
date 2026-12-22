"""What the card settings take from the Graph API and the Flow: the envelope (user JWT, RBAC, error shape), the
Flow load / disposal check and the Flow guard, the AI repeat count choices (the same set the AI invoke dialogs and the
engine use), the AI connection and AI Team rows and the project's registered document types.

The check card's merge target branch takes the Git merge target judgement (``merge_target.judge_check_target``: one
exact name, read-only, never cached) for a save, and the cached candidate view (``merge_target.check_target_view``) and
its invalidation for the settings response. Both are scoped by the authenticated group alone: its ``group_id`` and its
own ``project_id``.
"""
from __future__ import annotations

from typing import Optional

from flowgate.ai.providers.repository import ai_providers as db_ai_providers
from flowgate.flow.graph.http import envelope
from flowgate.flow.graph.projection.flow_snapshot import registered_doc_types
from flowgate.flow.graph.canvas import canvas as canvas_service
from flowgate.flow.graph.engine import graph_service
from flowgate.flow.graph.engine.errors import GraphApiError
from flowgate.flow.graph.canvas.flow_guard import with_flow_guard
from flowgate.delivery.gate.merge.finalize import target as git_merge_target
from flowgate.infra.git.credentials import GitServiceError
from flowgate.ai.providers import execution_policy as ai_execution_policy_service

__all__ = ["GraphApiError", "GitServiceError", "judge_merge_target", "merge_target_view",
           "invalidate_merge_targets", "MERGE_TARGET_UNFIT", "MERGE_TARGET_GIT_UNAVAILABLE", "with_flow_guard",
           "registered_doc_types", "authenticate", "authorize", "invalid", "locale_of", "client_id_of", "run", "load_flow",
           "require_writable", "repeat_choices", "stored_repeat_choices", "ai_exists", "ai_of_another_user", "team_exists"]

def authenticate(request) -> str:
    return envelope.authenticate(request)


def authorize(user_id: str, group: dict, required: str) -> None:
    envelope.authorize(user_id, group, required)


def invalid(request, errors: list[dict]) -> GraphApiError:
    return envelope.invalid(request, errors)


def client_id_of(request) -> Optional[str]:
    """Use the Graph header contract, including validation before a write."""
    return envelope.client_id_of(request)


def locale_of(request) -> str:
    """The request's X-Locale as the Graph envelope normalizes it (ko / ja / en, else ko)."""
    return envelope.locale_of(request)


def run(request, handler, status: int = 200):
    return envelope.run(request, handler, status)


def load_flow(flow_id: str) -> dict:
    return canvas_service.load_flow(flow_id)


def require_writable(flow_id: str) -> None:
    graph_service.require_writable(flow_id)


def repeat_choices(user_id=None) -> tuple[int, ...]:
    """-1 (until it passes / restarts until done), 0 (none), 1..the configured max."""
    return ai_execution_policy_service.repeat_count_choices(allow_zero=True, user_id=user_id)


def stored_repeat_choices() -> tuple[int, ...]:
    """What a count already stored on a card is read against: -1, 0, 1..30. It was checked against its author's own max
    when it was saved (``repeat_choices``), so no max is applied to it again."""
    return ai_execution_policy_service.stored_repeat_count_choices(allow_zero=True)


def ai_exists(provider_id: str) -> bool:
    """An AI connection row with this id (ids are global, whoever owns the row)."""
    return provider_id in db_ai_providers.all_provider_ids()


def ai_of_another_user(provider_id: str, user_id: Optional[str]) -> bool:
    """``provider_id`` is a personal AI that ``user_id`` does not own. Only its owner may put a personal AI
    on a card (it runs on the owner's Agent), the rule the role fields already apply (``availability.ACCOUNT``)."""
    row = db_ai_providers.get_public_row(provider_id)
    return bool(row and row.get("owner_scope") == "user" and row.get("owner_user_id") != user_id)


def team_exists(ai_group_id: str, user_id: Optional[str] = None) -> bool:
    """An AI group the requester may see: the administrator's groups and ``user_id``'s own groups. Without a
    requester only the administrator's groups count; another user's own group never does."""
    from flowgate.ai.groups import service as ai_group_service
    return ai_group_service.visible_row(ai_group_id, user_id) is not None


# ── the check card's merge target ────────────────────

MERGE_TARGET_UNFIT = git_merge_target.CHECK_TARGET_UNFIT
MERGE_TARGET_GIT_UNAVAILABLE = git_merge_target.CHECK_GIT_UNAVAILABLE


def judge_merge_target(group: dict, branch: str) -> dict:
    """Judge ``branch`` as the group's check card merge target now (no cache); ``GitServiceError`` when it is not.
    A group whose worktree is not provisioned yet is judged as the candidate list judges it."""
    return git_merge_target.judge_check_target(group.get("project_id"), group["group_id"], branch,
                                               require_slot=False)


def merge_target_view(group: dict, selected: Optional[str], refresh: bool = False) -> dict:
    """The candidate list, default target and their states for the settings response (never raises for Git)."""
    return git_merge_target.check_target_view(group.get("project_id"), group["group_id"], selected, refresh=refresh)


def invalidate_merge_targets(group: dict) -> None:
    git_merge_target.invalidate_check_targets(group.get("project_id"), group["group_id"])
