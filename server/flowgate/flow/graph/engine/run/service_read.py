"""The run read of the Run Coordinator: the run payload and what each node run tells.

Split out of ``service.py`` (see its docstring for what a run read tells): the run payload (``run_payload``), the
idle reason read, the gate and question reads, the Q&A responders and the cards held by a pending answer
(``qa_responding_nodes``), and each node run's wire (``node_run_wire``: its stage, intervention, approval wait,
running cause and running lock). ``service`` re-exports every name here.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Iterable, Optional

from flowgate.flow.graph.model.frontier import MODE_FULL, MODE_STEP, RunEvent, resolve
from flowgate.flow.graph.store import definition_store, run_store
from flowgate.flow.graph.ports import card_settings_ports, run_state_ports
from flowgate.flow.graph.engine.nodes import approval as node_approval, dispatch as node_dispatch
from flowgate.flow.graph.engine.run.apply import RunContext, apply_decision, dispatch_block, emit_node_state, emit_run_status, load_context
from flowgate.flow.graph.engine.run.apply import START_FAILURE_KEY, start_failure_of
from flowgate.shared import locale as request_locale
from flowgate.shared import stored_messages

# The logger of ``service.py``, where this code lived: log records keep their logger name.
_log = logging.getLogger("flowgate.flow.graph.engine.run.service")


# ── Reads ───────────────────────────────────────────────────────

LEGACY_WAITING_APPROVAL = "waiting_approval"       # an idle reason stored before the earlier change the earlier implementation (T-2)


def idle_reason_read(run: dict) -> Optional[str]:
    """T-2: the run's idle reason as read — a stored ``waiting_approval`` told as ``waiting_confirm`` /
    ``needs_intervention`` (``graph_execution_hooks`` ``idle_reason_read``), never converted. A failed read: as stored."""
    stored = run.get("idle_reason")
    if stored != LEGACY_WAITING_APPROVAL:
        return stored
    from flowgate.flow.graph.ports import graph_execution_hooks
    try:
        return graph_execution_hooks.call("idle_reason_read", run) or stored
    except Exception:  # noqa: BLE001 — the run read goes on
        _log.warning("graph idle reason read failed run=%s", run.get("run_id"), exc_info=True)
        return stored


def run_payload(run_id: str, with_nodes: bool) -> Optional[dict]:
    run = run_store.run_by_id(run_id)
    if run is None:
        return None
    rows = run_store.node_runs(run_id)
    pending = run_store.pending_propagations(run_id)
    out = {
        "run_id": run["run_id"], "flow_id": run["group_id"], "revision_no": run["revision_no"],
        "status": run["status"], "started_at": run["started_at"], "started_by": run.get("started_by"),
        "stopped_at": run.get("stopped_at"), "finished_at": run.get("finished_at"),
        "open_node_keys": [r["node_key"] for r in rows if r["status"] == "open"],
        "last_event_seq": run["last_event_seq"],
        "pending_propagation_count": len(pending),
        "pending_node_keys": sorted({p["node_key"] for p in pending}),
        "mode": run.get("run_mode") or MODE_FULL, "idle_reason": idle_reason_read(run),        # T-2
    }
    if run.get("command_subflow") is not None:
        out["subflow"] = run["command_subflow"]              # the command is for the cards of this subflow only
    # (W1): a run whose card's question an AI holds now. Idle as before, and running / paused too (the band's
    # "Running · Answering Q"; ``settle.working`` keeps such a running run from going idle).
    responding = (qa_responding_nodes(run_id, run["group_id"], rows)
                  if run["status"] in (run_store.IDLE, run_store.RUNNING, run_store.PAUSED) else frozenset())
    out["qa_responding"] = bool(responding)
    out["qa_responding_node_keys"] = sorted(responding)
    # the run tab's Q-answer AIs ("<card name> · Answer Q"), for whoever reads the run
    out["qa_responders"] = qa_responders(run_id, run["group_id"], responding) if responding else []
    from flowgate.flow.graph.ports import graph_execution_hooks
    out.update(graph_execution_hooks.call("execution_wire", run_id, run["group_id"]))
    if with_nodes:
        attempts = run_store.current_attempts(run_id)
        held = frozenset(graph_execution_hooks.call("held_nodes", run["group_id"]) or ())          #
        discarded = frozenset(graph_execution_hooks.call("discarded_nodes", run["group_id"]) or ())
        published = frozenset(graph_execution_hooks.call("published_nodes", run_id, run["group_id"]) or ())
        waiting = waiting_questions(run["group_id"])
        asked = question_nodes(run_id, run["group_id"], waiting)                                  # 0063
        raised = raised_questions(run_id, run["group_id"])
        gates = gate_wire(run, rows)                                                              #
        out["node_runs"] = [{**node_run_wire(r, run["group_id"], attempts.get(r["node_key"]), held, asked,
                                             discarded, raised, waiting),
                             "already_published": r["node_key"] in published,
                             **({"gate": gates[r["node_key"]]} if r["node_key"] in gates else {})} for r in rows]
    return out


def gate_wire(run: dict, rows: list[dict]) -> dict:
    """(run read): ``{gate node key: …}`` — the current decision summary, its job, whether
    a decision can be made now (``can_decide``), the settings lock and whether the current confirm's archive is done.
    Read by ``gate_service.gate_reader`` - not the decision's choice of the run's own rule, so a run whose stored
    snapshot is ``undecided`` is read too (``can_decide`` false); none when no gate rule with a reader is registered.
    A failed read only leaves it out; the run read goes on."""
    from flowgate.flow.graph.engine.nodes.gate import gate_reader  # noqa: PLC0415 — gate_service imports this module
    try:
        reader = gate_reader(run["run_id"])
        return dict(reader.run_wire(run, rows) or {}) if reader is not None else {}
    except Exception:  # noqa: BLE001 — the run read goes on
        _log.warning("graph gate wire read failed run=%s", run.get("run_id"), exc_info=True)
        return {}


def waiting_questions(flow_id: str) -> dict[int, str]:
    """``{item_id: doc_id}`` of the Flow's questions somebody still has to answer: the unanswered ones without those
    that ended with an earlier attempt of their card (``ended_questions``, the judgment of the open-question list).
    One read for all cards of the Flow. While the ended ones cannot be told, every unanswered question waits; a failed
    read of the questions themselves tells none. The run read goes on either way."""
    from flowgate.workspace.question.repository import ended_questions  # noqa: PLC0415
    try:
        rows = ended_questions.unanswered_of_flow(flow_id)
    except Exception:  # noqa: BLE001 — the run read goes on
        _log.warning("graph waiting questions read failed flow=%s", flow_id, exc_info=True)
        return {}
    try:
        ended = ended_questions.ended_item_ids(rows) if rows else set()
    except Exception:  # noqa: BLE001 — a question shown once too often costs less than one that is lost
        _log.warning("graph ended questions read failed flow=%s", flow_id, exc_info=True)
        ended = set()
    return {row["item_id"]: row["doc_id"] for row in rows if row["item_id"] not in ended}


def question_nodes(run_id: str, flow_id: str, waiting: Optional[dict[int, str]] = None) -> frozenset:
    """The nodes whose card shows the [Q] mark: those ``asked_items`` tells a question for."""
    return frozenset(asked_items(run_id, flow_id, waiting))


def asked_items(run_id: str, flow_id: str, waiting: Optional[dict[int, str]] = None) -> dict[str, frozenset]:
    """``{node_key: item ids}``: the questions behind each card's [Q] mark, a card without one absent. The open-question
    list shows these questions and no other (``canvas.question_marks``).

    A card is marked while its own document (result document, the root bound one included, or instruction)
    holds a question (Q&A item) that waits for an answer — the card of the document the question is on. A failed read
    marks nothing. ``waiting``: the Flow's ``waiting_questions`` when the caller read them already.

    (0084: the card stopped with its AI's question on the R document, the run idle
    ``no_targets``): also the open node whose own AI asked a question nobody has answered yet (``node_asks``) — the card
    that waits for that answer, wherever the question hangs."""
    from flowgate.flow.graph.store import assignment_store  # noqa: PLC0415
    try:
        waiting = waiting_questions(flow_id) if waiting is None else waiting
        if not waiting:
            return {}
        binding = assignment_store.root_binding(flow_id) or {}
        asked: dict[str, frozenset] = {}
        for row in run_store.node_runs(run_id):
            docs = {row.get("result_doc_id"), row.get("instruction_doc_id")}
            if row["node_key"] == binding.get("node_key"):
                docs.add(binding.get("doc_id"))
            items = {item_id for item_id, doc_id in waiting.items() if doc_id in docs} | _own_questions(flow_id, row)
            if items:
                asked[row["node_key"]] = frozenset(items)
        return asked
    except Exception:  # noqa: BLE001 — the run read goes on
        _log.warning("graph question nodes read failed flow=%s", flow_id, exc_info=True)
        return {}


def question_wait_details(flow_id: str, row: dict, waiting: Optional[dict[int, str]] = None) -> list[dict]:
    """Read the actual waiting items behind this card's Q badge. ``waiting``: as in ``question_nodes``."""
    from flowgate.workspace.question.repository import question_items
    from flowgate.flow.graph.store import assignment_store
    from flowgate.ai.invoke.engine.finalize import open_questions_raised_by_run
    try:
        docs = {row.get("result_doc_id"), row.get("instruction_doc_id")}
        binding = assignment_store.root_binding(flow_id) or {}
        if binding.get("node_key") == row["node_key"]:
            docs.add(binding.get("doc_id"))
        waiting = waiting_questions(flow_id) if waiting is None else waiting
        items = {}
        for doc_id in filter(None, docs):
            for item in question_items.list_by_doc(doc_id):
                if item["id"] in waiting and not item.get("answer_count"):
                    items[item["id"]] = item
        for ai_run_id in run_store.ai_runs_of_node(row["run_id"], row["node_key"]):
            for item in open_questions_raised_by_run(flow_id, ai_run_id):
                items[item["id"]] = item
        # (A1): a question that holds a review loop at its hop boundary carries the wait
        # phase (``loop_wait``) and the stage the loop goes on with, so the card tells it from a running loop.
        from flowgate.flow.card.settings.wait import question_loop as question_loop_wait  # noqa: PLC0415
        loop_waits = question_loop_wait.item_wait_phases(flow_id) if items else {}
        from flowgate.flow.card.settings.wait import question_turn  # noqa: PLC0415
        details = []
        for item in items.values():
            # whose turn it is (``turn`` ai / human) and, for a person's, why
            # (``handoff_kind``, ``handoff_reason``, ``handoff_policy_item``)
            detail = {"seq": item["seq"], "state": item.get("responder_state") or "pending",
                      "code": item.get("responder_error_code"),
                      "message": stored_messages.responder_message(
                          item.get("responder_error_code"), (item.get("responder_error_message") or "")[:1000],
                          request_locale.current_locale()),
                      "turn": question_turn.turn(item) or question_turn.HUMAN, **question_turn.handoff(item)}
            wait = loop_waits.get(int(item["id"]))
            if wait is not None:
                detail.update(phase=question_loop_wait.PHASE, wait_status=wait["status"],
                              resume_stage=wait["resume_stage"], waited_at=wait["waited_at"])
            details.append(detail)
        return details
    except Exception:
        _log.warning("question wait detail read failed flow=%s node=%s", flow_id, row.get("node_key"), exc_info=True)
        return []


