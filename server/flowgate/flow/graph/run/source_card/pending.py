"""Cards of source changes that are still to be made, as the Flow's run and their own jobs ask about them.

The next card opens only when none is left (``held``): an AI must not start on a source whose changes have no card yet,
and the card must not come behind it. What is left is read from what is stored: an unfinished ``source_card_create``
job, or an edit-mode chat run whose start is kept but whose end never asked for its cards (``unasked``).

A job that waits for a card of the first line an AI works on (``wait_behind``) holds only the card the new one will
stand in front of: cards of other lines, or inside a subflow, are what it may be waiting for.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Iterable, Optional

from flowgate.delivery.gate.jobs import store
from flowgate.flow.graph.model import subflow
from flowgate.flow.graph.model.graph_model import COMMAND_NODE_TYPE
from flowgate.flow.graph.store import assignment_store, definition_store, run_store
from flowgate.infra.db import operation_job as db
from flowgate.infra.db.connection import now_iso

_log = logging.getLogger(__name__)

KIND = store.SOURCE_CARD_CREATE
CHAT_RANGE = "chat_range"               # ``origin`` and ``card`` of the job that asks for the cards of one chat run
GIVEN_UP = "recovery_required"          # tried too often in a row: the sweep and the next request open it again
UNFINISHED = (*db.WAITING_STATUSES, *db.EXECUTING_STATUSES, GIVEN_UP)
LINE_CARD_WORKING = "line_card_working"
_AT_WORK = ("open", "review")
_WITH_A_PERSON = (*_AT_WORK, "rejected")


# ── what is left ─────────────────────────────────────────────────────────────

def unasked(flow_id: str) -> list[dict]:
    """The edit-mode chat runs of the Flow that ended without asking for their cards: ``{run_id, doc_id, start_head}``.
    The run that holds the Flow's AI lease has not ended."""
    from flowgate.ai.invoke.repository import chat_ai_leases, group_ai_leases

    started = chat_ai_leases.started_runs(flow_id)
    if not started:
        return []
    asked = {store._payload_of(job).get("origin_id")
             for job in db.jobs_of_group(flow_id, KIND, (*UNFINISHED, *db.TERMINAL_STATUSES))
             if store._payload_of(job).get("origin") == CHAT_RANGE}
    live = (group_ai_leases.get(flow_id) or {}).get("run_id")
    return [run for run in started if run["run_id"] not in asked and run["run_id"] != live]


@dataclass(frozen=True)
class Held:
    """The cards that may not open now: every one, or only ``cards``."""
    every: bool = False
    cards: frozenset = frozenset()

    def free(self, keys: Iterable[str]) -> list[str]:
        return [] if self.every else [key for key in keys if key not in self.cards]


def held(flow_id: str) -> Held:
    """What may not open now. What cannot be read holds every card: the next settlement reads it again."""
    try:
        jobs = db.jobs_of_group(flow_id, KIND, UNFINISHED)
        for job in jobs:
            card = waits_behind(job)
            if card is None or not card_working(flow_id, card):
                return Held(every=True)
        if unasked(flow_id):
            return Held(every=True)
        return Held(cards=_behind_the_new_card(flow_id)) if jobs else Held()
    except Exception:
        _log.warning("source cards left in %s unreadable: no next card opens", flow_id, exc_info=True)
        return Held(every=True)


def _behind_the_new_card(flow_id: str) -> frozenset:
    """The card the waiting card will stand in front of, as the run opens it: behind discarded cards the next ones that
    are not, for a subflow its start card. Read from the latest confirmed definition each time, for a person may confirm
    another one meanwhile."""
    from flowgate.flow.graph.run import discard
    from flowgate.flow.graph.run.source_card import write

    record = definition_store.revision(flow_id, definition_store.latest_revision_no(flow_id))
    bound = (assignment_store.root_binding(flow_id) or {}).get("node_key")
    following = write.place_of(flow_id, record, bound, run_store.current_run(flow_id)).following
    if following is None:
        return frozenset()
    gone, found, seen, todo = discard.discarded(flow_id), set(), {following}, [following]
    while todo:
        key = todo.pop()
        if key not in gone:
            found.add(key)
            continue
        for edge in record["edges"]:
            if edge["source"] == key and edge["target"] not in seen:
                seen.add(edge["target"])
                todo.append(edge["target"])
    frames = subflow.frames(record["nodes"])
    return frozenset(frames[key].start if key in frames and frames[key].whole else key for key in found)


def given_up(flow_id: str) -> bool:
    """A card could not be made in many tries: the run stops with an error instead of waiting for it."""
    return bool(db.jobs_of_group(flow_id, KIND, (GIVEN_UP,)))


def reopen_given_up(flow_id: str) -> None:
    """Something new wants the next card: what was given up is tried from the start."""
    for job in db.jobs_of_group(flow_id, KIND, (GIVEN_UP,)):
        db.source_card_reopen(job["job_id"], now_iso())


# ── waiting for a card of the first line ─────────────────────────────────────

def wait_behind(node_key: str) -> dict:
    """What a job writes of itself when its card is put in once nobody works on ``node_key``."""
    return {"last_error_code": LINE_CARD_WORKING, "evidence": {"behind": node_key}}


def waits_behind(job: dict) -> Optional[str]:
    if job.get("last_error_code") != LINE_CARD_WORKING:
        return None
    return store._payload_of({"payload": job.get("evidence")}).get("behind")


def card_working(flow_id: str, node_key: str) -> bool:
    """The card is being worked on in the Flow's run: by an AI or its hand-off, by the server's commands or tests, or
    its result is being merged. A card that waits for a person is not. A subflow the run went into is worked on until
    it ends, unless every card left inside waits for a person or the run itself waits."""
    run = run_store.active_run(flow_id)
    if run is None:
        return False
    rows = {row["node_key"]: row for row in run_store.node_runs(run["run_id"])}
    nodes = (definition_store.revision(flow_id, int(run["revision_no"])) or {}).get("nodes") or []
    types = {n["node_key"]: n["node_type"] for n in nodes}
    frame = subflow.frames(nodes).get(node_key)
    if frame is None:
        return _at_work(flow_id, run, rows.get(node_key), types.get(node_key))
    inside = [rows[key] for key in frame.members if key in rows]
    if any(_at_work(flow_id, run, row, types.get(row["node_key"])) for row in inside):
        return True
    ended = (rows.get(frame.end) or {}).get("status") == "done"
    if ended or run["status"] not in (run_store.RUNNING, run_store.PAUSED):
        return False
    return not any(row["status"] in _WITH_A_PERSON for row in inside)


def _at_work(flow_id: str, run: dict, row: Optional[dict], node_type: Optional[str]) -> bool:
    from flowgate.flow.card.settings.runtime import run_reads
    from flowgate.flow.graph.run.result import integration_state

    if row is None or row["status"] not in _AT_WORK:
        return False
    if node_type == COMMAND_NODE_TYPE:
        return row["status"] == "open" and not row.get("dispatch_error_code")
    key = row["node_key"]
    return (integration_state.integrating(run["run_id"], key) or run_reads.node_running(flow_id, key)
            or run_reads.test_run_active(flow_id, key))
