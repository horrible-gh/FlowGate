"""Run store: runs, policy snapshot entries, node runs, token map, run events, propagations.

DB0010 T15~T20 (migration 144_graph_runs.sql), queries §4.4 / §4.5 Q-R8~Q-R15 and Q-W10~Q-W17.
Every write here runs inside a Flow guard. Conditional updates return the affected
row count; the caller asserts it (a mismatch is a rollback, DB0010 §5.2).

(migration 148_graph_node_run_stage.sql): an AI node run records the stage of its card
run (``stage``: ``instruction`` while its instruction AI writes the card's instruction, ``result`` while its
run AI writes the node's result; NULL for a node no AI starts) and the instruction its result stage was
given (``instruction_doc_id``). When the instruction stage ends (the move to the result stage, or the stage's
failure) it records the registration boundary of the node's result (``result_event_floor``, ``mark_result_floor``):
a document the node's tokens registered up to it belongs to the instruction stage, never to the result. A node token
records the stage it belongs to (``graph_run_token_map.stage``): an AI start's token the stage its AI was started for,
the dispatch token (NULL when mapped) the instruction stage once a registration with it reached the result binder during
that stage (``mark_token_stage``). What an instruction token registered is never the node's result, whenever the
registration is consumed (the inbox contacts the Graph before it consumes the token) or committed.

(migration 151_graph_run_state_attempts.sql): a run is ``running``, ``paused`` or ``idle``
(``idle_reason``) and keeps its Flow (``active_group_id``) when it goes idle; it goes on with the next step / full
command (``run_mode``, a step's targets in ``step_node_keys``). Rows written before are read as their new state
(``_normalize``: completed -> idle (completed), stopped -> paused) and a conditional status update matches the old
stored value as well; a legacy completed row gave its Flow up and takes it back only through ``claim_flow``. Every
opening of a node is an attempt (``graph_node_attempts``, one active per node) and a node token is mapped to the
attempt it was issued for (``graph_run_token_map.attempt_id``).
"""
from __future__ import annotations

import json
import secrets
from typing import Optional

import sqlalchemy as sa

from flowgate.flow.graph.model.graph_model import BASE_PULL_PALETTE_ID, Graph
from flowgate.flow.graph.model.run_scope_ports import run_scope

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store
from flowgate.shared import ai_run_ports

from flowgate.flow.graph.store.layout_store import utc_now_ms

RUN_TABLE = "graph_runs"

RUNNING, PAUSED, IDLE = "running", "paused", "idle"
MODE_STEP, MODE_FULL = "step", "full"
IDLE_COMPLETED = "completed"
# The stored values a status stands for: rows before migration 151 keep their old status.
_STORED_STATUS = {RUNNING: (RUNNING,), PAUSED: (PAUSED, "stopped"), IDLE: (IDLE, "completed")}
_LEGACY_STATUS = {"stopped": (PAUSED, None), "completed": (IDLE, IDLE_COMPLETED)}
ATTEMPT_ACTIVE, ATTEMPT_ENDED = "active", "ended"
# T-B4d (, the earlier implementation 1.1 MAP_KIND): the token map kinds; NULL is a mapping made before migration 154.
MAP_DISPATCH, MAP_AI_START, MAP_ATTEMPT = "dispatch", "ai_start", "attempt"
MAP_KINDS = (MAP_DISPATCH, MAP_AI_START, MAP_ATTEMPT)
ATTEMPT_ID_PREFIX = "att_"

_r = tables.graph_runs.c
_policy = tables.graph_run_policy_entries.c
_n = tables.graph_node_runs.c
_a = tables.graph_node_attempts.c
_exec = tables.graph_attempt_runs.c
_request = tables.graph_run_command_requests.c
_m = tables.graph_run_token_map.c
_t = tables.tokens.c
_e = tables.graph_run_events.c
_p = tables.graph_propagations.c
_w = tables.workflow_events.c
_d = tables.documents.c
_q = tables.questions.c
_qi = tables.question_items.c

_RUN_COLUMNS = (
    _r.run_id, _r.group_id, _r.revision_no, _r.status, _r.active_group_id, _r.started_at, _r.started_by, _r.stopped_at,
    _r.finished_at, _r.last_event_seq, _r.policy_source, _r.policy_set_id, _r.policy_set_version, _r.policy_digest,
    _r.updated_at, _r.run_mode, _r.idle_reason, _r.step_node_keys,
)
_NODE_RUN_COLUMNS = (
    _n.run_id, _n.node_key, _n.status, _n.result_doc_id, _n.root_bound, _n.opened_at, _n.finished_at,
    _n.dispatch_token_issued, _n.dispatch_issued_to, _n.dispatch_mention_id, _n.dispatch_error_code, _n.stage,
    _n.instruction_doc_id, _n.result_event_floor, _n.updated_at,
)


def _equals(column, value):
    """For the nullable columns and the text primary keys (SQLite lets them hold NULL), which ``== None`` would match:
    a missing value matches no row."""
    return sa.null() if value is None else column == value


def available() -> bool:
    """False until migration 144 is applied (callers then see "no run")."""
    return get_store().table_exists(RUN_TABLE)


def _one(sql, params: Optional[list] = None) -> Optional[dict]:
    """``sql``: SQL text with its ``params``, or a SQLAlchemy statement, which holds its values."""
    row = get_store()._fetch_one(sql, params)
    return dict(row) if row else None


