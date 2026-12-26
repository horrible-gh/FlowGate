"""The run step writes and reads the card stages make: the Flow guard of a step, a node run's stage and dispatch
error, the node's dispatch token and AI job, run events, result registration and reconciliation, the taken-judged
record, the review loop of an assignment and who wrote a document (``written_by``).
"""
from __future__ import annotations

import json
import logging
from datetime import datetime
from typing import Optional

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store
from flowgate.flow.graph.http import v01_contact
from flowgate.flow.graph.model.graph_model import run_doc_type
from flowgate.flow.graph.ports import card_settings_ports
from flowgate.flow.graph.engine.nodes import dispatch as node_dispatch
from flowgate.flow.graph.store import definition_store, run_store
from flowgate.flow.card.settings.runtime.run_reads import (
    OPEN_NODE_STATUS, active_attempt_id, node_run, project_of, review_loop_row,
)

__all__ = ["held_nodes"]

_log = logging.getLogger(__name__)
_x = tables.graph_attempt_runs.c
_a = tables.graph_node_attempts.c
_m = tables.graph_run_token_map.c
_t = tables.tokens.c
_ev = tables.graph_run_events.c
_event = tables.events.c
_we = tables.workflow_events.c


def _is(column, value):
    """``column = value`` as SQL compares it: a missing value matches no row, where ``== None`` would be IS NULL."""
    return sa.null() if value is None else column == value


# ── stage assignments ──────────────────────────────
# The Graph parts the stage assignment modules (``stage_assignment``, ``manual_stage``, ``assigned_review``,
# ``stage_view``) reach: the node run rows and their stage, the dispatch token and its mapping, the AI start job and its
# ledger request, a run status event in the caller's transaction, a savepoint, the written-by evidence of a document's
# current revision. Called only, never changed.

def require_guard(flow_id: str) -> None:
    """Stage assignment writes run inside their Flow guard transaction only (L-2 §2.1 invariant 5)."""
    from flowgate.infra.db.connection import in_transaction  # noqa: PLC0415
    from flowgate.flow.graph.canvas.flow_guard import held_guard  # noqa: PLC0415

    if held_guard() != ("flow", flow_id) or not in_transaction():
        raise RuntimeError("stage assignment writes require their Flow guard transaction")


def isolated(read, savepoint: str):
    """``read`` under a named savepoint of the caller's transaction (none open: plainly). An error rolls it back and is
    raised on, so a failed statement never aborts the caller's transaction (PostgreSQL)."""
    from flowgate.ai.roles.role_reads import isolated_read  # noqa: PLC0415

    return isolated_read(read, savepoint)


def set_stage(run_id: str, node_key: str, stage: Optional[str], instruction_doc_id: Optional[str] = None) -> int:
    return run_store.set_stage(run_id, node_key, stage, instruction_doc_id)


def mark_result_floor(run_id: str, node_key: str) -> int:
    return run_store.mark_result_floor(run_id, node_key)


def set_dispatch_error(run_id: str, node_key: str, error_code: str) -> None:
    """The open node run keeps its dispatch and records ``error_code`` (L-2 §2.12: ``ai_unavailable:<cause>`` …)."""
    from flowgate.flow.graph.engine.run import apply as run_apply  # noqa: PLC0415

    row = node_run(run_id, node_key)
    if row is None or row["status"] != OPEN_NODE_STATUS:
        return
    run_store.set_dispatch(run_id, node_key, {**(run_apply.dispatch_block(row) or {"token_issued": True}),
                                              "error_code": error_code})


def clear_dispatch_error(run_id: str, node_key: str, error_codes) -> None:
    """(T-2 rework): the open node run keeps its dispatch and its error is cleared — only when it
    is one of ``error_codes`` (the error a failed instruction review start recorded, its retry started the review)."""
    from flowgate.flow.graph.engine.run import apply as run_apply  # noqa: PLC0415

    row = node_run(run_id, node_key)
    if row is None or row["status"] != OPEN_NODE_STATUS or row.get("dispatch_error_code") not in set(error_codes):
        return
    block = dict(run_apply.dispatch_block(row) or {"token_issued": True})
    block.pop("error_code", None)
    run_store.set_dispatch(run_id, node_key, block)


