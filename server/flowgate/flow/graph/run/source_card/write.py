"""The card of source changes no card made, written in the Flow guard: the revision that holds it, the Flow's draft, the
run, its finished attempt and its ledger row, together or not at all.

A person may be editing the draft. That draft is never confirmed here: the revision is made from the latest confirmed
one with only this card put in, and the same card is put into the draft, whose own changes stay unconfirmed. Where the
card is drawn is stored with it (``layout``). The run adopts the revision and the card is done in the same guard, so no
next card opens and no AI starts.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Optional

from flowgate.delivery.report.repository import tr_commit_ledger
from flowgate.flow.card.identity import card_numbers
from flowgate.flow.graph.canvas.canvas_events import publish_canvas_changed, publish_ownership_changed
from flowgate.flow.graph.canvas.flow_guard import with_flow_guard
from flowgate.flow.graph.engine import line_service
from flowgate.flow.graph.engine.engine_router import read_ownership
from flowgate.flow.graph.engine.errors import GraphApiError
from flowgate.flow.graph.engine.graph_service import as_graph, new_key, require_writable
from flowgate.flow.graph.engine.root_start import ensure_start_card
from flowgate.flow.graph.engine.run import policy_snapshot
from flowgate.flow.graph.engine.run import service as run_service
from flowgate.flow.graph.engine.run.apply import emit_node_state, emit_run_status, load_context, read_run_state
from flowgate.flow.graph.model import subflow
from flowgate.flow.graph.model.graph_model import CHAT_WORK_PALETTE_ID, EDGE_ID_PREFIX, NODE_KEY_PREFIX
from flowgate.flow.graph.model.root_binding import bindable_starts, doc_key, resolve_root
from flowgate.flow.graph.model.run_policies import policies_of
from flowgate.flow.graph.ports import card_document_ports, card_settings_ports
from flowgate.flow.graph.projection.flow_snapshot import alive_documents, read_snapshot, registered_doc_types
from flowgate.flow.graph.run import discard, editing, revision
from flowgate.flow.graph.run.execution import settle
from flowgate.flow.graph.run.source_card import layout, pending, placement
from flowgate.flow.graph.store import assignment_store, definition_store, layout_store, line_store, run_store
from flowgate.flow.graph.time_machine.operation import require_no_operation

CAUSE = "source_card"               # why the card's node event went from pending to done
FAST_FORWARD = "fast_forward"       # the attempt's integration reason: the branch only moved forward, no merge commit
_KEY_LENGTH = 12


@dataclass(frozen=True)
class Card:
    job_id: str                     # the card's keys follow from it, so a job run again finds its own card
    kind: str                       # its palette id
    label: str
    before_sha: str                 # where the branch stood before the card's first commit
    result_sha: str
    subject: str                    # of the commit ``result_sha``
    forward: bool = False
    actor: Optional[str] = None
    locale: Optional[str] = None
    chat_doc_id: Optional[str] = None
    gather_into: Optional[str] = None   # the attempt of the chat card this work may go on in


@dataclass(frozen=True)
class Written:
    node_key: str
    attempt_id: str
    gathered: bool = False


class LineCardWorking(RuntimeError):
    """``node_key`` of the first line is being worked on now: the card is put in once that has ended, behind it when it
    is done then, else in front of it."""

    def __init__(self, node_key: str) -> None:
        super().__init__(node_key)
        self.node_key = node_key


@dataclass(frozen=True)
class _Root:
    node: dict
    doc_id: str
    doc_type: str


def _digest(job_id: str, part: str) -> str:
    return hashlib.sha256(f"source-card:{part}:{job_id}".encode()).hexdigest()[:_KEY_LENGTH]


def node_key_of(job_id: str) -> str:
    return NODE_KEY_PREFIX + _digest(job_id, "card")


def put_in(group: dict, card: Card) -> Optional[Written]:
    """The card put into the Flow of ``group``, or its commits gathered into the chat card before it. None: the Flow
    keeps no cards (an earlier sequence owns it). Anything in the way raises and leaves nothing behind, as a card of the
    first line that is being worked on does (``LineCardWorking``)."""
    jobs: list = []
    written = with_flow_guard(group["group_id"], lambda: _put_in(group, card, jobs))
    for job in jobs:
        job()
    return written


def place_of(flow_id: str, record: dict, bound: Optional[str], run: Optional[dict]) -> placement.Place:
    """Where a card of source changes goes in ``record`` now."""
    lines = line_service.lines_of(flow_id, record)
    started = editing.cards_in(flow_id, editing.STARTED, run)

    def only_approval_left(key: str) -> bool:
        return (key in started and not pending.card_working(flow_id, key)
                and card_settings_ports.test_results_in(flow_id, key))

    return placement.find(record, lines.edges, lines.mainlines, bound, editing.cards_in(flow_id, ("done",), run),
                          discard.discarded(flow_id), only_approval_left)


def _working_card(flow_id: str, record: dict, bound: Optional[str], run: Optional[dict]) -> Optional[str]:
    """The first card of the first line that has started, is not done and is being worked on now. A subflow the run did
    not go into yet has not started."""
    lines = line_service.lines_of(flow_id, record)
    started = editing.cards_in(flow_id, editing.STARTED, run)
    begun = started | subflow.entered(record["nodes"], started)
    ended = placement.with_subflows(record, editing.cards_in(flow_id, ("done",), run))
    return next((key for key in placement.first_line(record, lines.edges, lines.mainlines, bound)
                 if key in begun and key not in ended and pending.card_working(flow_id, key)), None)


def _put_in(group: dict, card: Card, jobs: list) -> Optional[Written]:
    flow_id = group["group_id"]
    require_writable(flow_id)
    require_no_operation(flow_id)
    own = read_ownership(flow_id)
    if own.state in ("v01", "conflict"):
        return None
    root = _unbound_root(group, card) if own.state == "unassigned" else None
    latest = definition_store.latest_revision_no(flow_id)
    if own.state == "graph":
        record = definition_store.revision(flow_id, latest)
    else:
        record = {"nodes": [root.node] if root else [], "edges": []}
    bound = root.node["node_key"] if root else (assignment_store.root_binding(flow_id) or {}).get("node_key")
    run = run_store.current_run(flow_id)
    if run is not None and run["status"] not in (run_store.RUNNING, run_store.PAUSED, run_store.IDLE):
        raise GraphApiError(409, "graph_run_locked", {"flow_id": flow_id, "run_id": run["run_id"],
                                                      "status": run["status"]})
    working = _working_card(flow_id, record, bound, run)
    if working is not None:
        raise LineCardWorking(working)
    place = place_of(flow_id, record, bound, run)
    gathered = _gather(group, card, run, record, place.anchor)
    if gathered is not None:
        return gathered
    key = node_key_of(card.job_id)
    node = {"node_key": key, "node_type": "document", "doc_type": "T", "palette_item_id": card.kind, "label": card.label,
            "assignee_kind": None, "assignee_user_id": None, "assignee_provider_id": None}
    ids = (EDGE_ID_PREFIX + _digest(card.job_id, "in"), EDGE_ID_PREFIX + _digest(card.job_id, "out"))
    drawn = layout.read(flow_id)
    number = store_definition(group, record, latest, lambda nodes, edges, known: placement.splice(
        nodes, edges, place, node, *ids, known=known), card.actor)
    _follow_mainline(flow_id, place, key, card.actor)
    ended = {r["node_key"] for r in run_store.node_runs(run["run_id"]) if r["status"] == "done"} if run else set()
    layout.save_card(flow_id, card.actor, drawn, place, key, bound, placement.with_subflows(record, ended))
    if own.state == "unassigned":
        _take_ownership(group, number, root, card.actor)
    card_numbers.assign(flow_id, ([root.node["node_key"]] if root else []) + [key])
    card_document_ports.draft_saved(group, card.actor, [node], [], registered_doc_types(group.get("project_id")), [],
                                    locale=card.locale)
    card_settings_ports.cards_created(group, card.actor, [node])
    publish_canvas_changed(project_id=group.get("project_id"), flow_id=flow_id, reason="revision",
                           actor_user_id=card.actor, origin_client_id=None, revision_no=number)
    return _finish(group, card, key, number, run, jobs)


# ── the definition ───────────────────────────────────────────────────────────

def store_definition(group: dict, record: dict, latest: Optional[int], put, actor: Optional[str]) -> int:
    """The next revision, made from ``record`` by ``put(nodes, edges, known)``, and the Flow's draft, when it has one,
    changed the same way. ``known`` is None for the revision and ``record``'s arrows for the draft. The new number."""
    flow_id = group["group_id"]
    number = (latest or 0) + 1
    made = put(record["nodes"], record["edges"], None)
    draft = definition_store.draft(flow_id)
    source = record.get("source_draft_version") or 1
    spliced = None
    if draft is not None:
        # Written before the revision: a draft with nothing to confirm is one saved no later than its revision.
        settled = latest is not None and definition_store.settled_draft(flow_id, draft)
        spliced = put(draft["nodes"], draft["edges"], record["edges"])
        version = int(draft["draft_version"]) + 1
        _one(definition_store.bump_draft(flow_id, version - 1, actor), "draft")
        definition_store.replace_draft_content(flow_id, spliced.nodes, spliced.edges)
        source = version if settled else source
        publish_canvas_changed(project_id=group.get("project_id"), flow_id=flow_id, reason="draft", actor_user_id=actor,
                               origin_client_id=None, draft_version=version)
    definition_store.insert_revision(flow_id, number, made.nodes, made.edges, source, latest, actor)
    if draft is not None and draft.get("base_revision_no") == latest:
        _one(definition_store.rebase_draft(flow_id, version, number), "draft base")
    line_service.record_arrows(flow_id, made.nodes, made.edges, [r for r in (draft, record) if r], user_id=actor,
                               replaces=made.replaces)
    if spliced is not None:
        line_service.record_arrows(flow_id, spliced.nodes, spliced.edges,
                                   [{"nodes": made.nodes, "edges": made.edges}, draft, record], user_id=actor,
                                   replaces=spliced.replaces)
    return number