def raised_questions(run_id: str, flow_id: str) -> dict[str, list[dict]]:
    """The questions of each card on any document of the Flow, answered ones and those of its earlier attempts too
    (``run_store.questions_of_cards``): the card's Q&A tab lists those that hang on no document the card shows. They
    never make a card wait (``node_asks``, ``question_nodes``). A failed read tells none; the run read goes on."""
    try:
        return run_store.questions_of_cards(flow_id)
    except Exception:  # noqa: BLE001 — the run read goes on
        _log.warning("graph raised questions read failed run=%s", run_id, exc_info=True)
        return {}


def node_asks(flow_id: str, row: dict) -> bool:
    """the open node run ``row``'s own AI — a run of its live attempt
    (``run_store.ai_runs_of_node``) — asked a question nobody has answered yet (``finalize.open_questions_raised_by_run``,
    the question wait's own read): the card waits for that answer. Reads only; raises on a failed read."""
    return bool(_own_questions(flow_id, row))


def _own_questions(flow_id: str, row: dict) -> set[int]:
    """The item ids of the questions ``node_asks`` tells of; none for a node run that is not open."""
    if row.get("status") != "open":
        return set()
    from flowgate.ai.invoke.engine.finalize import open_questions_raised_by_run  # noqa: PLC0415

    return {item["id"] for ai_run_id in run_store.ai_runs_of_node(row["run_id"], row["node_key"])
            for item in open_questions_raised_by_run(flow_id, ai_run_id)}