def fill_line(ctx, node_key: str, doc_id: str) -> None:
    from flowgate.flow.graph.engine.run import apply as run_apply  # noqa: PLC0415

    run_apply.fill_line(ctx, node_key, doc_id)


def load_context(run_row: dict, jobs: Optional[list] = None):
    from flowgate.flow.graph.engine.run import apply as run_apply  # noqa: PLC0415

    return run_apply.load_context(run_row, project_of(run_row["group_id"]), None, jobs if jobs is not None else [])


def run_by_id(run_id: str) -> Optional[dict]:
    return run_store.run_by_id(run_id)


def open_row(run_id: str, node_key: str) -> Optional[dict]:
    """The node run while its run goes on and the node is open (``node_dispatch._open_row``)."""
    return node_dispatch._open_row(run_id, node_key)


def run_node_row(flow_id: str, run_row: dict, node_key: str) -> Optional[dict]:
    """The run revision's node row (a Custom card as its run type, as ``dispatch_custom`` hands it out)."""
    record = definition_store.revision(flow_id, int(run_row["revision_no"])) or {}
    node = next((n for n in record.get("nodes") or [] if n["node_key"] == node_key), None)
    if node is not None and node.get("node_type") == "custom":
        node = {**node, "doc_type": run_doc_type(node.get("node_type"), node.get("doc_type"))}
    return node


def issue_node_token(flow_id: str, project_id: Optional[str], root_doc_id: Optional[str], issued_to: str,
                     provider_id: Optional[str], *, run_id=None, node=None, stage=None) -> Optional[dict]:
    """A result-slot edit token (legacy nodes keep new), under a savepoint; None
    when the issue failed (rolled back to the savepoint, the earlier implementation E-22)."""
    from flowgate.account.identity.tokens import service as token_service  # noqa: PLC0415

    try:
        with node_dispatch._savepoint("graph_stage_token"):
            from flowgate.flow.graph.engine.run import result_slot_binding
            binding = result_slot_binding.snapshot(flow_id, run_id, node) if stage == "result" else None
            return token_service.issue(project=project_id or "", group_id=flow_id, action_scope="edit" if binding else "new",
                                       doc_ref=binding["doc_id"] if binding else root_doc_id, issued_to=issued_to, provider_id=provider_id,
                                       continuation_target_seq=None)
    except Exception:  # noqa: BLE001 — L-2 §2.6: the caller records the failure of its stage
        _log.warning("graph stage token issue failed flow=%s", flow_id, exc_info=True)
        return None


def map_token(token_id: str, run_id: str, node_key: str, stage: Optional[str] = None) -> None:
    run_store.map_token(token_id, run_id, node_key, stage, map_kind=run_store.MAP_DISPATCH)


def live_dispatch_token(run_id: str, node_key: str) -> Optional[str]:
    """L-2 §2.6 / T §4.3: the node's live dispatch token of its active attempt (stage none, no AI run, neither spent
    nor revoked), or None."""
    attempt_id = run_store.active_attempt_id(run_id, node_key)
    row = get_store()._fetch_one(
        sa.select(_m.token_id).select_from(tables.graph_run_token_map)
        .join(tables.tokens, _t.token_id == _m.token_id)
        .where(_m.run_id == run_id, _m.node_key == node_key, _m.stage.is_(None), _t.ai_run_id.is_(None),
               _t.consumed_at.is_(None), _t.revoked_at.is_(None),
               sa.or_(_m.attempt_id.is_(None), _is(_m.attempt_id, attempt_id)))
        .order_by(_m.mapped_at, _m.token_id).limit(1))
    return row["token_id"] if row else None


def ai_job(ctx, node: dict, provider_id: Optional[str], issued_to: str, token: dict, stage: str,
           ref_doc_ids: Optional[list] = None) -> dict:
    """The AI start job of a node (``node_dispatch._ai_job``) with the card's run plan of its stored settings."""
    plan = card_settings_ports.run_settings(ctx.flow_id, node)
    return node_dispatch._ai_job(ctx, node, plan, provider_id, issued_to, token, stage, ref_doc_ids)