def _follow_mainline(flow_id: str, place: placement.Place, key: str, actor: Optional[str]) -> None:
    """The line of a branch card goes on through the new card to where it went on before."""
    if place.anchor is None or not line_store.available():
        return
    chosen = line_store.mainlines(flow_id).get(place.anchor)
    if chosen is None or chosen == key:
        return
    records = [definition_store.draft(flow_id), definition_store.revision(flow_id, definition_store.latest_revision_no(flow_id))]
    if any(e["source"] == key and e["target"] == chosen for r in records if r for e in r["edges"]):
        line_store.set_mainline(flow_id, place.anchor, key, actor)
        line_store.set_mainline(flow_id, key, chosen, actor)


# ── a Flow nothing was confirmed in yet ──────────────────────────────────────

def _unbound_root(group: dict, card: Card) -> Optional[_Root]:
    """The start card of the Flow's one live root, put into the draft when it is not there yet. None: no such root."""
    flow_id = group["group_id"]
    status, candidates = resolve_root(alive_documents(read_snapshot(flow_id)))
    if status != "one":
        return None
    root = candidates[0]
    doc_type = str(root.get("type_code") or "").upper()
    ensure_start_card(group, card.actor, card.locale)
    draft = definition_store.draft(flow_id)
    keys = bindable_starts(as_graph(draft), doc_type) if draft else []
    node = next((n for n in (draft or {}).get("nodes", []) if n["node_key"] in keys[:1]), None)
    return _Root(node, root["doc_id"], doc_type) if node else None