def _all(sql, params: Optional[list] = None) -> list[dict]:
    return [dict(r) for r in get_store()._fetch_all(sql, params) or []]


def _affected(sql, params: Optional[list] = None) -> int:
    return get_store()._execute_affected(sql, params)


def _matched(update, rows) -> int:
    """The rows ``update`` found, also those that already held its values; ``rows`` selects by its conditions."""
    return get_store()._execute_matched(update, rows)


def _normalize(row: Optional[dict]) -> Optional[dict]:
    """a run row as its state now reads — a legacy status as its new one, no mode as ``full``, the step
    targets as a list (None for a full command) and the subflow the command is for (``command_subflow``, None: the whole
    Flow; ``command_json``)."""
    if row is None:
        return None
    if row.get("status") in _LEGACY_STATUS:
        status, reason = _LEGACY_STATUS[row["status"]]
        row["status"] = status
        row["idle_reason"] = row.get("idle_reason") or reason
    row["run_mode"] = row.get("run_mode") or MODE_FULL
    raw = row.get("step_node_keys")
    keys, row["command_subflow"] = json.loads(raw) if raw else None, None
    if isinstance(keys, dict):
        keys, row["command_subflow"] = keys.get("cards"), keys.get("subflow")
    row["step_node_keys"] = [str(k) for k in keys] if keys is not None else None
    return row


def command_json(step_node_keys: Optional[list[str]], subflow_key: Optional[str]) -> Optional[str]:
    """What ``step_node_keys`` stores for a command: a step's targets as a list as before, and for a command given for
    one subflow an object that names it too (``{"subflow": key, "cards": targets or null}``)."""
    keys = list(step_node_keys) if step_node_keys is not None else None
    if subflow_key is not None:
        return json.dumps({"subflow": subflow_key, "cards": keys})
    return json.dumps(keys) if keys is not None else None


def completed(run: Optional[dict]) -> bool:
    """The run's targets are all done (idle with the reason ``completed``; a legacy ``completed`` row reads so)."""
    return bool(run) and run.get("status") == IDLE and run.get("idle_reason") == IDLE_COMPLETED


# ── Runs (T15) / policy snapshot (T16) ───────────────────────────────────────

def active_run(flow_id: str) -> Optional[dict]:
    """Q-R8: the run of the Flow — running, paused or idle (an idle run keeps its Flow)."""
    if not available():
        return None
    return _normalize(_one(sa.select(*_RUN_COLUMNS).where(_equals(_r.active_group_id, flow_id))))


def current_run(flow_id: str) -> Optional[dict]:
    """The Flow holder, or its latest pre-151 completed run awaiting a new command.

    Reads do not claim the Flow; the command does so under its Flow guard. Never
    select an older completed run when a later run exists.
    """
    run = active_run(flow_id)
    if run is not None or not available():
        return run
    latest = _one(sa.select(*_RUN_COLUMNS).where(_r.group_id == flow_id)
                  .order_by(_r.started_at.desc(), _r.run_id.desc()).limit(1))
    if latest is not None and latest["status"] == "completed" and latest.get("active_group_id") is None:
        return _normalize(latest)
    return None


def project_active_runs(project_id: str) -> list[dict]:
    """``active_run`` of every Flow of one project in one read."""
    if not available():
        return []
    prefix = f"{project_id}."
    escaped = prefix.replace("!", "!!").replace("%", "!%").replace("_", "!_")
    rows = _all(sa.select(*_RUN_COLUMNS).where(_r.active_group_id.like(escaped + "%", escape="!")))
    return [_normalize(r) for r in rows if str(r.get("active_group_id") or "").startswith(prefix)]


def run_by_id(run_id: str) -> Optional[dict]:
    """Q-R15."""
    if not available():
        return None
    return _normalize(_one(sa.select(*_RUN_COLUMNS).where(_equals(_r.run_id, run_id))))


def list_runs(flow_id: str, limit: int, offset: int) -> tuple[list[dict], int]:
    """Q-R14: newest first, and the total."""
    if not available():
        return [], 0
    rows = _all(sa.select(*_RUN_COLUMNS).where(_r.group_id == flow_id)
                .order_by(_r.started_at.desc(), _r.run_id.desc()).limit(limit).offset(offset))
    total = _one(sa.select(sa.func.count().label("n")).select_from(tables.graph_runs)
                 .where(_r.group_id == flow_id)) or {}
    return [_normalize(r) for r in rows], int(total.get("n") or 0)


def policy_entries(run_id: str) -> dict[str, dict]:
    """Q-R10: ``{policy_key: {value, impl_version}}``."""
    rows = _all(sa.select(_policy.policy_key, _policy.policy_value, _policy.impl_version)
                .where(_policy.run_id == run_id))
    return {r["policy_key"]: {"value": r["policy_value"], "impl_version": r["impl_version"]} for r in rows}


def active_policy_triples() -> list[dict]:
    """Q-R7: implementations named by the Flows' runs — running, paused or idle (start-up restore check)."""
    if not available():
        return []
    return _all(sa.select(_policy.policy_key, _policy.policy_value, _policy.impl_version).distinct()
                .select_from(tables.graph_run_policy_entries).join(tables.graph_runs, _r.run_id == _policy.run_id)
                .where(_r.active_group_id.is_not(None)))