QA_PENDING_GRACE_SEC = 600      # how long an unclaimed question counts as the AI's turn (``_qa_held``)
QA_RESPONDING_CODE = "qa_responding"        # ``resume_run`` refused while an AI answers a card's question


QA_RESPONDER_LABELS = {"ko": "{name} · Q 답변", "en": "{name} · Q answer", "ja": "{name} · Q回答"}


def qa_responders(run_id: str, flow_id: str, node_keys: Iterable[str]) -> list[dict]:
    """the run tab's Q-answer AIs — one entry per question of ``node_keys`` (the run's
    ``qa_responding_node_keys``) that is the AI's turn: ``label`` "<card name> · Answer Q", the card (``node_key``,
    ``card_name``), the question (``item_id``, ``seq``, ``doc_id``) and its responder (``responder_run_id``,
    ``provider_id``, ``state``: ``answering`` while a responder run works, ``starting`` before one claimed it /
    between retries, ``retry_wait`` while its fast retries are spent and the next try waits for its interval — still
    the AI's turn, rule 2). Part of the run read, so whoever may read the Flow's run sees it, not only who started it.
    Reads only; a failed read lists nothing."""
    from flowgate.ai.invoke.engine.finalize import open_questions_raised_by_run  # noqa: PLC0415
    from flowgate.flow.card.settings.wait import question_turn  # noqa: PLC0415

    keys = sorted({k for k in node_keys or () if k})
    if not keys:
        return []
    try:
        from flowgate.flow.card.identity import document_cards  # noqa: PLC0415
        titles = document_cards.card_titles(flow_id, keys)
    except Exception:  # noqa: BLE001 — the node key stands in for its name
        _log.warning("qa responder card titles read failed flow=%s", flow_id, exc_info=True)
        titles = {}
    out: list[dict] = []
    label = QA_RESPONDER_LABELS[request_locale.current_locale()]
    try:
        for key in keys:
            name = titles.get(key) or key
            seen: set = set()
            for ai_run_id in run_store.ai_runs_of_node(run_id, key):
                for item in open_questions_raised_by_run(flow_id, ai_run_id):
                    if item.get("id") in seen or not question_turn.ai_turn(item):
                        continue
                    seen.add(item.get("id"))
                    dispatched = item.get("responder_state") == "dispatched" and item.get("responder_run_id")
                    out.append({"label": label.format(name=name), "node_key": key, "card_name": name,
                                "item_id": item.get("id"), "seq": item.get("seq"),
                                "doc_id": item.get("anchor_doc_id"),
                                "responder_run_id": item.get("responder_run_id") if dispatched else None,
                                "provider_id": item.get("responder_requested_provider_id") if dispatched else None,
                                "state": "answering" if dispatched else (
                                    "retry_wait" if question_turn.retry_waiting(item) else "starting")})
    except Exception:  # noqa: BLE001 — the run read goes on
        _log.warning("qa responder list read failed run=%s", run_id, exc_info=True)
    return out


