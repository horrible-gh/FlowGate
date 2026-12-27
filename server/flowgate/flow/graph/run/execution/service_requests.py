"""Durable execution requests of Graph AI executions: a write, a hop, a loop and a result recovery.

Split out of ``service.py``: the request of one execution for an attempt (``request_write`` / ``request_hop`` /
``request_loop`` / ``request_loop_locked`` / ``request_result_recovery``), the origin a request records and the
Graph Time Machine refusal judged inside the step's guard. ``service`` re-exports every name here.
"""
from __future__ import annotations

import json

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store
from flowgate.workspace.project.repository import groups as db_groups
from flowgate.flow.graph.store import run_store
from flowgate.flow.graph.ports import graph_execution_hooks
from flowgate.flow.graph.run.execution import store as ledger, workspace, scheduling, fencing

_e = tables.graph_attempt_runs.c
_a = tables.graph_node_attempts.c
_r = tables.graph_runs.c
_n = tables.graph_node_runs.c


def _settle_idle(run, project_id, jobs):
    """An idle run whose card was asked to work goes on again. ``jobs`` (a list) is filled with the starts of other
    cards this settlement queued, once it succeeded: they run after the commit, outside the Flow guard."""
    from flowgate.flow.graph.engine.run import apply as run_apply
    started: list = []
    run_apply.settle_run(run_apply.load_context(run, project_id, None, started))
    jobs.extend(started)


def request_write(job, jobs):
    """``jobs`` (a list): filled with the starts an idle run's settlement queued; the caller runs them after its commit,
    behind the start of ``job`` itself (which is never among them)."""
    # Called inside the transaction opening the node or advancing its instruction stage.
    attempt = run_store.active_attempt_id(job["run_id"], job["node_key"])
    if not attempt:
        raise ledger.LeaseLost("write has no active attempt")
    # a stopping run requests nothing (inside the guard). The engine's own opening of a node is no attempt token's
    # write. 0083 WP-3: a person's approval on an idle run opens the next one at once
    # (``frontier.defers``) after taking the run back to running (``command.wake_approval``), so the opening requests on
    # a running run; ``OPENING`` still admits idle as before (the settlement below), the acquire needs running / paused.
    fencing.check(attempt, "request_write", statuses=fencing.OPENING)
    _refuse_time_machine(job["flow_id"], attempt, "request_write")
    job["graph_attempt_id"] = attempt
    payload = dict(job)
    payload.pop("graph_exec_id", None)
    # A dispatch token's raw bearer is never persisted in the execution journal.
    payload["token"] = {"token_id": (job.get("token") or {}).get("token_id")}
    # (P-1): the assignment that made the request and the call's origin, at the top level
    # of the request (and in the ledger's assignment columns); a pre-feature attempt's card call names no assignment.
    ref = job.get("assignment_ref")
    origin = job.get("invocation_origin") or _legacy_origin(job, attempt)
    job["invocation_origin"] = origin
    payload["invocation_origin"] = origin
    old = run_store._one(sa.select(tables.graph_attempt_runs).where(
        _e.attempt_id == attempt, _e.status.in_(["requested", "running"])))
    if old:
        prior = json.loads(old["request_json"])
        # An already written instruction skips its process, then hands off to the result.
        if old["status"] == "requested" and prior.get("job", {}).get("stage") == "instruction" \
                and job.get("stage") == "result":
            ledger.cancel(old["exec_id"], None, "requested")
        else:
            raise ledger.LeaseLost("attempt already has an execution")
    request = {"type": "write", "job": payload, "invocation_origin": origin}
    if ref:
        request["assignment_ref"] = ref
    job["graph_exec_id"] = ledger.request(attempt, job["run_id"], "write", request,
                                          assignment=(ref["stage"], ref["seq"]) if ref else None)
    run = run_store.run_by_id(job["run_id"])
    if run and run["status"] == "idle":
        _settle_idle(run, job.get("project_id"), jobs)
    return job["graph_exec_id"]


def _legacy_origin(job, attempt):
    """P-1 §7.2: the origin of a card call of a pre-feature attempt (no assignment reference)."""
    purpose = "instruction_write" if job.get("stage") == "instruction" else "result_write"
    if job.get("instruction_retry"):
        purpose = "instruction_write_retry"
    elif job.get("result_retry"):
        purpose = "result_write_retry"
    from flowgate.workspace.document.repository import documents
    doc = documents.get_by_id(job.get("target_doc_id")) if job.get("target_doc_id") else None
    return {"origin_kind": "card_legacy_attempt", "purpose": purpose,
            "role": "instruction" if job.get("stage") == "instruction" else "execution",
            "role_source": "legacy_attempt", "requested_ai_id": job.get("provider_id"),
            "target": {"flow_id": job.get("flow_id"), "graph_run_id": job.get("run_id"), "node_key": job.get("node_key"),
                       "attempt_id": attempt, "stage": job.get("stage"), "seq": None, "doc_id": (doc or {}).get("doc_id"),
                       "doc_revision_no": int(doc.get("revision_no") or 0) if doc else None},
            "round_no": None}