def create_run(run_id: str, flow_id: str, revision_no: int, by: Optional[str], snapshot: dict,
               revision: Graph, mode: str = MODE_FULL) -> dict:
    """Q-W10: run, snapshot and pending rows for run_scope targets only.

    Excluded cards remain in the revision/projection without a node_run. Existing
    runs are not rewritten; completion independently ignores their excluded rows.
    the run starts running with the command ``mode``; a step's targets are set by its command.
    """
    targets = run_scope(revision).targets
    node_keys = [key for key in revision.node_keys() if key in targets]
    store = get_store()
    now = utc_now_ms()
    store._execute(sa.insert(tables.graph_runs).values(
        run_id=run_id, group_id=flow_id, revision_no=revision_no, status="running", active_group_id=flow_id,
        started_at=now, started_by=by, last_event_seq=0, policy_source=snapshot["source"],
        policy_set_id=snapshot["set_id"], policy_set_version=snapshot["set_version"],
        policy_digest=snapshot["digest"], updated_at=now, run_mode=mode))
    for key, entry in snapshot["entries"].items():
        store._execute(sa.insert(tables.graph_run_policy_entries).values(
            run_id=run_id, policy_key=key, policy_value=entry["value"], impl_version=entry["impl_version"]))
    for key in node_keys:
        store._execute(sa.insert(tables.graph_node_runs).values(
            run_id=run_id, node_key=key, status="pending", root_bound=0, updated_at=now))
    ai_run_ports.chat_cards_changed(flow_id=flow_id)
    return run_by_id(run_id) or {}


def set_run_status(run_id: str, expected: str, status: str, idle_reason: Optional[str] = None) -> int:
    """Q-W17: pause (running -> paused), go on (paused / idle -> running), go idle (running -> idle with
    ``idle_reason``). An idle run keeps its Flow (``active_group_id``); ``finished_at`` is when it went idle.
    an idle run whose card's question an AI holds pauses too (idle -> paused); a paused run has no idle
    reason and no idle time, so both are cleared (a running run's are null already).
    A run that leaves or reaches idle locks or frees its Flow, which the chat screens show."""
    moved = _set_run_status(run_id, expected, status, idle_reason)
    if moved and IDLE in (expected, status):
        ai_run_ports.chat_cards_changed(run_id=run_id)
    return moved


def _set_run_status(run_id: str, expected: str, status: str, idle_reason: Optional[str]) -> int:
    now = utc_now_ms()
    this_run = _equals(_r.run_id, run_id)
    as_expected = _r.status.in_(_STORED_STATUS.get(expected, (expected,)))
    if status == PAUSED:
        return _affected(sa.update(tables.graph_runs).where(this_run, as_expected).values(
            status="paused", stopped_at=now, finished_at=None, idle_reason=None, updated_at=now))
    if status == RUNNING:
        return _affected(sa.update(tables.graph_runs).where(this_run, as_expected).values(
            status="running", stopped_at=None, finished_at=None, idle_reason=None, updated_at=now))
    if status == IDLE:
        if not idle_reason:
            raise ValueError("an idle run needs its reason")
        return _affected(sa.update(tables.graph_runs).where(this_run, as_expected).values(
            status="idle", idle_reason=idle_reason, finished_at=now, updated_at=now))
    raise ValueError(status)


def set_idle_reason(run_id: str, idle_reason: str) -> int:
    """an idle run's reason after a node event while idle (an approval, a gate decision)."""
    return _affected(sa.update(tables.graph_runs).where(_equals(_r.run_id, run_id), _r.status == "idle")
                     .values(idle_reason=idle_reason, updated_at=utc_now_ms()))


def set_run_command(run_id: str, mode: str, step_node_keys: Optional[list[str]],
                    subflow_key: Optional[str] = None) -> int:
    """the command a running run goes on with — ``mode``, a step's targets (None: no step targets
    yet / a full command) and the subflow it is for (None: the whole Flow). The same command again, in the
    millisecond of the run's last write (its resume), changes nothing: the run is matched, not counted."""
    keys = command_json(step_node_keys, subflow_key)
    held = (_equals(_r.run_id, run_id), _r.status == "running")
    return _matched(sa.update(tables.graph_runs).where(*held)
                    .values(run_mode=mode, step_node_keys=keys, updated_at=utc_now_ms()),
                    sa.select(_r.run_id).where(*held))


def claim_flow(run_id: str, flow_id: str) -> int:
    """a run written before migration 151 that completed gave its Flow up (``active_group_id`` NULL); going
    on, it takes the Flow back — this run only; the unique ``idx_graph_runs_active`` keeps one run per Flow."""
    return _affected(sa.update(tables.graph_runs)
                     .where(_equals(_r.run_id, run_id), _r.group_id == flow_id, _r.active_group_id.is_(None))
                     .values(active_group_id=flow_id, updated_at=utc_now_ms()))


# ── Node runs (T17) ──────────────────────────────────────────────────────────

def node_runs(run_id: str) -> list[dict]:
    """Q-R9 first half, node_key order."""
    return _all(sa.select(*_NODE_RUN_COLUMNS).where(_n.run_id == run_id).order_by(_n.node_key))


def node_run_by_result(run_id: str, doc_id: str) -> Optional[dict]:
    """Q-R12."""
    return _one(sa.select(*_NODE_RUN_COLUMNS).where(_n.run_id == run_id, _equals(_n.result_doc_id, doc_id)))


