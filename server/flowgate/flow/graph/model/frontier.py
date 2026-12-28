"""Frontier Resolver (execution resolver) — a pure function of
(revision, run state, event, policies) -> decision. It knows no DB, HTTP or token.

Node events go through the earlier implementation transition table and the document-argument check
(``transition_doc``); anything invalid is ``ignored`` (idempotent, the earlier implementation E-20 / E-36). A result
event (approval / rejection) is propagated at once while the run is running, or recorded as a
``pending`` propagation while it is stopped. Control events (``start``, ``resume``) never touch
the node table: they open start nodes and drain pending propagations in ``source_event_seq``
order. Every rule that the design has not answered comes from a policy slot; a slot the revision's
structure does not need (``run_policies.required_policies``) is not asked — a single plain
out-edge is simply followed and a node with one in-edge simply opens.

a propagation waits (``pending``) whenever the run is not ``running`` (paused, idle), and in
a step command also when it would open a node outside the step's targets (``RunState.in_command``).
WP-3 (revision, revised): an idle run is no longer one wait — a person's decision on an idle run that may be
taken back to running (``RunState.approval_wakes``: not stopped, no Time Machine operation unfinished, not inside an
explicit command, the run holding its Flow; ``wake_graph_run``'s conditions) propagates at once and opens the next
cards, as on a running run (``defers``); the caller takes the run back to running before the openings
(``graph_execution_hooks`` ``wake_approval``). A paused run, a stopped one and one under a Time Machine operation still
wait, and a step still opens only its targets. A command
(``start``, ``command`` = a new step / full command, ``resume`` = the paused command going on) drains what waits
and then opens the run candidates (``run_candidates``: run scope targets that are pending with every predecessor
done), so a node that became runnable without a propagation (a node added after a done node) opens as well.

Hold: the caller passes the Flow's held node keys (``RunState.held``, the cards whose ``hold``
setting is on). ``openable_only`` — the one step every opening goes through (the start node, a propagation's opening,
a rejection path, the run candidates) — never opens a held node: it stays ``pending``, so its successors and the joins
they enter wait as the propagation structure already makes them wait, and branches without it go on. Hold only bounds
the opening: a held node already open / in review goes on. Once released, the next command's run candidates open it.

Discard: a discarded card is passed over, never opened. It counts as finished only once every card before it is done, so
what is below it waits for those cards (``waited_for``) and opens when the last of them is approved (``next_cards``).
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any, Iterable, Mapping, Optional

from flowgate.flow.graph.model.graph_model import (
    ROOT_DOC_TYPES, SUBFLOW_END_NODE_TYPE, SUBFLOW_FRAME_TYPES, SUBFLOW_START_NODE_TYPE, Graph, GraphEdge,
)
from flowgate.flow.graph.model.run_policies import required_policies
from flowgate.flow.graph.model.run_scope_ports import run_scope

# ``commands_succeeded``: every command of a command card (node type ``exec``) ended with success.
# ``subflow_entered``: the start card of a subflow opened; it does no work, so it is done in the same step.
SUBFLOW_ENTERED = "subflow_entered"
# ``source_put_in``: the server put the work of a source card in again (``run.source_card.rerun``); no approval.
JOIN_MERGED = "join_merged"
SOURCE_PUT_IN = "source_put_in"
NODE_EVENTS = ("result_submitted", "revised", "review_approved", "review_rejected", "gate_confirmed", "gate_rejected",
               JOIN_MERGED, SOURCE_PUT_IN, "commands_succeeded", SUBFLOW_ENTERED)
CONTROL_EVENTS = ("start", "resume", "command")
MODE_STEP, MODE_FULL = "step", "full"
RUN_MODES = (MODE_STEP, MODE_FULL)

# node events only (``opened`` is applied by the decision, ``root_bound_start`` by
# the run start). Any other (status, cause) pair is invalid.
_TRANSITIONS = {
    ("pending", "opened"): "open",
    ("open", "result_submitted"): "review",
    ("review", "review_approved"): "done",
    ("review", "review_rejected"): "rejected",
    ("rejected", "revised"): "review",
    ("review", "revised"): "review",
    ("open", "gate_confirmed"): "done",
    ("open", "gate_rejected"): "rejected",
    # A join card is done once its incoming lines are merged into its own line (``run.result.join``)
    ("open", "join_merged"): "done",
    ("open", SOURCE_PUT_IN): "done",
    ("open", "commands_succeeded"): "done",
    ("open", SUBFLOW_ENTERED): "done",
}
_OUTCOME = {"review_approved": "approved", "gate_confirmed": "approved", "join_merged": "approved",
            SOURCE_PUT_IN: "approved", "commands_succeeded": "approved", SUBFLOW_ENTERED: "approved",
            "review_rejected": "rejected", "gate_rejected": "rejected"}


class ProgrammingError(Exception):
    """An event or outcome the resolver has no branch for (L0009 §2.6.4 ``else`` rows)."""


@dataclass(frozen=True)
class NodeRun:
    node_key: str
    status: str
    result_doc_id: Optional[str] = None


@dataclass(frozen=True)
class PendingPropagation:
    node_key: str
    outcome: str                     # "approved" | "rejected"
    source_event_seq: int


@dataclass
class RunState:
    status: str                                              # run.status
    node_runs: dict[str, NodeRun] = field(default_factory=dict)
    pending: list[PendingPropagation] = field(default_factory=list)
    open_decided: frozenset = frozenset()
    has_active_attempts: bool = False  # compatibility name: requested/running AI executions
    mode: str = MODE_FULL              # the command the run goes on with
    step_targets: Optional[frozenset] = None   # a step's targets; None: a full command or a step not begun yet
    held: frozenset = frozenset()      # never opened — the held node keys (and a bound node waiting for its root)
    approval_wakes: bool = False       # WP-3: an idle run a person's decision takes back to running
    # Discarded cards — never opened (they are in ``held`` too) and never waited for themselves: a card behind one
    # waits for the cards before it instead (``waited_for``), and a discarded run target counts as finished.
    discarded: frozenset = frozenset()
    # The cards a command given for one subflow may open; None: a command for the whole Flow.
    command_range: Optional[frozenset] = None
    # End cards of subflows with a discarded card inside -> the cards inside they wait for besides their arrows.
    end_waits: Mapping[str, frozenset] = field(default_factory=dict)

    def node(self, key: str) -> Optional[NodeRun]:
        return self.node_runs.get(key)

    def in_command(self, key: str) -> bool:
        """may the current command open ``key``? A step opens only its targets, a command for one subflow only the
        cards inside it."""
        if self.command_range is not None and key not in self.command_range:
            return False
        return self.mode != MODE_STEP or self.step_targets is None or key in self.step_targets

    def done(self, key: str) -> bool:
        node = self.node_runs.get(key)
        return node is not None and node.status == "done"

    def finished(self, key: str) -> bool:
        """``key`` is done or discarded: nothing is left to do in it. The cards before a discarded one may still be
        at work, so what one card waits for is asked with ``waited_for``."""
        return key in self.discarded or self.done(key)

    def open_nodes(self) -> list[str]:
        return sorted(k for k, n in self.node_runs.items() if n.status == "open")


@dataclass(frozen=True)
class RunEvent:
    kind: str
    node: Optional[str] = None
    doc_id: Optional[str] = None
    replaces: Optional[str] = None


@dataclass(frozen=True, eq=False)
class Transition:
    node: str
    from_status: str
    to_status: str
    cause: str
    expected_doc_id: Optional[str]   # the conditional-update baseline
    result_doc_id: Optional[str]


@dataclass(frozen=True)
class NewPropagation:
    node: str
    outcome: str
    status: str                      # "pending" | "done"
    transition: Transition           # the node transition whose event becomes source_event_seq


@dataclass
class Decision:
    node_transitions: list[Transition] = field(default_factory=list)
    propagation_new: list[NewPropagation] = field(default_factory=list)
    propagation_done: list[PendingPropagation] = field(default_factory=list)
    open: list[str] = field(default_factory=list)
    close: list[str] = field(default_factory=list)
    run_transition: Optional[str] = None
    ignored: bool = False

    def add(self, other: "Decision") -> "Decision":
        self.node_transitions += other.node_transitions
        self.propagation_new += other.propagation_new
        self.propagation_done += other.propagation_done
        self.open += other.open
        self.close += other.close
        if other.run_transition is not None:
            self.run_transition = other.run_transition
        return self


def local_transition(status: str, cause: str) -> Optional[str]:
    return _TRANSITIONS.get((status, cause))


def virtual(s: RunState, d: Decision) -> RunState:
    """``s ⊕ d``: the state with the decision applied (pure; nothing is written)."""
    nodes = dict(s.node_runs)
    for t in d.node_transitions:
        nodes[t.node] = NodeRun(t.node, t.to_status, t.result_doc_id)
    for key in d.open:
        if key in nodes:
            nodes[key] = replace(nodes[key], status="open")
    for key in d.close:
        if key in nodes:
            nodes[key] = replace(nodes[key], status="closed")
    done = set(d.propagation_done)
    status = "idle" if d.run_transition == "completed" else s.status
    return RunState(status, nodes, [p for p in s.pending if p not in done],
                    s.open_decided | frozenset(d.open), s.has_active_attempts, s.mode, s.step_targets, s.held,
                    s.approval_wakes, s.discarded, s.command_range, s.end_waits)


def transition_doc(s: RunState, nr: NodeRun, event: RunEvent) -> Any:
    """the node's result_doc_id after the event, or ``"invalid"``."""
    taken = {x.result_doc_id for x in s.node_runs.values() if x.node_key != nr.node_key and x.result_doc_id}
    if event.kind == "result_submitted":
        if nr.result_doc_id is not None or event.doc_id is None or event.doc_id in taken:
            return "invalid"
        return event.doc_id
    if event.kind == "revised":
        if event.replaces is None or event.replaces != nr.result_doc_id:
            return "invalid"
        if event.doc_id is None or event.doc_id == nr.result_doc_id or event.doc_id in taken:
            return "invalid"
        return event.doc_id
    if event.kind in ("review_approved", "review_rejected"):
        if event.doc_id is None or event.doc_id != nr.result_doc_id:
            return "invalid"
        return nr.result_doc_id
    if event.kind in ("gate_confirmed", "gate_rejected", JOIN_MERGED, SOURCE_PUT_IN, "commands_succeeded",
                      SUBFLOW_ENTERED):
        return nr.result_doc_id
    return "invalid"


