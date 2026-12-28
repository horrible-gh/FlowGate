"""Chat authority adapter for the shared Graph recovery service."""
from flowgate.interaction.chat.control import authz
from flowgate.interaction.chat.edge import card_guard
from flowgate.flow.graph.run.recovery import service as shared
from flowgate.flow.graph.run.recovery import basis as recovery_basis


def view(caller, node_key=None):
    authz.read_caller(caller.token, caller.group["group_id"], caller.run)
    return recovery_basis.view(caller.group, node_key)


def change(caller, body, node_key=None):
    from flowgate.flow.card.document_edit.chat import authz as chat_authz
    from flowgate.flow.card.document_edit.chat import errors as chat_errors
    from flowgate.flow.card.document_edit.chat import gate as chat_gate
    from flowgate.flow.graph.engine.errors import GraphApiError
    holders = []
    def recheck():
        # Fresh token/claim read and a chat lifetime ticket for each guarded phase.
        holder = chat_gate.TicketHolder()
        holders.append(holder)
        try:
            chat_authz.chat_recheck(caller.run, caller.token, holder)
        except GraphApiError as exc:
            if exc.code == chat_errors.EDIT_MODE_DENIED:
                raise GraphApiError(403, authz.EDIT_MODE_REQUIRED) from exc
            raise
        if not authz.has_permission(caller.scope.user_id, caller.scope.project_id, authz.WRITE_PERMISSION):
            raise GraphApiError(403, "flow_access_denied")
    authz.write_caller(caller.token, caller.group["group_id"], caller.run)
    if node_key is not None:
        card_guard.require_retry(caller.token, caller.group["group_id"], node_key)
    else:
        card_guard.require_restart(caller.token, caller.group["group_id"])
    try:
        if node_key is not None:
            return shared.retry(caller.group, caller.scope.user_id, node_key, body, recheck)
        return shared.restart(caller.group, caller.scope.user_id, body, recheck)
    finally:
        for holder in holders:
            chat_gate.release(holder.ticket)