def set_root_bound(run_id: str, node_key: str, status: str, doc_id: str) -> int:
    """step 2: pending -> done | review with the bound root document, no dispatch."""
    now = utc_now_ms()
    return _affected(
        sa.update(tables.graph_node_runs)
        .where(_n.run_id == run_id, _n.node_key == node_key, _n.status == "pending")
        .values(status=status, result_doc_id=doc_id, root_bound=1, opened_at=None,
                finished_at=now if status == "done" else None, updated_at=now))


def move_root_result(run_id: str, old_doc_id: str, new_doc_id: str) -> int:
    """An R↔B conversion gave the bound root a new document: the run's root row that names the old one names it."""
    return _affected(
        sa.update(tables.graph_node_runs)
        .where(_equals(_n.run_id, run_id), _n.root_bound == 1, _equals(_n.result_doc_id, old_doc_id))
        .values(result_doc_id=new_doc_id, updated_at=utc_now_ms()))


def transition_node_run(run_id: str, node_key: str, expected_status: str, expected_doc_id: Optional[str],
                        status: str, result_doc_id: Optional[str], finished: bool) -> int:
    """Q-W11: status and result document in one conditional update (NULL and ``= ?`` split)."""
    now = utc_now_ms()
    held_doc = _n.result_doc_id.is_(None) if expected_doc_id is None else _n.result_doc_id == expected_doc_id
    values = {"status": status, "result_doc_id": result_doc_id, "updated_at": now}
    if finished:
        values["finished_at"] = now
    return _affected(
        sa.update(tables.graph_node_runs)
        .where(_n.run_id == run_id, _n.node_key == node_key, _n.status == expected_status, held_doc)
        .values(values))


def open_node_run(run_id: str, node_key: str, dispatch: Optional[dict]) -> int:
    """Q-W12: pending -> open with the work dispatch result."""
    now = utc_now_ms()
    d = dispatch or {}
    return _affected(
        sa.update(tables.graph_node_runs)
        .where(_n.run_id == run_id, _n.node_key == node_key, _n.status == "pending")
        .values(status="open", opened_at=now, dispatch_token_issued=_flag(dispatch),
                dispatch_issued_to=d.get("issued_to"), dispatch_mention_id=d.get("mention_id"),
                dispatch_error_code=d.get("error_code"), updated_at=now))


def set_dispatch(run_id: str, node_key: str, dispatch: Optional[dict]) -> int:
    """Re-dispatch / AI start failure on an open node (step 3)."""
    d = dispatch or {}
    return _affected(
        sa.update(tables.graph_node_runs)
        .where(_n.run_id == run_id, _n.node_key == node_key, _n.status == "open")
        .values(dispatch_token_issued=_flag(dispatch), dispatch_issued_to=d.get("issued_to"),
                dispatch_mention_id=d.get("mention_id"), dispatch_error_code=d.get("error_code"),
                updated_at=utc_now_ms()))


def set_stage(run_id: str, node_key: str, stage: Optional[str], instruction_doc_id: Optional[str] = None) -> int:
    """the card run stage of a node run (dispatch, the instruction stage's target, the
    move to the result stage). ``instruction_doc_id`` None keeps the recorded one."""
    values = {"stage": stage, "updated_at": utc_now_ms()}
    if instruction_doc_id is not None:
        values["instruction_doc_id"] = instruction_doc_id
    return _affected(
        sa.update(tables.graph_node_runs).where(_n.run_id == run_id, _n.node_key == node_key).values(values))


def mark_result_floor(run_id: str, node_key: str) -> int:
    """the end of the node's instruction stage, as a registration boundary — the last
    ``workflow_events`` id now (the inbox's ``token_consumed`` events are among them). A document the node's tokens
    registered at or before it was registered during the instruction stage and is never the node's result. The first
    boundary stays (a repeated end does not move it). It only sees registrations consumed by then: one still on its way
    is told by its token's stage (``mark_token_stage``, the AI start's mapping)."""
    last = _one(sa.select(sa.func.max(_w.id).label("n"))) or {}
    return _affected(
        sa.update(tables.graph_node_runs)
        .where(_n.run_id == run_id, _n.node_key == node_key, _n.result_event_floor.is_(None))
        .values(result_event_floor=int(last.get("n") or 0), updated_at=utc_now_ms()))


def _flag(dispatch: Optional[dict]) -> Optional[int]:
    return None if dispatch is None else (1 if dispatch.get("token_issued") else 0)


# ── Node attempts ─────────────────────────────────────────────────

def open_attempt(run_id: str, node_key: str, revision_no: int) -> str:
    """A node is opened: its new active attempt. A second active attempt of the node breaks the unique
    ``(run_id, active_node_key)`` index (the step rolls back)."""
    attempt_id = ATTEMPT_ID_PREFIX + secrets.token_hex(12)
    get_store()._execute(sa.insert(tables.graph_node_attempts).values(
        attempt_id=attempt_id, run_id=run_id, node_key=node_key, revision_no=revision_no, status="active",
        active_node_key=node_key, created_at=utc_now_ms()))
    return attempt_id


def end_attempt(run_id: str, node_key: str) -> int:
    """The node's active attempt ends (the node is done). 0 when it has none (opened before migration 151)."""
    now = utc_now_ms()
    return _affected(sa.update(tables.graph_node_attempts)
                     .where(_a.run_id == run_id, _a.node_key == node_key, _a.status == "active")
                     .values(status="ended", active_node_key=None, ended_at=now))