def qa_responding_nodes(run_id: str, flow_id: str, rows: Optional[list[dict]] = None, *, now=None,
                        any_status: bool = False) -> frozenset:
    """(W1, NR the earlier change; F57 ⓪ 0001-R 4.3.2): the open nodes of the run whose own AI — a run of its live
    attempt (``run_store.ai_runs_of_node``) — asked a question (``finalize.open_questions_raised_by_run``) that an AI holds
    now (``_qa_held``):

    - an automatic Q&A responder answers it: the item's ``responder_state`` is ``dispatched`` and its ``responder_run_id``
      is an AI run still live (``ai_invoke.runtime.is_run_live``, the responder's own liveness probe);
    - or no responder claimed it yet and the next dispatch puts it to an AI (``question_wait.responder_pending``:
      no responder state, or an unclaimed ``run_in_progress`` refusal) — the gap between the asker's end and its
      responder's start (the Flow's AI busy, the start deferred). Bounded: only while the item was created or last
      touched within ``QA_PENDING_GRACE_SEC``, and never without that time, so a question nobody will ever dispatch
      cannot keep the run working forever (it then falls back to a person's wait, as before).

    ``question`` (``question_nodes``) cannot tell it: a person's wait (``failed`` / ``user_decision``) carries the same
    mark. An item failed, handed to a person or answered, another run's or attempt's question, and a failed read tell
    none (a hold that never locks). ``rows``: the run's node runs when the caller read them already. The run read tells
    it for an idle, running or paused run; ``settle.working`` keeps a running / paused run working while it is so.
    ``any_status`` (``settle``): every node of ``rows``, not only open ones — a card already past its
    step whose AI's question an AI still answers keeps the run from moving on. Reads only."""
    from flowgate.ai.invoke.engine.finalize import open_questions_raised_by_run  # noqa: PLC0415

    try:
        nodes: set[str] = set()
        moment = _instant(now) or datetime.now(timezone.utc)
        for row in (run_store.node_runs(run_id) if rows is None else rows):
            if row.get("status") != "open" and not any_status:
                continue
            for ai_run_id in run_store.ai_runs_of_node(run_id, row["node_key"]):
                if any(_qa_held(item, moment) for item in open_questions_raised_by_run(flow_id, ai_run_id)):
                    nodes.add(row["node_key"])
                    break
        return frozenset(nodes)
    except Exception:  # noqa: BLE001 — the run read goes on; nothing is held
        _log.warning("graph qa responding read failed run=%s", run_id, exc_info=True)
        return frozenset()


