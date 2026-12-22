"""Legacy service boundary for the account/role application rules."""
from flowgate.ai.providers.repository import ai_providers
from flowgate.ai.groups.repository import ai_groups, ai_group_role_profiles
from flowgate.infra.db.connection import get_store, in_transaction, isolated_read  # noqa: F401 - re-exported boundary
from flowgate.ai.groups.repository.ai_group_role_profiles import effective_review_count, stored_review_count  # noqa: F401 - re-exported boundary
from flowgate.ai.providers import execution_policy as ai_execution_policy_service
from flowgate.account.identity.workspaces import service as workspace_service
from flowgate.account.identity.auth.middleware import get_current_user
from flowgate.flow.graph.canvas.flow_guard import held_guard


def creation_role_group(user_id=None):
    """The role group a new card created by ``user_id`` copies from: the creator's own role group when they
    have one, else the administrator's role group (also when the creator is unknown). Chosen as a whole group; cells
    are never mixed between the two."""
    group = ai_groups.get_role_group(user_id) if user_id else None
    return group or ai_groups.get_role_group(None)


def creation_group_profiles(user_id=None):
    """Raw role defaults of the creator's role group (``creation_role_group``), without filtering unavailable
    provider IDs."""
    group = creation_role_group(user_id)
    return ai_group_role_profiles.list_profiles(group["ai_group_id"]) if group else []


def card_review_count_choices(user_id=None):
    """The card review count values a new card of ``user_id`` may store (-1, 0, 1..their own max repeat count, the
    system's for an unknown creator), as the card PATCH.
    The same policy call as ``ai_group_role_profile_service.card_review_count_choices`` (the API's effective value)."""
    return ai_execution_policy_service.repeat_count_choices(allow_zero=True, user_id=user_id)