def active_attempt_id(run_id: str, node_key: str) -> Optional[str]:
    row = _one(sa.select(_a.attempt_id)
               .where(_a.run_id == run_id, _a.node_key == node_key, _a.status == "active"))
    return row["attempt_id"] if row else None


def has_active_attempts(run_id: str) -> bool:
    row = _one(sa.select(sa.func.count().label("n")).select_from(tables.graph_node_attempts)
               .where(_a.run_id == run_id, _a.status == "active")) or {}
    return int(row.get("n") or 0) > 0


def active_attempt_node_keys(run_id: str) -> list[str]:
    """Nodes with an active attempt. Revision adoption refuses those whose node row is not open/review."""
    return [r["node_key"] for r in _all(
        sa.select(_a.node_key).distinct().where(_a.run_id == run_id, _a.status == "active").order_by(_a.node_key))]


def command_request_of(group_id: str, cid: str) -> Optional[dict]:
    return _one(sa.select(tables.graph_run_command_requests)
                .where(_request.group_id == group_id, _request.command_request_id == cid))


def insert_command_request(group_id: str, cid: str, run_id: str, command_seq: int,
                           mode: Optional[str], cause: str, actor_user_id: str) -> None:
    get_store()._execute(sa.insert(tables.graph_run_command_requests).values(
        group_id=group_id, command_request_id=cid, state="accepted", run_id=run_id, command_seq=command_seq,
        mode=mode, cause=cause, actor_user_id=actor_user_id, created_at=utc_now_ms()))


def insert_command_void(group_id: str, cid: str, actor_user_id: str) -> None:
    get_store()._execute(sa.insert(tables.graph_run_command_requests).values(
        group_id=group_id, command_request_id=cid, state="void", actor_user_id=actor_user_id,
        created_at=utc_now_ms()))


def current_attempts(run_id: str) -> dict[str, str]:
    """``{node_key: attempt_id}``: the node's active attempt, else its last ended one (none: not opened since 151)."""
    rows = _all(sa.select(_a.attempt_id, _a.node_key, _a.status)
                .where(_a.run_id == run_id, _a.status.in_(["active", "ended"]))
                .order_by(_a.created_at, _a.attempt_id))
    out: dict[str, str] = {}
    active: set[str] = set()
    for r in rows:
        if r["node_key"] in active:
            continue
        out[r["node_key"]] = r["attempt_id"]
        if r["status"] == ATTEMPT_ACTIVE:
            active.add(r["node_key"])
    return out


# ── Attempts of the cards the server makes for source changes no card made ───

def insert_source_attempt(run_id: str, node_key: str, revision_no: int, before_sha: str, result_sha: str,
                          reason: Optional[str] = None) -> str:
    """The ended attempt of such a card: its commits are on the Flow branch already, from after ``before_sha`` up to
    ``result_sha``. Nothing worked in it, so it names no input attempt."""
    attempt_id = ATTEMPT_ID_PREFIX + secrets.token_hex(12)
    now = utc_now_ms()
    get_store()._execute(sa.insert(tables.graph_node_attempts).values(
        attempt_id=attempt_id, run_id=run_id, node_key=node_key, revision_no=revision_no, status="ended",
        active_node_key=None, input_commit=before_sha, created_at=now, ended_at=now, result_commit=result_sha,
        integration_status="integrated", integration_reason=reason, integrated_commit=result_sha))
    return attempt_id


def move_source_attempt(attempt_id: str, expected_sha: str, result_sha: str) -> int:
    """Later work gathered into the card: its ended attempt goes up to ``result_sha``. Affected rows."""
    return _affected(sa.update(tables.graph_node_attempts)
                     .where(_equals(_a.attempt_id, attempt_id), _a.status == "ended",
                            _a.integrated_commit == expected_sha)
                     .values(result_commit=result_sha, integrated_commit=result_sha))


def committed_attempts(flow_id: str) -> list[dict]:
    """The Flow's attempts that name a commit, oldest first, each with the palette id of its card."""
    if not available():
        return []
    node = tables.graph_revision_nodes.c
    return _all(
        sa.select(_a.attempt_id, _a.run_id, _a.node_key, _a.status, _a.input_commit, _a.result_commit,
                  _a.integrated_commit, node.palette_item_id)
        .select_from(tables.graph_node_attempts)
        .join(tables.graph_runs, _r.run_id == _a.run_id)
        .outerjoin(tables.graph_revision_nodes,
                   sa.and_(node.group_id == _r.group_id, node.revision_no == _a.revision_no,
                           node.node_key == _a.node_key))
        .where(_r.group_id == flow_id,
               sa.or_(_a.result_commit.is_not(None), _a.integrated_commit.is_not(None)))
        .order_by(_a.created_at, _a.attempt_id))


def pulling_card(flow_id: str, input_commit: str) -> Optional[str]:
    """The card of a pull that is run again now and pulled from ``input_commit`` on: what that pull brings in is its."""
    node = tables.graph_revision_nodes.c
    row = _one(
        sa.select(_a.node_key).select_from(tables.graph_node_attempts)
        .join(tables.graph_runs, _r.run_id == _a.run_id)
        .join(tables.graph_revision_nodes,
              sa.and_(node.group_id == _r.group_id, node.revision_no == _a.revision_no, node.node_key == _a.node_key))
        .where(_r.group_id == flow_id, _a.status == ATTEMPT_ACTIVE, _a.input_commit == input_commit,
               _a.integration_status.in_(["integrating", "conflict"]), node.palette_item_id == BASE_PULL_PALETTE_ID)
        .limit(1))
    return row["node_key"] if row else None