def _qa_held(item: dict, now: datetime) -> bool:
    """An AI holds the unanswered question ``item`` now (``qa_responding_nodes``). Raises on a failed read."""
    from flowgate.workspace.question.repository import question_items as db_question_items  # noqa: PLC0415
    from flowgate.ai.invoke.engine import runtime as ai_runtime  # noqa: PLC0415
    from flowgate.flow.card.settings.wait import question as question_wait  # noqa: PLC0415

    if int(item.get("answer_count") or 0):
        return False
    if item.get("responder_state") == db_question_items.RESPONDER_DISPATCHED:
        return bool(item.get("responder_run_id")) and bool(ai_runtime.is_run_live(item["responder_run_id"]))
    if not item.get("anchor_doc_id") or not question_wait.responder_pending(item):
        return False                            # a person's wait (failed / user_decision), or nothing to dispatch on
    touched = [t for t in (_instant(item.get("created_at")), _instant(item.get("updated_at"))) if t is not None]
    return bool(touched) and 0 <= (now - max(touched)).total_seconds() <= QA_PENDING_GRACE_SEC


def _instant(value) -> Optional[datetime]:
    """A stored time (a datetime, or an ISO string; naive is UTC), else None."""
    if isinstance(value, datetime):
        moment = value
    elif isinstance(value, str) and value:
        try:
            moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=timezone.utc)