def _attempt_for_document(flow_id, doc_id):
    if not get_store().table_exists("graph_attempt_runs"):
        return None
    # Both columns are nullable: a missing document matches no card, where ``== None`` would be IS NULL.
    of_document = sa.null() if doc_id is None else sa.or_(_n.result_doc_id == doc_id, _n.instruction_doc_id == doc_id)
    return run_store._one(
        sa.select(tables.graph_node_attempts).select_from(tables.graph_node_attempts)
        .join(tables.graph_runs, _r.run_id == _a.run_id)
        .join(tables.graph_node_runs, sa.and_(_n.run_id == _a.run_id, _n.node_key == _a.node_key))
        .where(_r.group_id == flow_id, of_document)
        .order_by(sa.case((_a.status == "active", 0), else_=1), _a.created_at.desc(), _a.attempt_id.desc())
        .limit(1))


def _guarded_request(flow_id, doc_id, kind, payload, existing, attempt_id, operation, statuses, jobs, assignment=None,
                     reworked=False):
    """The guarded body of a document's hop / loop request (``_request_document``), inside the caller's Flow guard.
    ``jobs`` (a list): as ``request_write``'s.
    ``reworked`` (``_loop_start``): the document leaves ``rejected`` with the request, in the same transaction."""
    attempt = _attempt_for_document(flow_id, doc_id)
    if not attempt:
        raise ledger.LeaseLost("document has no Graph attempt")
    if attempt_id and attempt["attempt_id"] != attempt_id:
        raise fencing.refuse(attempt_id, operation, "attempt_superseded", active_attempt_id=attempt["attempt_id"])
    fencing.check(attempt["attempt_id"], operation, statuses=statuses)
    _refuse_time_machine(flow_id, attempt["attempt_id"], operation)
    if existing:
        row = ledger.get(existing)
        if not row or row["attempt_id"] != attempt["attempt_id"] or row["status"] != "requested":
            raise ledger.LeaseLost("execution is no longer requested")
        return existing
    # A prewritten instruction skips its writer and hands ownership to its review.
    # Cancel only the still-requested instruction writer of this exact attempt/document.
    if payload.get("type") == "loop":
        pending = run_store._one(sa.select(tables.graph_attempt_runs).where(
            _e.attempt_id == attempt["attempt_id"], _e.status == "requested"))
        if pending:
            prior = json.loads(pending["request_json"])
            row = run_store._one(sa.select(_n.instruction_doc_id, _n.stage).where(
                _n.run_id == attempt["run_id"], _n.node_key == attempt["node_key"])) or {}
            if (prior.get("job", {}).get("stage") == "instruction" and row.get("stage") == "instruction"
                    and row.get("instruction_doc_id") == doc_id):
                ledger.cancel(pending["exec_id"], None, "requested")
    # only an explicit, real re-review can recover a missing legacy handoff.
    recovery = None
    if not assignment and not existing and kind == "review" and payload.get("type") == "loop":
        from flowgate.flow.card.settings.review.result_recovery import prepare_explicit_review
        recovery = prepare_explicit_review(flow_id, attempt, doc_id, payload)
        if recovery is not None:
            assignment = (recovery["stage"], recovery["seq"])
    if not payload.get("invocation_origin"):
        from flowgate.workspace.document.repository import documents
        doc = documents.get_by_id(doc_id) or {}
        row = run_store._one(sa.select(_n.stage).where(
            _n.run_id == attempt["run_id"], _n.node_key == attempt["node_key"])) or {}
        base = "instruction" if row.get("stage") == "instruction" else "result"
        purpose = base + ("_rework" if kind == "rework" else "_review_round")
        loop = payload.get("loop") or {}
        payload["invocation_origin"] = {
            "origin_kind": "card_legacy_attempt", "purpose": purpose, "role_source": "legacy_attempt",
            "requested_ai_id": loop.get("rework_provider_id" if kind == "rework" else "reviewer_provider_id"),
            "target": {"flow_id": flow_id, "graph_run_id": attempt["run_id"], "node_key": attempt["node_key"],
                       "attempt_id": attempt["attempt_id"], "stage": base + "_review", "seq": None,
                       "doc_id": doc_id, "doc_revision_no": int(doc.get("revision_no") or 0)}}
    if reworked:
        from flowgate.ai.invoke.engine import review
        review.leave_rejected(doc_id)
    result = ledger.request(attempt["attempt_id"], attempt["run_id"], kind, payload, assignment=assignment)
    if recovery is not None:
        from flowgate.flow.card.settings.stages import assignment as stage_assignment
        stage_assignment.store.set_intent(recovery["attempt_id"], recovery["stage"], recovery["seq"],
                                          stage_assignment.store.INTENT_EXECUTION, result)
    # An explicit review may start while its card was idle awaiting a person.
    run = run_store.run_by_id(attempt["run_id"])
    if run and run["status"] == "idle":
        _settle_idle(run, (db_groups.get_by_id(flow_id) or {}).get("project_id"), jobs)
    return result


