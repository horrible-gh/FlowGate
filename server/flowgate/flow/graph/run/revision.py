"""adopt the latest confirmed revision inside the command's Flow guard.

All checks precede writes. The guard transaction covers the revision, policy entries,
node rows and audit event; dispatch stays in the existing post-commit job path.

an unresolved rejected confirm gate refuses the adoption
(``graph_revision_migration_blocked``, reason ``gate_rejected``) even though its attempt has ended, and so does a gate
waiting for a round split after an abandoned recovery (reason ``gate_recovery_reset_required``): the Time Machine
puts the rework range back first. ``editing.protect_definition`` keeps such a gate and its input edges as well.

open/review cards no longer refuse the adoption as a whole. They stay as they are and
``protect_definition`` refuses a change to their definition or input edges, so one branch can be extended while the
other branches wait for review. Only an active attempt outside an open/review row refuses (``active_attempts``).
"""
from flowgate.infra.db.connection import get_store
from flowgate.flow.graph.model.run_policies import policies_of, required_policies, undecided_for
from flowgate.flow.graph.model.run_scope_ports import run_scope
from flowgate.flow.graph.engine.run import policy_snapshot, events as run_events
from flowgate.flow.graph.engine.errors import GraphApiError
from flowgate.flow.graph.engine.run.apply import load_context
from flowgate.flow.graph.store import definition_store, layout_store, run_store
from flowgate.flow.graph.run.editing import protect_definition, protect_placement

# Row states whose live work stays across an adoption (guarded by ``protect_definition``).
LIVE = frozenset({"open", "review"})


def check_revision_adoption(group: dict, run: dict, record: dict, latest: int) -> tuple:
    """Check a candidate definition without writes; draft and confirmed adoption use this same path.

    The number only labels refusal params. Policy requirements use the candidate's nodes/edges
    and root binding, so an unconfirmed draft needs no stored revision.
    """
    flow_id, run_id = run["group_id"], run["run_id"]
    old_no = int(run["revision_no"])
    rows = run_store.node_runs(run_id)
    # v02test.0018: live open/review cards (pre-151 rows without an attempt record included) keep their work and
    # their attempt's revision_no; protect_definition below refuses any change to their definition or input edges.
    # An active attempt on any other row (pending, done, missing...) has no such protection and still refuses.
    if run_store.has_active_attempts(run_id):
        active = set(run_store.active_attempt_node_keys(run_id))
        statuses = {r["node_key"]: r["status"] for r in rows}
        unguarded = {k for k in active if statuses.get(k) not in LIVE}
        # A count without listable keys is inconsistent: refuse rather than adopt over it.
        blocked = bool(unguarded) or not active
    else:
        blocked = False
    if blocked:
        keys = sorted(k for k in unguarded if isinstance(k, str) and k.strip())
        node_keys = keys[:50]
        raise GraphApiError(409, "graph_revision_migration_blocked", {
            "flow_id": flow_id, "run_id": run_id, "reason": "active_attempts",
            "from_revision_no": old_no, "to_revision_no": latest,
            "node_keys": node_keys, "node_keys_total": len(keys),
            "blockers": [{"node_key": k, "row_status": statuses.get(k), "active_attempt": k in active}
                         for k in node_keys]})
    _refuse_unresolved_gates(flow_id, run_id, rows, old_no, latest)
    from flowgate.delivery.gate.decisions import rounds, repository as gate_decisions
    gate_jobs = rounds.unfinished(flow_id)
    reservations = gate_decisions.reservations_of_group(flow_id)
    if gate_jobs or reservations:
        keys = sorted({k for k in [j.get("target_key") for j in gate_jobs] + [r.get("node_key") for r in reservations]
                       if isinstance(k, str) and k.strip()})
        raise GraphApiError(409, "graph_revision_migration_blocked", {
            "flow_id": flow_id, "run_id": run_id, "reason": "gate_jobs_in_progress",
            "jobs": gate_jobs, "decision_ids": [r["decision_id"] for r in reservations],
            "node_keys": keys[:50], "node_keys_total": len(keys)})
    protect_definition(flow_id, record["nodes"], record["edges"], run)
    # F116-2 card attach rule: a card drawn after a next card that was still waiting at save time is refused here once
    # that next card has started (requirement 3.5, the third check point).
    protect_placement(flow_id, record["nodes"], record["edges"], run)
    candidate = {**run, "revision_no": latest}
    ctx = load_context(candidate, group.get("project_id"), None, definition=record)
    targets = run_scope(ctx.revision).targets
    snapshot = policy_snapshot.policy_set_for_run(flow_id)
    missing = undecided_for(required_policies(ctx.revision, (ctx.binding or {}).get("node_key")),
                            snapshot["entries"])
    if missing:
        raise GraphApiError(409, "run_policy_undecided", {
            "flow_id": flow_id, "revision_no": latest, "undecided_policies": missing})
    policies_of(snapshot["entries"])  # Restore/implementation check before any write.
    return rows, targets, snapshot