def request_write(job: dict, jobs: list) -> Optional[str]:
    """The write's ledger request, its own start and the starts an idle run's settlement queued with it: ``jobs`` is the
    guarded step's post-commit list."""
    from flowgate.flow.graph.ports import graph_execution_hooks  # noqa: PLC0415

    started: list = []
    exec_id = graph_execution_hooks.call("request_write", job, started)
    jobs.append(lambda: start_ai(job))          # first: a settlement of the others finds it started
    jobs.extend(started)
    return exec_id


def start_ai(job: dict) -> None:
    node_dispatch.start_ai(job)


def root_doc_id(ctx) -> Optional[str]:
    return (ctx.root_document() or {}).get("doc_id")


def append_run_event(run_id: str, cause: str, reason: Optional[str], extra: dict, ctx=None) -> None:
    """P-1 §7.1: a run status event (status unchanged, no node event, no SSE) in the caller's transaction — the
    ``_run_event`` convention, numbered from the stored run row; ``ctx`` (a guarded step's) is kept current."""
    from flowgate.flow.graph.engine.run import events as run_events  # noqa: PLC0415

    run_row = run_store.run_by_id(run_id)
    if run_row is None:
        return
    seq = int(run_row["last_event_seq"]) + 1
    payload = {"flow_id": run_row["group_id"], "run_id": run_id, "revision_no": run_row.get("revision_no"),
               "event_seq": seq, "from": run_row["status"], "to": run_row["status"], "cause": cause,
               "reason": reason, **extra}
    run_store.append_event(run_id, seq, run_events.RUN_STATUS, payload, node_key=None,
                           from_status=run_row["status"], to_status=run_row["status"], cause=cause,
                           result_doc_id=None, canvas_state=None, actor_user_id=None, reason=reason)
    if ctx is not None and ctx.run.get("run_id") == run_id:
        ctx.run["last_event_seq"] = seq


def document_row(doc_id: Optional[str]) -> Optional[dict]:
    from flowgate.workspace.document.repository import documents as db_documents  # noqa: PLC0415

    return db_documents.get_by_id(doc_id) if doc_id else None


def rejection_count(doc: Optional[dict]) -> int:
    from flowgate.flow.card.documents import document_access as card_docs  # noqa: PLC0415

    return card_docs.rejection_count(doc)


def register_result(doc_id: str, token_id: str, user_id: str) -> bool:
    from flowgate.flow.card.documents import document_access as card_docs  # noqa: PLC0415

    return card_docs.register_result(doc_id, token_id, user_id)


def tell_graph(flow_id: str, doc_id: str, doc_type: str, token_id: str) -> None:
    v01_contact.after_inbox_registered(flow_id, doc_id, doc_type, token_id)


def earlier_result(attempt_id: Optional[str], node_key: str, doc_id: str) -> bool:
    """A: ``doc_id`` was the node's result earlier in the attempt's run (bound by an attempt a Stop, a lost
    lease or a reopening ended — the node reset since). Kept as the card's history, it is never a later attempt's
    written report: that attempt waits for its own submission. A read error raises."""
    if not attempt_id or not doc_id:
        return False
    row = get_store()._fetch_one(
        sa.select(_ev.event_seq).select_from(tables.graph_run_events)
        .join(tables.graph_node_attempts, _a.run_id == _ev.run_id)
        .where(_a.attempt_id == attempt_id, _is(_ev.node_key, node_key), _ev.result_doc_id == doc_id).limit(1))
    return row is not None


def reconcile_results(flow_id: str) -> None:
    """A-4: the binder's reconciliation once the attempt's own review of a report approved before the attempt
    took it has passed (or approved it automatically) — the node moves on (``review_approved``); before that the binder
    holds the old approval back (``taken_judged``). Never raises."""
    from flowgate.flow.graph.engine.run import result_binder  # noqa: PLC0415

    try:
        result_binder.reconcile_if_needed(flow_id, project_of(flow_id))
    except Exception:  # noqa: BLE001 — the next run read reconciles it
        _log.warning("graph result reconciliation after a taken report failed flow=%s", flow_id, exc_info=True)


TAKEN_JUDGED_CAUSE = "result_taken_judged"