def resolve(revision: Graph, state: RunState, event: RunEvent, policies: Mapping[str, Any]) -> Decision:
    if event.kind in CONTROL_EVENTS:
        return resolve_control(revision, state, event, policies)
    return resolve_node_event(revision, state, event, policies, defer=defers(state))


def defers(s: RunState) -> bool:
    """a result's propagation waits unless the run is running (paused, idle).

    WP-3 (revision, revised): nor on an idle run a person's decision takes back to running
    (``RunState.approval_wakes``) — the earlier change the earlier implementation contract that a person's approval moves the node on, with
    no further resume. A paused run, a stopped run (idle reason ``stopped``) and a run under a Time Machine operation
    still wait for the next command; a step still opens only its targets (``RunState.in_command``)."""
    if s.status == "running":
        return False
    return not (s.status == "idle" and s.approval_wakes)


def resolve_node_event(revision: Graph, s: RunState, event: RunEvent, policies: Mapping[str, Any],
                       defer: bool) -> Decision:
    d = Decision()
    nr = s.node(event.node or "")
    to = local_transition(nr.status, event.kind) if nr is not None and event.kind in NODE_EVENTS else None
    if nr is None or to is None:
        d.ignored = True
        return d
    doc = transition_doc(s, nr, event)
    if doc == "invalid":
        d.ignored = True
        return d
    t = Transition(event.node, nr.status, to, event.kind, nr.result_doc_id, doc)
    d.node_transitions.append(t)
    outcome = _OUTCOME.get(event.kind)
    if outcome is None:
        return d                                                  # result_submitted / revised
    if defer:
        d.propagation_new.append(NewPropagation(event.node, outcome, "pending", t))
        return d
    follow = propagate(revision, virtual(s, d), event.node, outcome, policies)
    if not all(s.in_command(key) for key in follow.open):         # a step: waits for the next command
        d.propagation_new.append(NewPropagation(event.node, outcome, "pending", t))
        return d
    d.add(follow)
    d.propagation_new.append(NewPropagation(event.node, outcome, "done", t))
    d.add(completion_check(revision, virtual(s, d), policies))
    return d