def node_run_wire(row: dict, flow_id: str, attempt_id: Optional[str] = None, held: Optional[frozenset] = None,
                  asked: Optional[frozenset] = None, discarded: Optional[frozenset] = None,
                  raised: Optional[dict[str, list[dict]]] = None,
                  waiting: Optional[dict[int, str]] = None) -> dict:
    """``stage`` (``instruction`` / ``result``, null for a node no AI starts) and the
    card run's ``instruction_doc_id`` (null until known). the node's current ``attempt_id`` (its active
    attempt, else its last ended one; null for a node not opened since migration 151). That attempt's
    result integration (``integration_status``, ``integration_reason``; null when it has none). Whether its
    card is held (``hold``; ``held``: the Flow's held node keys when the caller read them already). 0063: whether its
    document holds a question that waits for an answer (``question``; ``asked``: ``question_nodes``, ``waiting``:
    ``waiting_questions``, when the caller read them already).
    whether its card is running now (``node_running``, ``running_lock``). The questions of all its attempts on any
    document of the Flow (``raised_questions``; ``raised``: the run's when the caller read them already)."""
    from flowgate.flow.graph.ports import graph_execution_hooks
    if held is None:
        held = frozenset(graph_execution_hooks.call("held_nodes", flow_id) or ())
    if discarded is None:                      # The card is discarded (never shown held as well)
        discarded = frozenset(graph_execution_hooks.call("discarded_nodes", flow_id) or ())
    if asked is None:
        asked = question_nodes(row["run_id"], flow_id, waiting)
    if raised is None:
        raised = raised_questions(row["run_id"], flow_id)
    dispatch = dispatch_block(row)
    failure = graph_execution_hooks.call("write_failure", row)
    if failure and failure != "question_pending" and dispatch is not None:   # T-A1: a question wait, no error
        dispatch = {**dispatch, "error_code": failure}
        # the failed writer's short cause (``provider_capacity``, ``provider_failed``, ...), only
        # when the records tell one; the provider's output itself is never put on the wire.
        detail = graph_execution_hooks.call("write_failure_detail", row) if failure == "ai_invoke_failed" else None
        if detail:
            dispatch["error_detail"] = detail
    current_error = row.get("dispatch_error_code")
    if dispatch is not None and current_error and dispatch.get("error_code") == current_error:
        # a refused AI start keeps its safe detail (code / message / phase / retryable / run_id)
        start_failure = start_failure_of(row)
        if start_failure:
            dispatch = {**dispatch, START_FAILURE_KEY: start_failure}
    running = running_lock(flow_id, row)
    state = intervention(flow_id, row)                                                     # T-2
    reason = approval_wait_reason(flow_id, row) if state else None
    waits = question_wait_details(flow_id, row, waiting) if row["node_key"] in asked else []
    # the card [Q] — "AI answering" (an AI holds one of its questions) or "Waiting for human answer"
    question_state = None
    if row["node_key"] in asked:
        question_state = ("ai_answering" if any(w.get("turn") == "ai" for w in waits) else "awaiting_human")
    return {**graph_execution_hooks.call("execution_wire", row["run_id"], flow_id, attempt_id or ""),
            **(graph_execution_hooks.call("integration_wire", attempt_id) or {}),
            "node_key": row["node_key"], "status": row["status"], "opened_at": row.get("opened_at"),
            "finished_at": row.get("finished_at"), "result_doc_id": row.get("result_doc_id"),
            "root_bound": bool(row.get("root_bound")), "dispatch": dispatch,
            "awaiting_approval": False,                     # T-2: no person approves a card (T-3 / T-5 remove it)
            "approval_wait_reason": reason,                                                         # B-2
            "intervention": state,                                                                  # T-2
            "stage": row.get("stage"), "instruction_doc_id": row.get("instruction_doc_id"),
            "attempt_id": attempt_id, "hold": row["node_key"] in held and row["node_key"] not in discarded,
            "discarded": row["node_key"] in discarded, "question": row["node_key"] in asked,
            "question_wait": waits, "question_state": question_state,
            "raised_questions": raised.get(row["node_key"], []),
            "node_running": running, "node_running_cause": running_cause(flow_id, row, running), **stage_view(flow_id, row, attempt_id, reason),
            **uncarried_changes(row, attempt_id)}