# ── Token map (T18) ──────────────────────────────────────────────────────────

def map_token(token_id: str, run_id: str, node_key: str, stage: Optional[str] = None, *, map_kind: str) -> None:
    """Q-W13 — after a successful issue, outside the dispatch savepoint. ``stage``: the card run stage an AI start's
    token is minted for; None for the node's dispatch token. the token is mapped
    to the node's active attempt (NULL for a node opened before migration 151). 0064 T-B4d (DB0007 §2.2.1, migration
    154): ``map_kind`` (required, no default) is written by the same INSERT and never changes; outside ``MAP_KINDS``
    it is refused before the INSERT, so a missed caller fails instead of writing a legacy NULL row."""
    if map_kind not in MAP_KINDS:
        raise ValueError(f"unknown token map kind: {map_kind!r}")
    get_store()._execute(sa.insert(tables.graph_run_token_map).values(
        token_id=token_id, run_id=run_id, node_key=node_key, stage=stage,
        attempt_id=active_attempt_id(run_id, node_key), map_kind=map_kind, mapped_at=utc_now_ms()))
    from flowgate.flow.graph.engine.run import result_slot_binding
    result_slot_binding.capture_mapped(token_id, run_id, node_key, stage)


def mark_token_stage(token_id: str, stage: str) -> int:
    """a token mapped with no stage (the node's dispatch token) was spent in ``stage``. A
    token's stage, once recorded, stays."""
    # ``is_not(None)``: a missing token_id matches no row (``_equals``, spelled out for the guarded table's check).
    return get_store()._execute_affected(
        sa.update(tables.graph_run_token_map)
        .where(_m.token_id == token_id, _m.token_id.is_not(None), _m.stage.is_(None)).values(stage=stage))


def authoring_token_map(group_id: str) -> dict[str, dict]:
    """``{token_id: mapping}`` of the Flow's attempt-mapped new/edit tokens (authorship).

    #15: the scope is read from the tokens row while it exists, else from the
    token's ``token_issued`` event (written in the same transaction as the row), so a
    token purged after expiry (``tokens.delete_expired``) still attributes its document.
    """
    rows = _all(
        sa.select(_m.token_id, _m.attempt_id, _m.node_key, _m.run_id, _m.stage, _t.action_scope)
        .select_from(tables.graph_run_token_map).join(tables.graph_runs, _r.run_id == _m.run_id)
        .outerjoin(tables.tokens, _t.token_id == _m.token_id)
        .where(_r.group_id == group_id, _m.attempt_id.is_not(None)))
    if any(r.get("action_scope") is None for r in rows):
        issued: dict[str, str] = {}
        for event in _all(sa.select(_w.metadata)
                          .where(_equals(_w.group_id, group_id), _w.event_type == "token_issued")):
            try:
                data = json.loads(event.get("metadata") or "{}")
            except (TypeError, ValueError):
                continue
            if isinstance(data, dict) and data.get("token_id"):
                issued[data["token_id"]] = data.get("action_scope")
        for r in rows:
            if r.get("action_scope") is None:
                r["action_scope"] = issued.get(r["token_id"])
    return {r["token_id"]: r for r in rows if r.get("action_scope") in ("new", "edit")}


def registered_document_attempt(group_id: str, doc_id: str) -> Optional[dict]:
    """durable authorship, never inferred from the current node/run.

    Keep ended/invalidated token mappings: approving history must not commit the
    group's unrelated work. Parse metadata in Python for all three SQL dialects.
    New/edit registrations share token_consumed; the latest mapped registration wins.
    """
    if not get_store().table_exists("graph_node_attempts"):
        return None
    mapped = authoring_token_map(group_id)
    if not mapped:
        return None
    for event in _all(sa.select(_w.metadata)
                      .where(_equals(_w.group_id, group_id), _w.event_type == "token_consumed")
                      .order_by(_w.id.desc())):
        try:
            data = json.loads(event.get("metadata") or "{}")
        except (TypeError, ValueError):
            continue
        if isinstance(data, dict) and data.get("doc_id") == doc_id and data.get("token_id") in mapped:
            return mapped[data["token_id"]]
    return None


def node_run_by_token(token_id: str) -> Optional[dict]:
    """Q-R11 (with the token's ``stage``)."""
    if not available():
        return None
    return _one(sa.select(_m.run_id, _m.node_key, _m.stage).where(_equals(_m.token_id, token_id)))


def token_attempt(token_id: str) -> Optional[dict]:
    """The token's mapping with the attempt it was issued for (``attempt_id`` None: mapped before migration
    151), or None (not a node token)."""
    if not available():
        return None
    return _one(sa.select(_m.run_id, _m.node_key, _m.stage, _m.attempt_id).where(_equals(_m.token_id, token_id)))


def token_ids(run_id: str, node_key: str, skip_stage: Optional[str] = None) -> list[str]:
    """Q-R13, mapping order — without the tokens of ``skip_stage`` when it is given. Never the tokens of
    an invalidated attempt (a Stop, a lost lease, a failed worktree): a node opened again takes nothing of them."""
    of_stage = [sa.or_(_m.stage.is_(None), _m.stage != skip_stage)] if skip_stage is not None else []
    rows = _all(sa.select(_m.token_id).where(
        _m.run_id == run_id, _m.node_key == node_key, *of_stage,
        sa.or_(_m.attempt_id.is_(None),
               _m.attempt_id.not_in(sa.select(_a.attempt_id).where(_a.status == "invalidated"))),
    ).order_by(_m.mapped_at, _m.token_id))
    return [r["token_id"] for r in rows]