def record_taken_judged(run_id: str, node_key: str, attempt_id: str, doc: dict, mark: dict, ctx=None) -> None:
    """A-4 (rework): the attempt took as its result a report approved before it (an earlier attempt's or an
    earlier run's judgement). The record tells that old approval apart from this attempt's review: the binder does not
    complete the node on it until this attempt's result review passed or approved it automatically. In the caller's
    transaction (a run status event, status unchanged)."""
    append_run_event(run_id, TAKEN_JUDGED_CAUSE, doc["doc_id"],
                     {"node_key": node_key, "attempt_id": attempt_id, "doc_id": doc["doc_id"],
                      "submission_mark": dict(mark)}, ctx)


def taken_judged(run_id: str, node_key: str, attempt_id: Optional[str], doc_id: Optional[str]) -> bool:
    """The attempt took ``doc_id`` as its result while it was approved already (``record_taken_judged``). Read errors
    raise."""
    from flowgate.flow.graph.engine.run import events as run_events  # noqa: PLC0415

    if not attempt_id or not doc_id:
        return False
    for row in run_store._all(
            sa.select(_ev.payload_json)
            .where(_ev.run_id == run_id, _ev.event_type == run_events.RUN_STATUS, _ev.cause == TAKEN_JUDGED_CAUSE)
            .order_by(_ev.event_seq)):
        try:
            data = json.loads(row["payload_json"])
        except (TypeError, ValueError):
            continue
        if isinstance(data, dict) and data.get("node_key") == node_key and data.get("attempt_id") == attempt_id \
                and data.get("doc_id") == doc_id:
            return True
    return False


def open_questions(flow_id: str, run_id: str, node_key: str) -> bool:
    """C4: the node's documents hold a question still unanswered (``run_service.question_nodes``, its read)."""
    from flowgate.flow.graph.engine.run import service as run_service  # noqa: PLC0415

    return node_key in run_service.question_nodes(run_id, flow_id)


def provider_failure_retry_due(row: dict) -> bool:
    """the node's result writer ended on its provider's own failure (``provider_failed``) with no
    result — ``execution.provider_failure_retry_due``."""
    from flowgate.flow.graph.ports import graph_execution_hooks  # noqa: PLC0415

    return bool(graph_execution_hooks.call("provider_failure_retry_due", row))


def held_nodes(flow_id: str) -> frozenset:
    from flowgate.flow.graph.ports import graph_execution_hooks  # noqa: PLC0415

    return frozenset(graph_execution_hooks.call("held_nodes", flow_id) or ())


def loop_of_assignment(attempt_id: str, stage: str, seq: int) -> Optional[dict]:
    """The review loop the assignment's ledger requests ran as (their ``assignment_stage`` / ``assignment_seq``), the
    latest first: the loop row of the newest request's AI run, or None (not started yet)."""
    store = get_store()
    if not store.column_exists("graph_attempt_runs", "assignment_stage"):
        return None
    rows = store._fetch_all(
        sa.select(_x.ai_run_id)
        .where(_x.attempt_id == attempt_id, _is(_x.assignment_stage, stage), _is(_x.assignment_seq, seq))
        .order_by(_x.created_at.desc(), _x.exec_id.desc())) or []
    for r in rows:
        loop = review_loop_row(r["ai_run_id"]) if r.get("ai_run_id") else None
        if loop:
            return {**loop, "run_id": r["ai_run_id"]}
    return None


def assignment_of_exec(exec_id: Optional[str]) -> Optional[tuple[str, str, int]]:
    """(attempt, stage, seq) of the assignment a ledger request was made for (its own columns), or None."""
    store = get_store()
    if not exec_id or not store.column_exists("graph_attempt_runs", "assignment_stage"):
        return None
    row = store._fetch_one(
        sa.select(_x.attempt_id, _x.assignment_stage, _x.assignment_seq).where(_x.exec_id == exec_id))
    if not row or not row.get("assignment_stage"):
        return None
    return row["attempt_id"], row["assignment_stage"], int(row["assignment_seq"])