def check_draft_adoption(group: dict) -> dict:
    """Read only: no run reconciliation, policy snapshot write, or draft confirmation."""
    flow_id = group["group_id"]
    run = run_store.current_run(flow_id)
    if run is None:
        return {"adoptable": True, "target": None}
    if run["status"] != run_store.IDLE:
        raise GraphApiError(409, "run_already_active",
                            {"flow_id": flow_id, "run_id": run["run_id"], "status": run["status"]})
    draft = definition_store.draft(flow_id)
    if draft is None:
        latest = definition_store.latest_revision_no(flow_id)
        if latest is None or latest <= int(run["revision_no"]):
            return {"adoptable": True, "target": None}
        record = definition_store.revision(flow_id, latest)
        if record is None:
            raise GraphApiError(404, "revision_not_found", {"flow_id": flow_id, "revision_no": latest})
        check_revision_adoption(group, run, record, latest)
        return {"adoptable": True, "target": "revision"}
    latest = (definition_store.latest_revision_no(flow_id) or 0) + 1
    check_revision_adoption(group, run, draft, latest)
    return {"adoptable": True, "target": "draft"}


def adopt_revision(group: dict, run: dict, actor: str, jobs: list) -> bool:
    flow_id, run_id = run["group_id"], run["run_id"]
    latest = definition_store.latest_revision_no(flow_id)
    old_no = int(run["revision_no"])
    if latest is None or latest <= old_no:
        return False
    record = definition_store.revision(flow_id, latest)
    if record is None:
        raise GraphApiError(404, "revision_not_found", {"flow_id": flow_id, "revision_no": latest})
    rows, targets, snapshot = check_revision_adoption(group, run, record, latest)
    candidate = {**run, "revision_no": latest}
    store, now = get_store(), layout_store.utc_now_ms()
    existing = {r["node_key"] for r in rows}
    for row in rows:
        if row["status"] == "pending" and row["node_key"] not in targets:
            # Preserve history: deleting a node cascades its token mappings.
            store._execute("DELETE FROM graph_node_runs WHERE run_id = ? AND node_key = ? AND status = 'pending' "
                           "AND NOT EXISTS (SELECT 1 FROM graph_node_attempts WHERE run_id = ? AND node_key = ?) "
                           "AND NOT EXISTS (SELECT 1 FROM graph_run_token_map WHERE run_id = ? AND node_key = ?)",
                           [run_id, row["node_key"], run_id, row["node_key"], run_id, row["node_key"]])
    for key in sorted(set(targets) - existing):
        store._execute("INSERT INTO graph_node_runs (run_id, node_key, status, root_bound, updated_at) "
                       "VALUES (?, ?, 'pending', 0, ?)", [run_id, key, now])
    store._execute("DELETE FROM graph_run_policy_entries WHERE run_id = ?", [run_id])
    for key, entry in snapshot["entries"].items():
        store._execute("INSERT INTO graph_run_policy_entries "
                       "(run_id, policy_key, policy_value, impl_version) VALUES (?, ?, ?, ?)",
                       [run_id, key, entry["value"], entry["impl_version"]])
    moved = store._execute_affected(
        "UPDATE graph_runs SET revision_no = ?, policy_source = ?, policy_set_id = ?, policy_set_version = ?, "
        "policy_digest = ?, step_node_keys = NULL, updated_at = ? WHERE run_id = ? AND revision_no = ?",
        [latest, snapshot["source"], snapshot["set_id"], snapshot["set_version"], snapshot["digest"], now, run_id, old_no])
    if moved != 1:
        raise AssertionError("revision adoption missed its run")
    seq = int(run["last_event_seq"]) + 1
    payload = run_events.run_status_payload(candidate, seq, run["status"], run["status"],
                                            "revision_adopted", actor, None)
    payload.update(from_revision_no=old_no, to_revision_no=latest,
                   from_policy_digest=run["policy_digest"], to_policy_digest=snapshot["digest"])
    run_store.append_event(run_id, seq, run_events.RUN_STATUS, payload, node_key=None,
                           from_status=run["status"], to_status=run["status"], cause="revision_adopted",
                           result_doc_id=None, canvas_state=None, actor_user_id=actor, reason=None)
    run_events.queue(group.get("project_id"), flow_id, run_events.RUN_STATUS, payload)
    run.update(revision_no=latest, policy_source=snapshot["source"], policy_set_id=snapshot["set_id"],
               policy_set_version=snapshot["set_version"], policy_digest=snapshot["digest"],
               last_event_seq=seq, step_node_keys=None)
    # The existing command path reloads this context and invokes frontier.resolve(command).
    return True


def _refuse_unresolved_gates(flow_id: str, run_id: str, rows: list, old_no: int, latest: int) -> None:
    """a rejected gate, or a gate waiting for its round split, blocks the adoption until the Time Machine."""
    from flowgate.delivery.gate.decisions import repository as gate_decisions
    gates = gate_nodes(flow_id, old_no)
    params = {"flow_id": flow_id, "run_id": run_id, "from_revision_no": old_no, "to_revision_no": latest}
    rejected = sorted(r["node_key"] for r in rows if r["status"] == "rejected" and r["node_key"] in gates)
    if rejected:
        raise GraphApiError(409, "graph_revision_migration_blocked",
                            {**params, "reason": "gate_rejected", "node_keys": rejected})
    reset = sorted(k for k in gates if gate_decisions.reset_required(flow_id, k) is not None)
    if reset:
        raise GraphApiError(409, "graph_revision_migration_blocked",
                            {**params, "reason": "gate_recovery_reset_required", "node_keys": reset})


def gate_nodes(flow_id: str, revision_no: int) -> set:
    record = definition_store.revision(flow_id, int(revision_no)) or {"nodes": []}
    return {n["node_key"] for n in record["nodes"] if n.get("node_type") == "gate"}
