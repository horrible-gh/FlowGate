"""Legacy service boundary for the account/role application rules."""
from flowgate.ai.providers.repository import ai_providers
from flowgate.ai.groups.repository import ai_groups, ai_group_role_profiles
from flowgate.infra.db.connection import get_store, in_transaction
from flowgate.ai.groups.repository.ai_group_role_profiles import effective_review_count, stored_review_count  # noqa: F401 - re-exported boundary
from flowgate.ai.providers import execution_policy as ai_execution_policy_service
from flowgate.account.identity.workspaces import service as workspace_service
from flowgate.account.identity.auth.middleware import get_current_user
from flowgate.flow.graph.canvas.flow_guard import held_guard


def creation_role_group(user_id=None):
    """The role group a new card created by ``user_id`` copies from (F90-49): the creator's own role group when they
    have one, else the administrator's role group (also when the creator is unknown). Chosen as a whole group; cells
    are never mixed between the two."""
    group = ai_groups.get_role_group(user_id) if user_id else None
    return group or ai_groups.get_role_group(None)


def creation_group_profiles(user_id=None):
    """Raw role defaults of the creator's role group (``creation_role_group``), without filtering unavailable
    provider IDs."""
    group = creation_role_group(user_id)
    return ai_group_role_profiles.list_profiles(group["ai_group_id"]) if group else []


def card_review_count_choices():
    """The card 검수 횟수 values a stored card setting may hold (-1, 0, 1..the effective max), as the card PATCH.
    The same policy call as ``ai_group_role_profile_service.card_review_count_choices`` (the API's effective value)."""
    return ai_execution_policy_service.repeat_count_choices(allow_zero=True)


def isolated_read(read, savepoint):
    """A recoverable optional read must not abort its caller's write transaction."""
    if not in_transaction():
        return read()
    from flowgate.infra.db import connection
    if not connection._SAVEPOINT_NAME.fullmatch(savepoint):
        raise ValueError("invalid role read savepoint")
    store = get_store()
    connection._open_sqlite_transaction(getattr(connection._tx_local, "txn", None))
    store._execute("SAVEPOINT " + savepoint)
    try:
        result = read()
    except Exception:
        store._execute("ROLLBACK TO SAVEPOINT " + savepoint)
        store._execute("RELEASE SAVEPOINT " + savepoint)
        raise
    store._execute("RELEASE SAVEPOINT " + savepoint)
    return result
