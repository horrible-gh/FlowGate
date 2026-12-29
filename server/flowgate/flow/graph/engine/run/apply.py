"""Writing a resolver decision and the run event log.

Always inside a Flow guard: one ``apply_decision`` call is one part of the guard transaction, so a
node transition, its ``result_doc_id``, its event and its propagation record commit together or
not at all. Conditional updates that miss their row raise (rollback, the earlier implementation E-35 / E-36).

opening a node starts its attempt (``run_store.open_attempt``, before the dispatch so the
node's token is mapped to it) and its approval (``done``) ends it. After a decision, ``settle_run`` asks whether the
run goes on (``run_state_ports.settle``): the running / idle judgement, the idle reason and the candidates a command
may still open are v0.2 rules in ``flowgate.flow.graph.run``; this module only writes what a step decides.
WP-3: whether a person's decision on an idle run opens the next cards (``RunState.approval_wakes``)
and the run's wake before those openings are asked the same way (``graph_execution_hooks`` ``approval_wakes`` /
``wake_approval``; none when no handler is registered: the propagation waits as before).

the run state the resolver reads carries the Flow's held node keys (``RunState.held``, asked
through ``graph_execution_hooks`` ``held_nodes``; none when no handler is registered), so no opening takes a held node.
A bound node still ``pending`` that has not taken its root document's state (its Hold kept it so at the start) is kept
out of the openings the same way: only the next command's root bound start takes it (``run_service._take_root_binding``).
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Callable, Optional

from flowgate.flow.graph.model import canvas_mapping as cm
from flowgate.flow.graph.model import subflow
from flowgate.flow.graph.model.frontier import (
    SUBFLOW_ENTERED, Decision, NodeRun, PendingPropagation, RunEvent, RunState, resolve,
)
from flowgate.flow.graph.model.graph_model import (
    SOURCE_CARD_PALETTE_IDS, SUBFLOW_START_NODE_TYPE, Graph, GraphEdge,
)
from flowgate.flow.graph.model.run_policies import policies_of
from flowgate.flow.graph.model.supersede import live_end
from flowgate.flow.graph.projection.graph_projector import to_graph_node
from flowgate.flow.graph.projection.run_documents import flow_documents
from flowgate.flow.graph.store import assignment_store, definition_store, run_store

from flowgate.flow.graph.ports import card_completion_ports, run_state_ports
from flowgate.flow.graph.engine.nodes import dispatch as node_dispatch
from flowgate.flow.graph.engine.run import events as run_events
from flowgate.flow.graph.ports import graph_execution_hooks
from flowgate.flow.graph.ports.card_document_ports import result_bound

DISPATCH_FIELDS = ("token_issued", "mention_id", "issued_to", "error_code")


@dataclass
class RunContext:
    """One run as a guarded step sees it. ``run["last_event_seq"]`` is kept current by ``emit``."""
    run: dict
    project_id: Optional[str]
    revision: Graph
    node_rows: dict[str, dict]
    binding: Optional[dict]
    actor: Optional[str]
    jobs: list[Callable[[], None]] = field(default_factory=list)
    _docs: Optional[dict] = None
    command_pending: bool = False  # an explicit command reconciles before changing the run status

    @property
    def run_id(self) -> str:
        return self.run["run_id"]

    @property
    def flow_id(self) -> str:
        return self.run["group_id"]

    def docs(self) -> dict:
        if self._docs is None:
            self._docs = flow_documents(self.flow_id)
        return self._docs

    def root_document(self) -> Optional[dict]:
        """The bound root document: the live end of its supersede chain, or None."""
        if not self.binding:
            return None
        docs = self.docs()
        end, _hops = live_end(self.flow_id, docs.get(self.binding["doc_id"]), docs)
        return end


def load_context(run: dict, project_id: Optional[str], actor: Optional[str],
                 jobs: Optional[list] = None, *, definition: Optional[dict] = None) -> RunContext:
    # A pre-confirm check supplies the draft; no revision row is needed for graph/binding construction.
    # The run follows the definition with its subflows expanded: every judgement below reads this one graph.
    record = subflow.expand(definition) if definition is not None else (
        definition_store.run_revision(run["group_id"], int(run["revision_no"])) or {"nodes": [], "edges": []})
    binding = assignment_store.root_binding(run["group_id"])
    rows = {n["node_key"]: n for n in record["nodes"]}
    if binding and binding["node_key"] not in rows:
        binding = None                                      # E-31: not in this revision
    graph = Graph(nodes=tuple(to_graph_node(n) for n in record["nodes"]),
                  edges=tuple(GraphEdge(e["edge_id"], e["source"], e["target"], e.get("condition"))
                              for e in record["edges"]))
    return RunContext(dict(run), project_id, graph, rows, binding, actor,
                      jobs if jobs is not None else [])


def read_run_state(ctx: RunContext) -> RunState:
    rows = run_store.node_runs(ctx.run_id)
    nodes = {r["node_key"]: NodeRun(r["node_key"], r["status"], r.get("result_doc_id")) for r in rows}
    pending = [PendingPropagation(p["node_key"], p["outcome"], int(p["source_event_seq"]))
               for p in run_store.pending_propagations(ctx.run_id)]
    step = ctx.run.get("step_node_keys")
    status = ctx.run["status"]
    held = frozenset(graph_execution_hooks.call("held_nodes", ctx.flow_id) or ())               # 
    # Discarded cards (also in ``held_nodes``: never opened) are never waited for either.
    discarded = frozenset(graph_execution_hooks.call("discarded_nodes", ctx.flow_id) or ())
    # a gate waiting for its round split after an abandoned recovery is never opened either.
    held |= frozenset(graph_execution_hooks.call("opening_held", ctx.flow_id) or ())
    # A card of source changes no card made is done from the moment it is put in, also behind a card that still waits
    # for a person: what follows it waits for the cards before it, as behind a discarded card. Taken back, it is a card
    # to run like any other.
    passed = frozenset(r["node_key"] for r in rows if r["status"] == "done" and (
        ctx.node_rows.get(r["node_key"]) or {}).get("palette_item_id") in SOURCE_CARD_PALETTE_IDS)
    bound = ctx.binding["node_key"] if ctx.binding else None
    if bound and any(r["node_key"] == bound and r["status"] == "pending" and not int(r.get("root_bound") or 0)
                     for r in rows):
        held |= {bound}             # never an ordinary opening of the bound node
    if status == "running" and graph_execution_hooks.call("propagation_held", ctx.run_id):
        status = "paused"           # a run holding for its integrations: a result's propagation waits
    # WP-3: may a person's decision on this idle run open the next cards (``frontier.defers``)?
    wakes = status == "idle" and bool(graph_execution_hooks.call("approval_wakes", ctx))
    return RunState(status, nodes, pending, has_active_attempts=bool(graph_execution_hooks.call("working", ctx.run_id)),
                    mode=ctx.run.get("run_mode") or "full",
                    step_targets=frozenset(step) if step is not None else None,
                    held=held | discarded, approval_wakes=wakes, discarded=discarded | passed,
                    command_range=command_range(ctx),
                    end_waits=subflow.end_waits(ctx.node_rows, discarded) if discarded else {})


def command_range(ctx: RunContext) -> Optional[frozenset]:
    """The cards the run's command is for: those inside the subflow it was given for, None for the whole Flow."""
    scope = ctx.run.get("command_subflow")
    if scope is None:
        return None
    return frozenset(key for key, row in ctx.node_rows.items() if row.get("subflow_key") == scope)