def resolve_control(revision: Graph, s: RunState, event: RunEvent, policies: Mapping[str, Any]) -> Decision:
    """``start`` / ``command`` begin a command (the caller passes no step targets: a step's targets are what it
    opens), ``resume`` goes on with the paused one. Each drains what waits, then opens the run candidates."""
    d = Decision()
    if event.kind == "start":
        d.open += [key for key in openable_only(s, policies["start_node"].select(revision, s)) if s.in_command(key)]
    elif event.kind not in ("resume", "command"):
        raise ProgrammingError(f"unknown control event {event.kind}")
    d.add(drain_pending(revision, virtual(s, d), policies))
    d.open += command_candidates(revision, virtual(s, d))
    d.add(completion_check(revision, virtual(s, d), policies))
    return d


def opened_through(revision: Graph, s: RunState, opened, policies: Mapping[str, Any]) -> list[str]:
    """The cards that open with ``opened`` because the start card of a subflow among them is done at once: what
    follows the start card and, when that is the end card (no card inside to run, whether the arrow start -> end is
    drawn or stands in for the cards left out), what follows the end card too. ``s`` is the state before ``opened``
    open. A step counts them as opened by itself, so a subflow takes no step of its own."""
    types = {n.key: n.node_type for n in revision.nodes}
    s = virtual(replace(s, step_targets=None), Decision(open=list(opened)))
    out: list[str] = []
    queue = [key for key in opened if types.get(key) == SUBFLOW_START_NODE_TYPE]
    while queue:
        key = queue.pop(0)
        kind = JOIN_MERGED if types.get(key) == SUBFLOW_END_NODE_TYPE else SUBFLOW_ENTERED
        d = resolve_node_event(revision, s, RunEvent(kind, key), policies, defer=False)
        s = virtual(s, d)
        out += d.open
        queue += [k for k in d.open if types.get(k) in SUBFLOW_FRAME_TYPES]
    return out