def _take_ownership(group: dict, number: int, root: Optional[_Root], actor: Optional[str]) -> None:
    """What the first confirmation of a Flow writes besides its revision."""
    flow_id = group["group_id"]
    confirmed_at = definition_store.revision(flow_id, number)["confirmed_at"]
    assignment_store.insert_assignment(flow_id, number, confirmed_at, actor)
    if root is not None:
        bind_root(flow_id, root.node["node_key"], root.doc_id, root.doc_type, number, actor)
    publish_ownership_changed(
        project_id=group.get("project_id"), flow_id=flow_id, to="graph", actor_user_id=actor, revision_no=number,
        root_binding={"node_key": root.node["node_key"], "doc_id": root.doc_id} if root else None)


def bind_root(flow_id: str, node_key: str, doc_id: str, doc_type: str, number: int, actor: Optional[str]) -> None:
    assignment_store.insert_root_binding(flow_id, node_key, doc_id, doc_type, number, actor)
    layout_store.retire(flow_id, doc_key(doc_id), "root_binding")


# ── the run ──────────────────────────────────────────────────────────────────

def _new_run(group: dict, number: int, actor: Optional[str], jobs: list):
    flow_id, project_id = group["group_id"], group.get("project_id")
    snapshot = policy_snapshot.policy_set_for_run(flow_id)
    probe = load_context({"run_id": "", "group_id": flow_id, "revision_no": number, "status": run_store.RUNNING,
                          "last_event_seq": 0, "started_by": actor}, project_id, actor)
    run = run_store.create_run(new_key(run_service.RUN_ID_PREFIX, set()), flow_id, number, actor, snapshot,
                               probe.revision)
    ctx = load_context(run, project_id, actor, jobs)
    emit_run_status(ctx, None, run_store.RUNNING, "user_start")
    take_root(ctx, policies_of(snapshot["entries"]))
    return ctx