def _request_document(flow_id, doc_id, kind, payload, existing=None, attempt_id=None, reworked=False):
    attempt = _attempt_for_document(flow_id, doc_id)
    if not attempt:
        if existing:
            raise ledger.LeaseLost("recovered attempt is no longer active")
        return None
    operation = "hop_" + kind
    # a review / rework hop of an attempt that may not write any more (its run not running or paused, the attempt
    # not active) is refused (and recorded) before its guard, and judged again inside it (a refusal there is recorded
    # after the rollback, ``fencing.guarded``). Q439: the hop of a person's explicit review request is also taken
    # on an idle run (and takes it back to running below); an automatic hop is not. ``attempt_id``: the attempt the
    # run-end stage asking for the hop was made for — a node opened again since is not its to review.
    statuses = fencing.IDLE_EXCEPTED if graph_execution_hooks.explicit() and not existing else fencing.WRITABLE
    if attempt_id and attempt["attempt_id"] != attempt_id:
        raise fencing.refuse(attempt_id, operation, "attempt_superseded", active_attempt_id=attempt["attempt_id"])
    fencing.require(attempt["attempt_id"], operation, statuses=statuses)
    jobs: list = []
    exec_id = fencing.guarded(flow_id, lambda: _guarded_request(flow_id, doc_id, kind, payload, existing, attempt_id,
                                                                operation, statuses, jobs, reworked=reworked))
    if jobs:
        from flowgate.flow.graph.engine.run import service as run_service
        # The caller starts this execution itself once it has its id.
        with scheduling.started_by_requester(exec_id):
            run_service.run_jobs(jobs)
    return exec_id


def request_hop(flow_id, bundle, gate, kind):
    clean = {k: v for k, v in bundle.items() if k != "_graph_exec_id"}
    return _request_document(flow_id, gate["slot"]["doc_id"], kind,
                             {"type": "hop", "flow_id": flow_id, "bundle": clean, "gate": gate, "kind": kind},
                             bundle.get("_graph_exec_id"))


def request_result_recovery(project_id, flow_id, doc_id, issued_to, loop):
    """the existing user's re-review route, before AI admission or token issuance.

    Only a legacy AI result missing its assigned review takes this path. Every
    proof is repeated under request_loop's normal fences and Flow transaction.
    """
    if not graph_execution_hooks.explicit():
        return None
    from flowgate.flow.card.settings.runtime import run_reads, run_steps
    from flowgate.flow.card.settings.stages import assignment as stage_assignment
    attempt = _attempt_for_document(flow_id, doc_id)
    if not attempt or stage_assignment.is_legacy_attempt(attempt["attempt_id"]):
        return None
    row = run_reads.node_run(attempt["run_id"], attempt["node_key"])
    writer = stage_assignment.store.read(attempt["attempt_id"], stage_assignment.RESULT, 0)
    doc = run_steps.document_row(doc_id)
    if (not row or row.get("status") != "review" or row.get("result_doc_id") != doc_id
            or not writer or writer.get("actor") != stage_assignment.AI
            or not str((doc or {}).get("origin_ai_run_id") or "").startswith("aiv_")
            or stage_assignment.current_review_assignment(
                attempt["attempt_id"], stage_assignment.RESULT_REVIEW) is not None):
        return None
    return request_loop(project_id, flow_id, doc_id, issued_to, loop, "Explicit legacy result re-review",
                        attempt["node_key"], attempt_id=attempt["attempt_id"])


def _loop_baseline(baseline: dict, loop: dict) -> dict:
    """a loop built for a result writer's answered questions (``fields.answer_rework``)
    starts with the writer's rework (``starts_with_rework``) even on a document no review rejected; that first rework is
    no review round (the loop counts review hops). So does the loop of a test card started again on its broken cases
    (``fields.REWORK_FIRST_KEY``)."""
    if (loop.get("answer_rework") or loop.get("rework_first")) and loop.get("rework_provider_id"):
        return {**baseline, "starts_with_rework": True}
    return baseline