def drain_pending(revision: Graph, s: RunState, policies: Mapping[str, Any]) -> Decision:
    """Pending propagations in ``source_event_seq`` order; in a step, one that would open a node outside the step's
    targets keeps waiting."""
    d = Decision()
    for p in sorted(s.pending, key=lambda p: (p.source_event_seq, p.node_key)):
        follow = propagate(revision, virtual(s, d), p.node_key, p.outcome, policies)
        if not all(s.in_command(key) for key in follow.open):
            continue
        d.add(follow)
        d.propagation_done.append(p)
    return d


def waited_for(edges: Iterable[tuple[str, str]], discarded, keys: Iterable[str]) -> dict[str, set[str]]:
    """``{key: the cards it waits for}`` over ``(source, target)`` edges: its predecessors, with a discarded one
    replaced by the cards that one waits for itself (however many follow each other). A discarded card with nothing
    before it adds nothing to wait for."""
    sources: dict[str, set[str]] = {}
    for source, target in edges:
        sources.setdefault(target, set()).add(source)
    out: dict[str, set[str]] = {}
    for key in keys:
        found, seen, todo = set(), {key}, [key]
        while todo:
            for source in sources.get(todo.pop(), set()) - seen:
                seen.add(source)
                if source in discarded:
                    todo.append(source)
                else:
                    found.add(source)
        out[key] = found
    return out


def _pairs(revision: Graph) -> list[tuple[str, str]]:
    return [(e.source, e.target) for e in revision.live_edges()]


def run_candidates(revision: Graph, s: RunState) -> list[str]:
    """the run scope targets that are ``pending`` with every card they wait for ``done`` (``waited_for``), in revision
    order (``openable_only``; not held). Pure; every command calls it after ``drain_pending`` (the revision move of
    as well)."""
    targets = run_scope(revision).targets
    keys = [key for key in revision.node_keys() if key in targets]
    waited = waited_for(_pairs(revision), s.discarded, keys)
    return openable_only(s, [key for key in keys if all(s.done(p) for p in waited[key])])


