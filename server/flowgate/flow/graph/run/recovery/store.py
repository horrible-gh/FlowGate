"""Recovery records written in the same Flow transaction as the IDs they describe."""
import json

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.flow.graph.store import run_store
from flowgate.flow.graph.engine.errors import GraphApiError

_q = tables.graph_recovery_requests.c
_i = tables.graph_recovery_inputs.c
_v = tables.graph_run_events.c


def available():
    return run_store.get_store().table_exists("graph_recovery_requests")


def require_available():
    if not available():
        raise GraphApiError(409, "recovery_migration_required")


def request(flow_id, request_id):
    require_available()
    return run_store._one(sa.select(tables.graph_recovery_requests)
                          .where(_q.group_id == flow_id, _q.request_id == request_id))


def save(flow_id, request_id, fingerprint, operation, previous_run_id, response):
    run_store.get_store()._execute(sa.insert(tables.graph_recovery_requests).values(
        group_id=flow_id, request_id=request_id, fingerprint=fingerprint, operation=operation,
        previous_run_id=previous_run_id, response_json=json.dumps(response)))


def finish(flow_id, request_id, response):
    run_store._affected(sa.update(tables.graph_recovery_requests)
                        .where(_q.group_id == flow_id, _q.request_id == request_id)
                        .values(response_json=json.dumps(response)))


def refuse_pending(flow_id, except_request=None):
    if not available():
        return
    for row in run_store._all(sa.select(_q.request_id, _q.response_json)
                              .where(_q.group_id == flow_id, _q.operation == "restart")):
        if row["request_id"] != except_request and json.loads(row["response_json"]).get("pending"):
            raise GraphApiError(409, "recovery_in_progress", {"request_id": row["request_id"]})


def pin(owner_id, group_id, value):
    run_store.get_store()._execute(sa.insert(tables.graph_recovery_inputs).values(
        owner_id=owner_id, group_id=group_id, input_json=json.dumps(value)))


def input_of(owner_id):
    if not run_store.get_store().table_exists("graph_recovery_inputs"):
        return None
    row = run_store._one(sa.select(_i.input_json).where(_i.owner_id == owner_id))
    return json.loads(row["input_json"]) if row else None


def workspace_input(row, root, proposed):
    """Inside workspace's Git locks, before creating a ref, marker or tree.

    Explicit retry pins its inspected input even when the old window used another
    base. Restart pins its new run's initial base. Neither path enters _join.
    """
    from flowgate.flow.graph.run.execution import workspace
    from flowgate.flow.graph.ports import graph_source_hooks as port
    pinned = input_of(row["attempt_id"])
    run_pin = input_of(row["run_id"])
    if run_pin:
        window = workspace._base_window(row["run_id"])[0]
        event = run_store._one(sa.select(_v.cause).where(_v.run_id == row["run_id"], _v.event_seq == window))
        if event and event["cause"] != "user_start":
            run_pin = None  # later explicit commands keep their ordinary new-window semantics
    if not pinned and not run_pin:
        return proposed
    if proposed.get("join_inputs"):
        raise port.GraphSourceError("graph_worktree_unavailable", reason="recovery_join_requires_merge")
    value = pinned or run_pin
    if workspace.git._rev_parse(root, value["commit"] + "^{commit}") != value["commit"]:
        raise port.GraphSourceError("graph_worktree_unavailable", reason="recovery_input_missing")
    if pinned:
        inputs = [list(i) for i in workspace._inputs(row)]
        if inputs != value["predecessors"]:
            raise port.GraphSourceError("graph_worktree_unavailable", reason="recovery_context_changed")
    if pinned or proposed.get("input_source") == "run_base":
        return {"input_commit": value["commit"], "input_source": "predecessors" if value.get("predecessors") else "run_base",
                "input_attempt_ids": value.get("input_attempt_ids", []),
                "base_since": proposed.get("base_since", 0)}
    return proposed
