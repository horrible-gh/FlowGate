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

When the only thing ``protect_definition`` / ``protect_placement`` refuse the candidate for is a card that is
open or in review with nothing working on it (``release.releasable``: never a done, rejected, confirm or join card),
the run does not refuse the command: the card goes back to pending (``release.release``, as a Stop puts it back) and
the adoption goes on. The check (``protect_run_definition``) stays read only — the precheck never writes — and the
cards are put back by ``adopt_revision`` (the command) or ``release_cards`` (the draft confirmation before it), both
under the exclusive Stop gate their entry took (``release_due`` -> ``command_fence``); without that gate the refusal
is told as before.

``placed``: a revision the server itself made by putting finished cards in (``run.source_card``). The arrows of those
cards are no change of the cards around them, and a rejected confirm card does not refuse it: the rework that puts that
card back waits for these cards, so they may not wait for the rework. A rejected card keeps its live attempt then, as an
open one does. Such an adoption never puts a card back to pending: a change that would need it is refused.
"""
import sqlalchemy as sa

from flowgate.infra.db import tables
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
# The refusals a card put back to pending resolves.
RELEASE_CODES = ("graph_node_protected", "graph_anchor_closed")

_a = tables.graph_node_attempts.c
_map = tables.graph_run_token_map.c
_n = tables.graph_node_runs.c
_r = tables.graph_runs.c


def _blockers(exc: GraphApiError) -> set:
    """The started cards a refusal names: the changed cards, or the started next cards that close an anchor."""
    params = exc.params or {}
    if exc.code == "graph_node_protected":
        return set(params.get("node_keys") or ())
    return {k for entry in params.get("blocked") or () for k in entry.get("started_next_node_keys") or ()}


def protect_run_definition(flow_id: str, nodes: list, edges: list, run, placed=frozenset()) -> frozenset:
    """``protect_definition`` + ``protect_placement`` for a definition the run is about to use. Read only. A refusal
    whose every blocking card may go back to pending now (``release.releasable``) is not raised: those cards are
    returned for the caller to put back before it writes. Any other refusal is raised as it is."""
    from flowgate.flow.graph.run import release
    free = None
    ignore: set = set()
    for check in (protect_definition, protect_placement):
        while True:
            try:
                check(flow_id, nodes, edges, run, ignore=frozenset(ignore), placed=placed)
                break
            except GraphApiError as exc:
                if exc.code not in RELEASE_CODES:
                    raise
                if free is None:
                    free = release.releasable(flow_id, run if run is not None else run_store.current_run(flow_id))
                keys = _blockers(exc)
                if not keys or not keys <= free or keys <= ignore:
                    raise
                ignore |= keys
    return frozenset(ignore)


def _candidates(flow_id: str, run: dict) -> list:
    """The definitions the next confirmation / command would use: the draft, and a confirmed revision not adopted yet."""
    out = []
    draft = definition_store.draft(flow_id)
    if draft is not None:
        out.append(draft)
    latest = definition_store.latest_revision_no(flow_id)
    if latest is not None and latest > int(run["revision_no"]):
        record = definition_store.revision(flow_id, latest)
        if record is not None:
            out.append(record)
    return out


def release_due(flow_id: str) -> bool:
    """Outside every guard, a hint for the entry fence (``execution.command_fence``): the idle run of the Flow would
    put a card back to pending for its next definition. Judged again inside the guard; a failed read answers False (no
    fence: the refusal is told as before)."""
    try:
        run = run_store.current_run(flow_id)
        if run is None or run["status"] != run_store.IDLE:
            return False
        return any(protect_run_definition(flow_id, record["nodes"], record["edges"], run)
                   for record in _candidates(flow_id, run))
    except GraphApiError:
        return False
    except Exception:  # noqa: BLE001
        import logging
        logging.getLogger(__name__).warning("release probe failed flow=%s", flow_id, exc_info=True)
        return False


def _refuse_as_before(flow_id: str, nodes: list, edges: list, run, placed=frozenset()) -> None:
    protect_definition(flow_id, nodes, edges, run, placed=placed)
    protect_placement(flow_id, nodes, edges, run, placed=placed)
    raise AssertionError("a card release without its refusal")


def definition_releases(flow_id: str, nodes: list, edges: list) -> frozenset:
    """``graph_execution_hooks`` ``definition_releases``, inside the Flow guard of the draft confirmation, in place of
    its two protect calls: the cards the confirmation puts back (``release_cards``) — none without a run. Told as
    before when the entry took no fence."""
    run = run_store.current_run(flow_id)
    if not run:
        return frozenset()
    keys = protect_run_definition(flow_id, nodes, edges, run)
    if keys:
        from flowgate.flow.graph.run.execution import fencing
        if not fencing.exclusive_held(flow_id):
            _refuse_as_before(flow_id, nodes, edges, run)
    return keys


def release_cards(flow_id: str, project_id, keys, actor, jobs: list) -> list:
    """``graph_execution_hooks`` ``release_cards``, inside the Flow guard under the exclusive Stop gate, after every
    check of the caller: ``keys`` (``definition_releases``) go back to pending; their worktrees go after the guard."""
    from flowgate.flow.graph.run import release
    run = run_store.current_run(flow_id)
    if not keys or not run:
        return []
    ctx = load_context(run, project_id, actor)
    attempts = release.release(ctx, keys, release.REASON_DEFINITION)
    jobs.append(lambda: release.cleanup(attempts))
    return sorted(keys)


def check_revision_adoption(group: dict, run: dict, record: dict, latest: int, releases=None,
                            placed=frozenset()) -> tuple:
    """Check a candidate definition without writes; draft and confirmed adoption use this same path.

    The number only labels refusal params. Policy requirements use the candidate's nodes/edges
    and root binding, so an unconfirmed draft needs no stored revision.
    ``releases`` (a set): filled with the cards the adoption puts back to pending instead of refusing.
    """
    flow_id, run_id = run["group_id"], run["run_id"]
    old_no = int(run["revision_no"])
    rows = run_store.node_runs(run_id)
    # live open/review cards (pre-151 rows without an attempt record included) keep their work and
    # their attempt's revision_no; protect_definition below refuses any change to their definition or input edges.
    # An active attempt on any other row (pending, done, missing...) has no such protection and still refuses.
    if run_store.has_active_attempts(run_id):
        active = set(run_store.active_attempt_node_keys(run_id))
        statuses = {r["node_key"]: r["status"] for r in rows}
        guarded = LIVE | {"rejected"} if placed else LIVE
        unguarded = {k for k in active if statuses.get(k) not in guarded}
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
    if not placed:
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
    # card attach rule: a card drawn after a next card that was still waiting at save time is refused here once
    # that next card has started (requirement 3.5, the third check point). But for a started card that may go
    # back to pending (``protect_run_definition``).
    found = protect_run_definition(flow_id, record["nodes"], record["edges"], run, placed)
    if releases is not None:
        releases.update(found)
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


def check_draft_adoption(group: dict, releases=None) -> dict:
    """Read only: no run reconciliation, policy snapshot write, or draft confirmation.
    ``releases`` (a set): filled with the cards the adoption would put back to pending (``check_revision_adoption``)."""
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
        check_revision_adoption(group, run, record, latest, releases)
        return {"adoptable": True, "target": "revision"}
    latest = (definition_store.latest_revision_no(flow_id) or 0) + 1
    check_revision_adoption(group, run, draft, latest, releases)
    return {"adoptable": True, "target": "draft"}


def draft_adoption_releases(group: dict) -> frozenset:
    """``graph_execution_hooks`` ``draft_adoption_releases``, inside the Flow guard of an idle run's draft save
    adoption (``confirm.adopt_saved_draft``): ``check_draft_adoption`` of the Flow's draft, read only, and the cards
    its adoption would put back to pending (empty: none). A refusal is raised as it is."""
    releases: set = set()
    check_draft_adoption(group, releases)
    return frozenset(releases)


def judge_idle_reason(group: dict, run: dict, actor) -> None:
    """in ``adopt_revision`` (``judge_idle``), once the run's revision, node rows and policies are the adopted
    ones and before the adoption's event is made, an idle run's idle reason follows the new definition, as the Time
    Machine's rewind judges it again (``settle.idle_reason``; a Stop's ``stopped`` is kept). A ``completed`` run that
    got new targets is no longer completed, so the next step / full command goes on with them (``run_service._go_on``),
    and its ``revision_adopted`` event and stored history tell the reason the run then has."""
    from flowgate.flow.graph.engine.run import apply as run_apply
    from flowgate.flow.graph.run.execution import settle
    if run.get("status") != run_store.IDLE or run.get("idle_reason") == settle.IDLE_STOPPED:
        return
    ctx = load_context(run, group.get("project_id"), actor)
    reason = settle.idle_reason(ctx, run_store.node_runs(run["run_id"]), run_apply.read_run_state(ctx))
    if reason != run.get("idle_reason") and run_store.set_idle_reason(run["run_id"], reason) == 1:
        run["idle_reason"] = reason


def adopt_revision(group: dict, run: dict, actor: str, jobs: list, *, keep_step: bool = False,
                   judge_idle: bool = False, placed=frozenset()) -> bool:
    """``keep_step``: a step keeps its targets still in the revision (a discarded card deleted while running).
    ``judge_idle``: an idle run's reason is judged again on the adopted definition before the event is made.
    ``placed``: the cards the server itself put into the revision (module docstring)."""
    flow_id, run_id = run["group_id"], run["run_id"]
    latest = definition_store.latest_revision_no(flow_id)
    old_no = int(run["revision_no"])
    if latest is None or latest <= old_no:
        return False
    record = definition_store.revision(flow_id, latest)
    if record is None:
        raise GraphApiError(404, "revision_not_found", {"flow_id": flow_id, "revision_no": latest})
    releases: set = set()
    rows, targets, snapshot = check_revision_adoption(group, run, record, latest, releases, placed)
    if releases:
        # Every check passed; the started cards in the way of the definition go back to pending first.
        from flowgate.flow.graph.run import release
        from flowgate.flow.graph.run.execution import fencing
        if placed or not fencing.exclusive_held(flow_id):
            _refuse_as_before(flow_id, record["nodes"], record["edges"], run, placed)
        ctx = load_context(run, group.get("project_id"), actor)
        attempts = release.release(ctx, releases, release.REASON_DEFINITION)
        run["last_event_seq"] = ctx.run["last_event_seq"]
        jobs.append(lambda: release.cleanup(attempts))
        rows = run_store.node_runs(run_id)
    candidate = {**run, "revision_no": latest}
    step = None
    if keep_step and run.get("step_node_keys") is not None:
        present = {n["node_key"] for n in record["nodes"]}
        step = [k for k in run["step_node_keys"] if k in present]
    store, now = get_store(), layout_store.utc_now_ms()
    existing = {r["node_key"] for r in rows}
    for row in rows:
        if row["status"] == "pending" and row["node_key"] not in targets:
            # Preserve history: deleting a node cascades its token mappings.
            attempts_of = sa.select(_a.run_id).where(_a.run_id == run_id, _a.node_key == row["node_key"])
            tokens_of = sa.select(_map.run_id).where(_map.run_id == run_id, _map.node_key == row["node_key"])
            store._execute(
                sa.delete(tables.graph_node_runs)
                .where(_n.run_id == run_id, _n.node_key == row["node_key"], _n.status == "pending",
                       sa.not_(sa.exists(attempts_of)), sa.not_(sa.exists(tokens_of))))
    for key in sorted(set(targets) - existing):
        store._execute(sa.insert(tables.graph_node_runs).values(
            run_id=run_id, node_key=key, status="pending", root_bound=0, updated_at=now))
    store._execute(sa.delete(tables.graph_run_policy_entries)
                   .where(tables.graph_run_policy_entries.c.run_id == run_id))
    for key, entry in snapshot["entries"].items():
        store._execute(sa.insert(tables.graph_run_policy_entries).values(
            run_id=run_id, policy_key=key, policy_value=entry["value"], impl_version=entry["impl_version"]))
    # As in SQL text, a missing run id matches no row; ``== None`` would be IS NULL.
    this_run = sa.null() if run_id is None else _r.run_id == run_id
    moved = store._execute_affected(
        sa.update(tables.graph_runs).where(this_run, _r.revision_no == old_no)
        .values(revision_no=latest, policy_source=snapshot["source"], policy_set_id=snapshot["set_id"],
                policy_set_version=snapshot["set_version"], policy_digest=snapshot["digest"],
                step_node_keys=run_store.command_json(step, run.get("command_subflow")), updated_at=now))
    if moved != 1:
        raise AssertionError("revision adoption missed its run")
    if judge_idle:
        adopted = {**run, "revision_no": latest, "policy_source": snapshot["source"],
                   "policy_set_id": snapshot["set_id"], "policy_set_version": snapshot["set_version"],
                   "policy_digest": snapshot["digest"], "step_node_keys": step}
        judge_idle_reason(group, adopted, actor)
        run["idle_reason"] = candidate["idle_reason"] = adopted.get("idle_reason")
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
               last_event_seq=seq, step_node_keys=step)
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