def written_by(doc_id: str, token_id: Optional[str] = None) -> dict:
    """L-2 §2.4.3 / T §4.2: who wrote the document's current revision, from the existing records only —
    ``{author: ai, provider_id}`` when an AI start's (or a review loop rework's) token wrote it, ``{author: person}``
    when a user's write is proven, else ``{author: unknown}``. ``token_id``: the trusted token of an inbox contact that
    wrote it (before the token is consumed). A failed read is unknown, never this attempt's assigned AI."""
    unknown = {"author": "unknown", "provider_id": None}
    try:
        return isolated(lambda: _written_by(doc_id, token_id), "fg_written_by") or unknown
    except Exception:  # noqa: BLE001 — E-44
        _log.warning("written by not read doc=%s", doc_id, exc_info=True)
        return unknown


def revision_ai_run(doc_id: Optional[str]) -> Optional[str]:
    """The AI run that wrote the document's current revision, from the existing records only — the write
    record ``written_by`` proves an AI author with (one ``new`` / ``edit`` token carrying an AI run), else the rework
    ledger: the rejection a rework run answered with this very revision (``rejection_history``
    ``response_revision_no`` / ``response_ai_run_id``, one run only). None for a proven person's write (a later console
    save included), no or several such runs, or a failed read. Never a guess."""
    if not doc_id:
        return None
    try:
        return isolated(lambda: _revision_ai_run(doc_id), "fg_revision_ai_run")
    except Exception:  # noqa: BLE001 — E-44: not proven
        _log.warning("revision ai run not read doc=%s", doc_id, exc_info=True)
        return None


def _revision_ai_run(doc_id: str) -> Optional[str]:
    author, token_id = _writer(doc_id, None)
    if author.get("author") == "person":
        return None
    if author.get("author") == "ai" and token_id:
        tok = get_store()._fetch_one(sa.select(_t.ai_run_id).where(_t.token_id == token_id))
        if tok and tok.get("ai_run_id"):
            return str(tok["ai_run_id"])
    return _answered_by(document_row(doc_id))


def _answered_by(doc: Optional[dict]) -> Optional[str]:
    """The one AI run the rework ledger names for the document's current revision (``response_ai_run_id`` of the
    rejections answered with ``response_revision_no`` == it; a person's answer carries no run), or None."""
    if not doc:
        return None
    raw = doc.get("rejection_history")
    try:
        history = json.loads(raw) if isinstance(raw, str) else (raw or [])
    except (TypeError, ValueError):
        return None
    revision, runs = int(doc.get("revision_no") or 0), set()
    for entry in history if isinstance(history, list) else []:
        if not isinstance(entry, dict) or not entry.get("response_ai_run_id"):
            continue
        try:
            answered = int(entry.get("response_revision_no"))
        except (TypeError, ValueError):
            continue
        if answered == revision:
            runs.add(str(entry["response_ai_run_id"]))
    return runs.pop() if len(runs) == 1 else None


def assignment_ai_runs(attempt_id: Optional[str], stage: str, seq: int) -> frozenset:
    """The AI runs that ran the ledger requests made for the assignment (``graph_attempt_runs`` with its
    ``assignment_stage`` / ``assignment_seq``): its review loop's review and rework hops."""
    store = get_store()
    if not attempt_id or not store.column_exists("graph_attempt_runs", "assignment_stage"):
        return frozenset()
    rows = isolated(lambda: store._fetch_all(
        sa.select(_x.ai_run_id)
        .where(_x.attempt_id == attempt_id, _is(_x.assignment_stage, stage), _x.assignment_seq == int(seq),
               _x.ai_run_id.is_not(None))),
        "fg_assignment_ai_runs") or []
    return frozenset(str(r["ai_run_id"]) for r in rows if r.get("ai_run_id"))


def _token_author(token_id: Optional[str]) -> Optional[dict]:
    if not token_id:
        return None
    tok = get_store()._fetch_one(
        sa.select(_t.token_id, _t.action_scope, _t.ai_run_id, _t.provider_id, _t.issued_to)
        .where(_t.token_id == token_id))
    if not tok or tok.get("action_scope") not in ("new", "edit"):
        return None
    if tok.get("ai_run_id") and str(tok.get("provider_id") or "").strip():
        return {"author": "ai", "provider_id": tok["provider_id"]}
    if not tok.get("ai_run_id") and tok.get("issued_to"):
        return {"author": "person", "provider_id": None}
    return {"author": "unknown", "provider_id": None}