def canvas_state_of(ctx: RunContext, node_key: str, status: str) -> Optional[str]:
    """a root-bound node shows its root document's state, any other its run status."""
    if ctx.binding and node_key == ctx.binding["node_key"] and _is_root_bound(ctx, node_key):
        doc = ctx.root_document()
        return cm.document_state(doc.get("doc_review_status"), doc.get("type_code")) if doc else None
    return cm.node_run_state(status)


def _is_root_bound(ctx: RunContext, node_key: str) -> bool:
    return any(r["node_key"] == node_key and int(r.get("root_bound") or 0) == 1
               for r in run_store.node_runs(ctx.run_id))


def emit_run_status(ctx: RunContext, from_status: Optional[str], to_status: str, cause: str,
                    reason: Optional[str] = None) -> int:
    seq = int(ctx.run["last_event_seq"]) + 1
    actor = ctx.actor if cause not in run_events.AUTO_CAUSES else None
    payload = run_events.run_status_payload(ctx.run, seq, from_status, to_status, cause, actor, reason)
    run_store.append_event(ctx.run_id, seq, run_events.RUN_STATUS, payload, node_key=None,
                           from_status=from_status, to_status=to_status, cause=cause, result_doc_id=None,
                           canvas_state=None, actor_user_id=actor, reason=reason)
    ctx.run["last_event_seq"] = seq
    ctx.run["status"] = to_status
    run_events.queue(ctx.project_id, ctx.flow_id, run_events.RUN_STATUS, payload)
    return seq