def nodes_of_ai_runs(run_id: str, ai_run_ids: list[str]) -> set[str]:
    """the nodes of the run whose mapped tokens carry one of ``ai_run_ids`` (the AI runs that worked
    for them)."""
    wanted = sorted({r for r in ai_run_ids if r})
    if not wanted or not available():
        return set()
    rows = _all(sa.select(_m.node_key).distinct().select_from(tables.graph_run_token_map)
                .join(tables.tokens, _t.token_id == _m.token_id)
                .where(_m.run_id == run_id, _t.ai_run_id.in_(wanted)))
    return {r["node_key"] for r in rows}


def ai_runs_of_node(run_id: str, node_key: str) -> list[str]:
    """the AI runs that worked for the node's live attempt, oldest first - the runs its
    mapped tokens carry (never an invalidated attempt's, as ``token_ids``) and its active attempt's executions."""
    if not available():
        return []
    rows = _all(
        sa.select(_t.ai_run_id).select_from(tables.graph_run_token_map)
        .join(tables.tokens, _t.token_id == _m.token_id)
        .where(_m.run_id == run_id, _m.node_key == node_key, _t.ai_run_id.is_not(None),
               sa.or_(_m.attempt_id.is_(None),
                      _m.attempt_id.not_in(sa.select(_a.attempt_id).where(_a.status == "invalidated"))))
        .order_by(_m.mapped_at, _m.token_id))
    found = [r["ai_run_id"] for r in rows]
    attempt = active_attempt_id(run_id, node_key)
    if attempt and get_store().table_exists("graph_attempt_runs"):
        found += [r["ai_run_id"] for r in _all(
            sa.select(_exec.ai_run_id).where(_exec.attempt_id == attempt, _exec.ai_run_id.is_not(None))
            .order_by(_exec.created_at, _exec.exec_id))]
    return list(dict.fromkeys(found))


def questions_of_cards(group_id: str) -> dict[str, list[dict]]:
    """``{node_key: [{"item_id", "doc_id", "doc_type"}]}`` - every question of the Flow's documents, answered or not,
    that is one of the card's, oldest first: asked by an AI run of any of its attempts, earlier and invalidated ones
    and those of the Flow's earlier runs too, or hanging on a document a replaced attempt of the card left behind
    (``ended_questions.documents_left_behind``: a person's question on an earlier report). A card without one is absent.
    For showing only: what a card waits for asks ``ai_runs_of_node``, the live attempt's runs. A fixed number of
    statements, whatever the number of cards."""
    if not available():
        return {}
    asked = _all(
        sa.select(_qi.id, _qi.asker_kind, _qi.asker_ai_run_id, _q.doc_id, _d.type_code).select_from(tables.documents)
        .join(tables.questions, _q.doc_id == _d.doc_id).join(tables.question_items, _qi.question_id == _q.id)
        .where(_equals(_d.group_id, group_id)).order_by(_qi.id))
    if not asked:
        return {}
    askers = sorted({r["asker_ai_run_id"] for r in asked if r["asker_kind"] == "ai" and r["asker_ai_run_id"]})
    rows = []
    if askers:
        rows += _all(
            sa.select(_m.node_key, _t.ai_run_id).distinct().select_from(tables.graph_run_token_map)
            .join(tables.graph_runs, _r.run_id == _m.run_id).join(tables.tokens, _t.token_id == _m.token_id)
            .where(_r.group_id == group_id, _t.ai_run_id.in_(askers)))
        if get_store().table_exists("graph_attempt_runs"):
            rows += _all(
                sa.select(_a.node_key, _exec.ai_run_id).distinct().select_from(tables.graph_node_attempts)
                .join(tables.graph_runs, _r.run_id == _a.run_id)
                .join(tables.graph_attempt_runs, _exec.attempt_id == _a.attempt_id)
                .where(_r.group_id == group_id, _exec.ai_run_id.in_(askers)))
    nodes_of: dict[str, set[str]] = {}
    for r in rows:
        nodes_of.setdefault(r["ai_run_id"], set()).add(r["node_key"])
    from flowgate.workspace.question.repository import ended_questions  # noqa: PLC0415 -- the store on use
    left_by = ended_questions.documents_left_behind(group_id, {r["doc_id"] for r in asked})
    out: dict[str, list[dict]] = {}
    for item in asked:
        nodes = set(nodes_of.get(item["asker_ai_run_id"], ())) if item["asker_kind"] == "ai" else set()
        if item["doc_id"] in left_by:
            nodes.add(left_by[item["doc_id"]])
        for node_key in sorted(nodes):
            out.setdefault(node_key, []).append(
                {"item_id": item["id"], "doc_id": item["doc_id"], "doc_type": item["type_code"]})
    return out