def _written_by(doc_id: str, token_id: Optional[str]) -> dict:
    return _writer(doc_id, token_id)[0]


def _writer(doc_id: str, token_id: Optional[str]) -> tuple[dict, Optional[str]]:
    """(``written_by``'s answer, the one token its record proves wrote the current revision or None)."""
    unknown = {"author": "unknown", "provider_id": None}
    doc = document_row(doc_id)
    if not doc:
        return unknown, None
    if token_id:
        return _token_author(token_id) or unknown, token_id
    revision = int(doc.get("revision_no") or 0)
    store = get_store()
    # A later console save of the current body is a person's write (it does not move revision_no).
    saved = store._fetch_one(
        sa.select(_event.note, _event.created_at)
        .where(_event.doc_id == doc_id, _event.event_type == "doc_body_saved")
        .order_by(_event.event_id.desc()).limit(1)) if store.table_exists("events") else None
    rows = store._fetch_all(
        sa.select(_we.id, _we.event_type, _we.document_id, _we.actor_user_id, _we.metadata, _we.created_at)
        .where(_is(_we.group_id, doc.get("group_id")),
               _we.event_type.in_(("doc_created", "action_taken", "doc_edited", "token_consumed")))
        .order_by(_we.id)) or []
    from flowgate.flow.graph.ports import card_document_ports
    asked: list = []

    def _asked_author(tid):
        asked.append(tid)
        return _token_author(tid)
    evidence = card_document_ports.author_evidence(doc, rows, _asked_author)
    if evidence is not None:
        return evidence, (asked[0] if len(asked) == 1 else None)
    writes: list = []
    boundary_at = None
    bounded = revision == 0         # revision 0: every write of the document is its creation's (no revision before)
    for r in rows:
        meta = _note(r.get("metadata")) or {}
        if r["event_type"] == "doc_edited" and meta.get("doc_id") == doc_id:
            if int(meta.get("revision_no") if meta.get("revision_no") is not None else -1) == revision:
                writes, boundary_at, bounded = [], r.get("created_at"), True
        elif revision == 0 and r["event_type"] == "doc_created" and str(r.get("document_id")) == str(doc.get("id")):
            writes.append({"user": r.get("actor_user_id")})
            boundary_at = boundary_at or r.get("created_at")
        elif revision == 0 and r["event_type"] == "action_taken" and meta.get("action_code") == "doc_created" \
                and meta.get("doc_id") == doc_id:
            writes.append({"user": r.get("actor_user_id")})
            boundary_at = boundary_at or r.get("created_at")
        elif r["event_type"] == "token_consumed" and meta.get("doc_id") == doc_id and meta.get("token_id"):
            writes.append({"token": meta["token_id"]})
    if not bounded:
        # T §4.2: no edit record of the current revision — a write of an earlier revision is never this one's author
        return unknown, None
    if saved and str((_note(saved.get("note")) or {}).get("source") or "") == "console_save":
        if boundary_at is None or _later(saved.get("created_at"), boundary_at):
            return {"author": "person", "provider_id": None}, None
        if not _comparable(saved.get("created_at"), boundary_at):
            return unknown, None
    tokens = [w["token"] for w in writes if "token" in w]
    if len(set(tokens)) == 1:
        return _token_author(tokens[0]) or unknown, tokens[0]
    if tokens:
        return unknown, None
    users = {w["user"] for w in writes if w.get("user")}
    return ({"author": "person", "provider_id": None} if len(users) == 1 else unknown), None


def _note(raw) -> Optional[dict]:
    if isinstance(raw, dict):
        return raw
    try:
        value = json.loads(raw) if raw else None
    except (TypeError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def _instant(value) -> Optional[datetime]:
    try:
        moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return moment


def _comparable(a, b) -> bool:
    """Both instants read and on the same footing (both with a time zone, or both without): a time zone known on one
    side only, an unreadable value or the same instant tells no order (T §4.2: unknown)."""
    x, y = _instant(a), _instant(b)
    return x is not None and y is not None and (x.tzinfo is None) == (y.tzinfo is None) and x != y


def _later(a, b) -> bool:
    return _comparable(a, b) and _instant(a) > _instant(b)