def emit_node_state(ctx: RunContext, node_key: str, from_status: str, to_status: str, cause: str,
                    result_doc_id: Optional[str], dispatch: Optional[dict] = None,
                    note: Optional[dict] = None) -> int:
    """``note`` (``actor_user_id``, ``reason``) is kept in the event log only; the SSE payload is the plan
    ``note["payload"]`` adds fields to the event payload (a gate decision's
    ``gate_decision_id``: the event belongs to that decision, the design)."""
    seq = int(ctx.run["last_event_seq"]) + 1
    state = canvas_state_of(ctx, node_key, to_status)
    payload = run_events.node_state_payload(ctx.run, seq, node_key, from_status, to_status, state, cause,
                                            result_doc_id, dispatch)
    inside = (ctx.node_rows.get(node_key) or {}).get("subflow_key")
    if inside is not None:                     # the subflow card on the main canvas shows this card's change
        payload["subflow_key"] = inside
    payload.update((note or {}).get("payload") or {})
    run_store.append_event(ctx.run_id, seq, run_events.NODE_STATE, payload, node_key=node_key,
                           from_status=from_status, to_status=to_status, cause=cause, result_doc_id=result_doc_id,
                           canvas_state=state, actor_user_id=(note or {}).get("actor_user_id"),
                           reason=(note or {}).get("reason"))
    ctx.run["last_event_seq"] = seq
    run_events.queue(ctx.project_id, ctx.flow_id, run_events.NODE_STATE, payload, doc_id=result_doc_id)
    if to_status != from_status:
        # a card the run opens / finishes / reviews is put back into the Flow's draft when a
        # draft save left it out (``flowgate.flow.graph.run.recovery.draft_restore``; nothing when no handler is registered).
        graph_execution_hooks.call("node_state_changed", ctx, node_key, to_status)
    return seq


def _assert_one(affected: int, what: str) -> None:
    if affected != 1:
        raise AssertionError(f"graph run write missed its row: {what}")


def apply_decision(ctx: RunContext, d: Decision, note: Optional[dict] = None, settle: bool = True) -> None:
    """``apply_decision`` — transitions, propagation records, close, open, then whether the run goes
    on (``settle_run``, the earlier implementation; ``settle=False`` for a step that applies its command afterwards).

    ``note`` (who decided, the comment) goes with the node transitions of the deciding event (gate).
    a gate's reject ends its attempt as a done node's approval does.

    (T-1): a ``review_approved`` that makes its node done turns the node's completion record
    ``applied`` in the same transaction (``card_completion_ports.applied``) and its node event carries the record's
    ``completion_id``: the done and the openings below follow that one record.

    a code node's approval (``review_approved``) is done only once its attempt's result is merged into the
    Flow's branch: until then the decision is held back whole (``defer_done``: the node stays in review, its
    integration is requested after the commit) and only whether the run goes on is judged.

    WP-3: a decision that opens nodes on an idle run is a person's decision the run may be taken
    back to running for (``RunState.approval_wakes``, ``frontier.defers``): the run goes running first
    (``wake_approval``, the existing wake: cause ``work_resumed``), so the openings and their dispatch find it running;
    the settlement after them makes it idle again when no work goes on (the next card a person's).

    WP-3 rework: such a decision held back for its code result's merge (``defer_done``) wakes the
    run the same way at once — its propagation was judged ``done`` (``approval_wakes``), not ``pending`` — so the
    integration runs on a running run, not under the idle run's integration hold (``result_merge._wake``, whose
    propagation waits for the next command), and the merge's end applies the decision again, opening the next cards
    with no further resume. Nothing opens before the merge ends; a step, a paused / stopped run and a Time Machine
    operation still wait (their propagation ``pending``: no wake).
    """
    continuing = settle and not ctx.command_pending and graph_execution_hooks.call("resume_approval", ctx, d)
    wakes = ctx.run.get("status") == "idle" and not ctx.command_pending
    if graph_execution_hooks.call("defer_done", ctx, d):
        if wakes and any(p.status == "done" for p in d.propagation_new):
            graph_execution_hooks.call("wake_approval", ctx)      # WP-3 rework: kept until the merge's end
        if settle:
            settle_run(ctx)
        return
    if d.open and wakes:
        graph_execution_hooks.call("wake_approval", ctx)
    for t in d.node_transitions:
        _assert_one(run_store.transition_node_run(
            ctx.run_id, t.node, t.from_status, t.expected_doc_id, t.to_status, t.result_doc_id,
            finished=t.to_status in ("done", "rejected")), f"transition {t.node} {t.cause}")
        node_note = note
        if t.cause == "review_approved" and t.to_status == "done":
            # (T-1): the completion record the done follows turns applied in this transaction
            # (before the attempt ends: the record is keyed by it) and the node event carries its id.
            completion_id = card_completion_ports.applied(ctx.flow_id, ctx.run_id, t.node, t.result_doc_id,
                                                          int(ctx.run["last_event_seq"]) + 1)
            if completion_id:
                node_note = {**(note or {}), "payload": {**((note or {}).get("payload") or {}),
                                                         "completion_id": completion_id}}
        if t.to_status == "done" or t.cause == "gate_rejected":
            run_store.end_attempt(ctx.run_id, t.node)                  # the node's attempt ends
        seq = emit_node_state(ctx, t.node, t.from_status, t.to_status, t.cause, t.result_doc_id, note=node_note)
        if t.result_doc_id and t.result_doc_id != t.expected_doc_id:
            result_bound(ctx.flow_id, t.node, t.result_doc_id)        # fills the line
        for p in d.propagation_new:
            if p.transition is t:
                run_store.insert_propagation(ctx.run_id, seq, p.node, p.outcome, p.status)
    for p in d.propagation_done:
        _assert_one(run_store.mark_propagation_done(ctx.run_id, p.source_event_seq), f"propagation {p}")
    if d.close:
        # D-03: the status a closed node takes waits on Q-4 / Q-6. No decided policy can ask
        # for it yet; refusing (rollback) is safer than inventing a status.
        raise NotImplementedError("closed node status is undecided (L0009 D-03)")
    entered = []
    for key in graph_execution_hooks.call("opening", ctx, d.open):
        if not graph_execution_hooks.call("can_open", ctx):
            break
        run_store.open_attempt(ctx.run_id, key, int(ctx.run["revision_no"]))   # one active per node
        dispatch = node_dispatch.dispatch(ctx, key)
        _assert_one(run_store.open_node_run(ctx.run_id, key, dispatch), f"open {key}")
        emit_node_state(ctx, key, "pending", "open", "opened", None, dispatch)
        if (ctx.node_rows.get(key) or {}).get("node_type") == SUBFLOW_START_NODE_TYPE:
            entered.append(key)
    for key in entered:
        _enter_subflow(ctx, key)
    if continuing:
        graph_execution_hooks.call("continue_approval", ctx)
    elif settle:
        settle_run(ctx)