def _loop_start(doc_id, loop):
    """``(baseline, kind, reworked)`` of a loop about to be requested. ``reworked``: a rejected test card whose scenario
    is already reworked starts with its review; its request takes the document out of ``rejected``."""
    from flowgate.ai.invoke.engine import review
    baseline = review.compute_review_baseline(doc_id)
    answers_first = bool(loop.get("answer_rework") and loop.get("rework_provider_id"))
    reworked = bool(baseline.get("starts_with_rework") and not answers_first
                    and review.reworked_since_rejection(doc_id))
    if reworked:
        baseline = {**baseline, "starts_with_rework": False}
    baseline = _loop_baseline(baseline, loop)
    return baseline, "rework" if baseline.get("starts_with_rework") else "review", reworked


def request_loop(project_id, flow_id, doc_id, issued_to, loop, basis, node_key, existing=None, attempt_id=None):
    baseline, kind, reworked = _loop_start(doc_id, loop)
    return _request_document(flow_id, doc_id, kind, {
        "type": "loop", "project_id": project_id, "flow_id": flow_id, "doc_id": doc_id,
        "issued_to": issued_to, "loop": {**loop, **baseline, "current_stage": kind},
        "basis": basis, "node_key": node_key}, existing, attempt_id, reworked=reworked)


def request_loop_locked(project_id, flow_id, doc_id, issued_to, loop, basis, node_key, *, assignment_ref, jobs,
                        origin=None, statuses="writable", attempt_id=None):
    """(L-2): ``request_loop`` inside the caller's Flow guard (the review assignment's own
    transaction) — no guard of its own, no AI start: the same judgements (``fencing.check``, the Time Machine refusal,
    the pending instruction writer's cancel, the idle run's settlement) and a ledger request carrying the assignment
    (its columns, and ``assignment_ref`` / ``invocation_origin`` at the top of the request). ``statuses``:
    ``writable`` (an AI run's end) or ``idle_excepted`` (a person's held step, Q439). A refusal raises; the caller rolls
    its savepoint back. ``jobs`` (a list): filled with the starts an idle run's settlement queued; the caller runs them
    after its commit, behind the loop's own start, and drops them with a savepoint it rolls back."""
    from flowgate.flow.graph.canvas.flow_guard import held_guard
    if held_guard() != ("flow", flow_id):
        raise RuntimeError("request_loop_locked runs inside its Flow guard")
    baseline, kind, reworked = _loop_start(doc_id, loop)
    payload = {"type": "loop", "project_id": project_id, "flow_id": flow_id, "doc_id": doc_id,
               "issued_to": issued_to, "loop": {**loop, **baseline, "current_stage": kind},
               "basis": basis, "node_key": node_key, "assignment_ref": dict(assignment_ref)}
    if origin is not None:
        payload["invocation_origin"] = dict(origin)
    chosen = fencing.IDLE_EXCEPTED if statuses == "idle_excepted" else fencing.WRITABLE
    return _guarded_request(flow_id, doc_id, kind, payload, None, attempt_id, "hop_" + kind, chosen, jobs,
                            assignment=(assignment_ref["stage"], assignment_ref["seq"]), reworked=reworked)


def request_origin(exec_id):
    """The ``invocation_origin`` / ``assignment_ref`` a ledger request carries (P-1 §7.2), or ``{}``."""
    row = ledger.get(exec_id) if exec_id else None
    try:
        payload = json.loads(row["request_json"]) if row else {}
    except (TypeError, ValueError):
        return {}
    return {k: payload[k] for k in ("invocation_origin", "assignment_ref") if k in payload}


def _hop_origin(payload, loop):
    """The successor hop's origin: the same assignment, the hop's purpose, its provider and its round (P-1 §7.2)."""
    origin = dict(payload.get("invocation_origin") or {})
    ref = payload.get("assignment_ref") or {}
    if not origin or not ref:
        return origin or None
    review_stage = "instruction" if ref.get("stage") == "instruction_review" else "result"
    rework = loop.get("current_stage") == "rework"
    origin.update(purpose=f"{review_stage}_{'rework' if rework else 'review_round'}",
                  role="rework" if rework else ("instruction_review" if review_stage == "instruction" else "review"),
                  requested_ai_id=loop.get("rework_provider_id") if rework else loop.get("reviewer_provider_id"),
                  round_no=loop.get("round_no"))
    return origin


def _time_machine():
    from flowgate.flow.graph.time_machine import operation
    return operation


def _refuse_time_machine(flow_id, attempt_id, operation):
    """inside the step's guard: while a Graph Time Machine operation of the Flow is unfinished no execution is
    requested — not an opened node's write (a person's approval opening the next node of the idle run), not a person's
    explicit review / rework (which would take the idle run back to running under the operation). Recorded as a fence
    refusal once the guard rolled back; the person's request answers 409 ``graph_attempt_inactive``."""
    if _time_machine().busy(flow_id):
        raise fencing.refuse(attempt_id, operation, "time_machine_in_progress")