def take_root(ctx, policies: dict) -> None:
    """The bound root card is done with its document, as at a run's start. Nothing opens after it here, so its
    propagation is spent: the next command finds the cards behind it by themselves."""
    if ctx.binding is None or ctx.root_document() is None:
        return
    before = {p["source_event_seq"] for p in run_store.pending_propagations(ctx.run_id)}
    run_service._take_root_binding(ctx, policies)
    for left in run_store.pending_propagations(ctx.run_id):
        if left["source_event_seq"] not in before:
            run_store.mark_propagation_done(ctx.run_id, int(left["source_event_seq"]))


def _finish(group: dict, card: Card, key: str, number: int, run: Optional[dict], jobs: list) -> Written:
    """The run holds the revision and the card is done in it."""
    flow_id, project_id = group["group_id"], group.get("project_id")
    if run is None:
        ctx = _new_run(group, number, card.actor, jobs)
    else:
        if not revision.adopt_revision(group, run, card.actor, jobs, keep_step=True, placed=frozenset({key})):
            raise AssertionError("the run did not take the revision of its source card")
        ctx = load_context(run, project_id, card.actor, jobs)
    _one(run_store.transition_node_run(ctx.run_id, key, "pending", None, "done", None, finished=True), "card row")
    attempt_id = run_store.insert_source_attempt(ctx.run_id, key, number, card.before_sha, card.result_sha,
                                                 FAST_FORWARD if card.forward else None)
    tr_commit_ledger.record_commit(group_id=flow_id, doc_id=ledger_document(flow_id, key, card.chat_doc_id),
                                   commit_sha=card.result_sha, commit_subject=card.subject, attempt_id=attempt_id,
                                   node_key=key)
    emit_node_state(ctx, key, "pending", "done", CAUSE, None)
    if run is None:
        reason = settle.idle_reason(ctx, run_store.node_runs(ctx.run_id), read_run_state(ctx))
        _one(run_store.set_run_status(ctx.run_id, run_store.RUNNING, run_store.IDLE, reason), "run")
        ctx.run["idle_reason"] = reason
        emit_run_status(ctx, run_store.RUNNING, run_store.IDLE,
                        settle.CAUSE_COMPLETED if reason == settle.IDLE_COMPLETED else settle.CAUSE_IDLE)
    else:
        revision.judge_idle_reason(group, run, card.actor)
    return Written(key, attempt_id)


def ledger_document(flow_id: str, key: str, chat_doc_id: Optional[str]) -> str:
    """The document the ledger row names: the card's report, else its instruction, else the chat, else the Flow's root
    or any other live document of it."""
    own = card_document_ports.card_line_doc_ids(flow_id, node_key=key)
    if own or chat_doc_id:
        return own[-1] if own else chat_doc_id
    alive = alive_documents(read_snapshot(flow_id))
    found = resolve_root(alive)[1] or alive
    if not found:
        raise GraphApiError(409, "source_card_document_missing", {"flow_id": flow_id})
    return found[0]["doc_id"]


# ── gathering ────────────────────────────────────────────────────────────────

def _gather(group: dict, card: Card, run: Optional[dict], record: dict, anchor: Optional[str]) -> Optional[Written]:
    """The work goes on in the chat card right before it, whose name stays. None: it needs a card of its own."""
    if card.kind != CHAT_WORK_PALETTE_ID or not card.gather_into or run is None:
        return None
    node = next((n for n in record["nodes"] if n["node_key"] == anchor), {})
    if node.get("palette_item_id") != CHAT_WORK_PALETTE_ID:
        return None
    if run_store.current_attempts(run["run_id"]).get(anchor) != card.gather_into:
        return None
    done = any(r["node_key"] == anchor and r["status"] == "done" for r in run_store.node_runs(run["run_id"]))
    row = tr_commit_ledger.by_attempt(card.gather_into)
    if not done or not row or row["state"] != "live" or row.get("reopened_terminal_at"):
        return None
    _one(run_store.move_source_attempt(card.gather_into, row["commit_sha"], card.result_sha), "gathered attempt")
    _one(tr_commit_ledger.move_live_commit(card.gather_into, card.result_sha, card.subject), "gathered ledger row")
    publish_canvas_changed(project_id=group.get("project_id"), flow_id=group["group_id"], reason="documents",
                           actor_user_id=card.actor, origin_client_id=None)
    return Written(anchor, card.gather_into, gathered=True)


def _one(affected: int, what: str) -> None:
    if affected != 1:
        raise AssertionError(f"source card write missed its row: {what}")