def uncarried_changes(row: dict, attempt_id: Optional[str]) -> dict:
    """``uncarried_changes`` -- ``{"attempts", "files", "unknown"}`` of the earlier
    attempts of the node whose uncommitted changes its attempt did not take, null when none. A notice only: a failed
    read is null; the run read goes on."""
    from flowgate.flow.graph.ports import graph_execution_hooks
    try:
        value = (graph_execution_hooks.call("uncarried_wire", row.get("run_id"), attempt_id) or {}).get(
            "uncarried_changes")
    except Exception:  # noqa: BLE001 — the run read goes on
        _log.warning("graph uncarried changes read failed node=%s", row.get("node_key"), exc_info=True)
        value = None
    return {"uncarried_changes": value if isinstance(value, dict) else None}


def stage_view(flow_id: str, row: dict, attempt_id: Optional[str], reason: Optional[str]) -> dict:
    """(P-1): ``wait_reason``, ``stage_assignments`` and ``approval_wait_submission`` of the
    node run (``card_settings_ports.stage_view``; no handler: none of the keys). A failed read is null; the read goes
    on. A read only: no role is resolved, no assignment written."""
    try:
        return card_settings_ports.stage_view(flow_id, row, attempt_id, reason)
    except Exception:  # noqa: BLE001 — the run read goes on
        _log.warning("graph stage view read failed flow=%s node=%s", flow_id, row.get("node_key"), exc_info=True)
        return {"wait_reason": None, "stage_assignments": None, "approval_wait_submission": None}


def intervention(flow_id: str, row: dict) -> Optional[dict]:
    """(T-2): ``{"kind", "reason"}`` of the node run's card in intervention, or None. A failed read
    tells none; the run read goes on."""
    try:
        return node_approval.intervention(flow_id, row)
    except Exception:  # noqa: BLE001 — the run read goes on
        _log.warning("graph intervention read failed flow=%s node=%s", flow_id, row.get("node_key"), exc_info=True)
        return None


def approval_wait_reason(flow_id: str, row: dict) -> Optional[str]:
    """B-2: why the node run's result was not approved automatically (the latest B-1 reason), or
    None. A failed read tells none; the run read goes on."""
    try:
        return card_settings_ports.approval_wait_reason(flow_id, row)
    except Exception:  # noqa: BLE001 — the run read goes on
        _log.warning("graph approval wait reason read failed flow=%s node=%s", flow_id, row.get("node_key"), exc_info=True)
        return None


def running_cause(flow_id: str, row: dict, running: bool) -> Optional[str]:
    """R5: only active cards pay for a cause read; a read race/error yields unknown."""
    if not running:
        return None
    try:
        return card_settings_ports.node_running_cause(flow_id, row["node_key"]) or "unknown"
    except Exception:  # noqa: BLE001 — preserve the run read and its running lock
        _log.warning("graph running cause read failed flow=%s node=%s", flow_id, row.get("node_key"), exc_info=True)
        return "unknown"


def running_lock(flow_id: str, row: dict) -> bool:
    """the card settings' running lock of the node run ``row``'s card (``card_settings_ports.node_running``,
    the one a title save is refused by). Only an open or review node can be running, so no other is asked.
    that lock is the node's *actual running* (an AI execution of it requested
    or running, or an AI review loop on its result), so an open node a person or a setup waits on is not running."""
    return row.get("status") in ("open", "review") and card_settings_ports.node_running(flow_id, row["node_key"])