def command_candidates(revision: Graph, s: RunState) -> list[str]:
    """The run candidates the current command may open (a step: its targets only)."""
    return [key for key in run_candidates(revision, s) if s.in_command(key)]


def out_edges(revision: Graph, node: str) -> list[GraphEdge]:
    return [e for e in revision.live_edges() if e.source == node]


def in_edge_states(revision: Graph, s: RunState, target: str) -> list[dict]:
    """Per incoming edge: ``completed`` (source done), ``not_run`` (source not finished), else ``inactive``. A
    discarded source is ``completed`` once every card it waits for is done (``waited_for``), ``not_run`` before."""
    edges = [e for e in revision.live_edges() if e.target == target]
    waited = waited_for(_pairs(revision), s.discarded, {e.source for e in edges} & s.discarded)
    out = []
    for e in edges:
        status = (s.node(e.source) or NodeRun(e.source, "pending")).status
        if e.source in waited:
            state = "completed" if all(s.done(p) for p in waited[e.source]) else "not_run"
        elif status == "done":
            state = "completed"
        else:
            state = "not_run" if status in ("pending", "open", "review") else "inactive"
        out.append({"edge_id": e.edge_id, "source": e.source, "state": state})
    return out


def next_cards(revision: Graph, s: RunState, node: str, policies: Mapping[str, Any], needed: set[str]) -> list[str]:
    """The cards the approval of ``node`` moves on to: its targets, with a discarded one replaced by the cards below
    it."""
    found, seen, todo = set(), {node}, [node]
    while todo:
        key = todo.pop()
        edges = out_edges(revision, key)
        if "edge_condition" in needed:
            edges = list(policies["edge_condition"].select(key, result_of(s, key), edges))
        for target in {e.target for e in edges} - seen:
            seen.add(target)
            if target in s.discarded:
                todo.append(target)
            else:
                found.add(target)
    return sorted(found)


def propagate(revision: Graph, s: RunState, node: str, outcome: str, policies: Mapping[str, Any]) -> Decision:
    d = Decision()
    needed = required_policies(revision)
    if outcome == "approved":
        candidates = []
        for target in next_cards(revision, s, node, policies, needed):
            states = in_edge_states(revision, s, target)
            if any(edge["source"] in s.discarded and edge["state"] != "completed" for edge in states):
                continue                                          # another card before the discarded one goes on
            if "join" in needed and len(states) >= 2 and policies["join"].openable(target, states) != "open":
                continue
            candidates.append(target)
        # the card before a discarded one leads to no opening by its arrow: the end card may have waited for it
        candidates += [end for end, waits in s.end_waits.items() if node in waits and end not in candidates]
        if "parallelism" in needed:
            candidates = list(policies["parallelism"].admit(candidates, s.open_nodes()))
        d.open += openable_only(s, candidates)
    elif outcome == "rejected":
        rejected = revision.node(node)
        if rejected is None or not (rejected.node_type == "gate" or
                                    (rejected.node_type == "document" and rejected.doc_type in ROOT_DOC_TYPES)):
            return d  # ordinary card rejection never routes to another node
        to_open, to_close = policies["rejection_path"].route(node, revision, s)
        d.open += openable_only(s, list(to_open))
        d.close += list(to_close)
    else:
        raise ProgrammingError(f"unknown outcome {outcome}")
    return d


def openable_only(s: RunState, nodes) -> list[str]:
    """Only ``pending`` nodes not already chosen are opened; order kept, no repeats. a held
    node (``RunState.held``) is never opened, an end card not before the cards inside it waits for
    (``RunState.end_waits``)."""
    out: list[str] = []
    for key in nodes:
        nr = s.node(key)
        if nr is not None and nr.status == "pending" and key not in s.open_decided and key not in out \
                and key not in s.held and all(s.finished(k) for k in s.end_waits.get(key, ())):
            out.append(key)
    return out


def result_of(s: RunState, node: str) -> dict:
    nr = s.node(node)
    return {"status": nr.status if nr else None, "result_doc_id": nr.result_doc_id if nr else None}


def completion_check(revision: Graph, s: RunState, policies: Mapping[str, Any]) -> Decision:
    if policies["completion"].is_complete(revision, s):
        return Decision(run_transition="completed")
    return Decision()