def _enter_subflow(ctx: RunContext, key: str) -> None:
    """The start card of a subflow does no work: opened, it is done in the same step and what follows it opens as
    after any done card. Whether the run goes on is judged once, by the step that opened it."""
    d = resolve(ctx.revision, read_run_state(ctx), RunEvent(SUBFLOW_ENTERED, key),
                policies_of(run_store.policy_entries(ctx.run_id)))
    apply_decision(ctx, d, settle=False)


def settle_run(ctx: RunContext) -> None:
    """inside the step's guard after its decision: whether the run goes on (``run_state_ports.settle``)."""
    run_state_ports.settle(ctx)


def fill_line(ctx: RunContext, node_key: str, doc_id: str) -> None:
    """A document of a node's card that is not its result — the instruction its card run wrote or found
    written — takes its card line, as a bound result does (no node event)."""
    result_bound(ctx.flow_id, node_key, doc_id)


def dispatch_block(row: dict) -> Optional[dict]:
    """``dispatch`` from a node run row (``None`` when never dispatched)."""
    if row.get("dispatch_token_issued") is None:
        return None
    out = {"token_issued": bool(row["dispatch_token_issued"]), "mention_id": row.get("dispatch_mention_id"),
           "issued_to": row.get("dispatch_issued_to")}
    if row.get("dispatch_error_code"):
        out["error_code"] = row["dispatch_error_code"]
    return out


# the node wire's ``dispatch.start_failure`` — the safe detail of the admission refusal that
# made the node's current start error (``node_dispatch._start_failure_info``: code, message, phase, retryable, run_id,
# and F138's refused card AI: reason, requested_provider_id)
START_FAILURE_KEY = "start_failure"
_START_FAILURE_FIELDS = ("code", "message", "phase", "retryable", "run_id", "reason", "requested_provider_id")


def start_failure_of(row: dict) -> Optional[dict]:
    """The stored refusal detail of an open node's current start error: read from its latest node event, only when
    that event is the ``dispatch_failed`` that wrote the error the row still has (a later dispatch or event of the node
    shows none). None when nothing was kept (another failure, a record made before 0140)."""
    code = row.get("dispatch_error_code")
    if not code or row.get("status") != "open":
        return None
    event = run_store.last_node_event(row["run_id"], row["node_key"])
    if not event or event.get("cause") != "dispatch_failed":
        return None
    try:
        payload = json.loads(event.get("payload_json") or "{}")
    except ValueError:
        return None
    dispatch = payload.get("dispatch") if isinstance(payload, dict) else None
    if not isinstance(dispatch, dict) or dispatch.get("error_code") != code:
        return None
    info = dispatch.get(START_FAILURE_KEY)
    if not isinstance(info, dict) or not info.get("code"):
        return None
    return {key: info[key] for key in _START_FAILURE_FIELDS if key in info}