# B-6: the invalidation reason of an attempt replaced because its waiting stage's role
# changed. Its tokens are revoked, but what it registered (an instruction written and approved before the wait) is no
# stale document: the new attempt and the card approval take it as the card's.
REINTERPRET_REASON = "stage_reinterpret"
# The invalidation reason of a TEST card's attempt replaced because its server report was rejected (the explicit
# command runs the test again). Its scenario and its report stay the card's too: the new attempt reuses the approved
# scenario and the test run writes the next revision of the same report.
REPORT_RERUN_REASON = "report_rerun"
# The invalidation reason of an attempt replaced because its instruction review ended without passing over an
# instruction that is approved (nothing rewrites an approved document, and no review of it is opened again): the
# explicit command opens a new attempt that takes the approved instruction as it is.
APPROVED_INSTRUCTION_REASON = "approved_instruction"
KEPT_DOCUMENT_REASONS = (REINTERPRET_REASON, REPORT_RERUN_REASON, APPROVED_INSTRUCTION_REASON)


def invalidated_token_ids(run_id: str, node_key: str) -> list[str]:
    """the node's tokens of its invalidated attempts, mapping order — what an ended old attempt wrote with.
    B-6: not those of an attempt replaced by a reinterpretation (``REINTERPRET_REASON``), nor of one replaced
    to run a rejected report's test again (``REPORT_RERUN_REASON``): ``KEPT_DOCUMENT_REASONS``."""
    rows = _all(
        sa.select(_m.token_id).select_from(tables.graph_run_token_map)
        .join(tables.graph_node_attempts, _a.attempt_id == _m.attempt_id)
        .where(_m.run_id == run_id, _m.node_key == node_key, _a.status == "invalidated",
               sa.func.coalesce(_a.invalidated_reason, "").not_in(KEPT_DOCUMENT_REASONS))
        .order_by(_m.mapped_at, _m.token_id))
    return [r["token_id"] for r in rows]


def kept_token_ids(run_id: str, node_key: str) -> list[str]:
    """The node's tokens of its attempts replaced for a ``KEPT_DOCUMENT_REASONS`` reason, mapping order — what an
    attempt whose documents stay the card's wrote with. A document an earlier ended attempt left behind that such an
    attempt registered again afterwards is the card's (``run_documents.taken_over_documents``)."""
    rows = _all(
        sa.select(_m.token_id).select_from(tables.graph_run_token_map)
        .join(tables.graph_node_attempts, _a.attempt_id == _m.attempt_id)
        .where(_m.run_id == run_id, _m.node_key == node_key, _a.status == "invalidated",
               sa.func.coalesce(_a.invalidated_reason, "").in_(KEPT_DOCUMENT_REASONS))
        .order_by(_m.mapped_at, _m.token_id))
    return [r["token_id"] for r in rows]


# ── Run events (T19) / propagations (T20) ────────────────────────────────────

def append_event(run_id: str, seq: int, event_type: str, payload: dict, *, node_key: Optional[str],
                 from_status: Optional[str], to_status: str, cause: str, result_doc_id: Optional[str],
                 canvas_state: Optional[str], actor_user_id: Optional[str], reason: Optional[str]) -> None:
    """Q-W14: the event row, then ``last_event_seq`` moved from ``seq - 1`` to ``seq`` (asserted)."""
    now = utc_now_ms()
    get_store()._execute(sa.insert(tables.graph_run_events).values(
        run_id=run_id, event_seq=seq, event_type=event_type, node_key=node_key, from_status=from_status,
        to_status=to_status, cause=cause, result_doc_id=result_doc_id, canvas_state=canvas_state,
        actor_user_id=actor_user_id, reason=reason,
        payload_json=json.dumps(payload, ensure_ascii=False, sort_keys=True), created_at=now))
    moved = _affected(sa.update(tables.graph_runs)
                      .where(_equals(_r.run_id, run_id), _r.last_event_seq == seq - 1)
                      .values(last_event_seq=seq, updated_at=now))
    if moved != 1:
        raise AssertionError(f"event_seq gap on run {run_id} at {seq}")


def events(run_id: str) -> list[dict]:
    return _all(sa.select(tables.graph_run_events).where(_e.run_id == run_id).order_by(_e.event_seq))


def last_node_event(run_id: str, node_key: str) -> Optional[dict]:
    """the latest event of one node (a node state event; run events carry no node key)."""
    return _one(sa.select(tables.graph_run_events).where(_e.run_id == run_id, _equals(_e.node_key, node_key))
                .order_by(_e.event_seq.desc()).limit(1))


def insert_propagation(run_id: str, seq: int, node_key: str, outcome: str, status: str) -> None:
    """Q-W15 — after the event it points at."""
    now = utc_now_ms()
    get_store()._execute(sa.insert(tables.graph_propagations).values(
        run_id=run_id, source_event_seq=seq, node_key=node_key, outcome=outcome, status=status, created_at=now,
        done_at=now if status == "done" else None))


def pending_propagations(run_id: str) -> list[dict]:
    """Q-R9 second half."""
    return _all(sa.select(_p.run_id, _p.source_event_seq, _p.node_key, _p.outcome, _p.status)
                .where(_p.run_id == run_id, _p.status == "pending").order_by(_p.source_event_seq, _p.node_key))


def propagations(run_id: str) -> list[dict]:
    return _all(sa.select(_p.run_id, _p.source_event_seq, _p.node_key, _p.outcome, _p.status, _p.done_at)
                .where(_p.run_id == run_id).order_by(_p.source_event_seq))


def mark_propagation_done(run_id: str, seq: int) -> int:
    """Q-W16: pending -> done once."""
    return _affected(sa.update(tables.graph_propagations)
                     .where(_p.run_id == run_id, _p.source_event_seq == seq, _p.status == "pending")
                     .values(status="done", done_at=utc_now_ms()))
