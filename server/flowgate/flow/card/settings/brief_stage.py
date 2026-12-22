"""A test card's brief writer: its instruction AI writes the empty brief before the cases are written.

- ``defer`` (the node's opening, inside the run step's Flow guard): a test card whose brief is used, whose brief line's
  document is readable and blank, and whose ``instruction_ai`` is set starts that AI on the brief (an edit of the line's
  document, bound to the node's attempt) after the commit. The case writing stage, an AI's or a person's, waits for it.
  A written brief, an omitted brief or no instruction AI changes nothing: the cases are written at once, as before.
  A one-stage card's write-and-run (its result stage) waits for the brief the same way.
- ``finish`` (``review_stage.on_run_ended``): the brief writer of the waiting attempt ended. A clean end with a written
  brief goes to the brief review (``instruction_review_ai`` / ``instruction_review_count``, the run card's instruction
  review loop) when the count asks for one, else to the case writing stage; the review loop's end goes to the case
  writing stage too (the brief has no approval). Any other end fails the case writing stage (an explicit command opens
  a new attempt). A run started for another attempt changes nothing.
"""
from __future__ import annotations

import logging
from typing import Optional

from flowgate.flow.card.documents import lines as card_lines
from flowgate.flow.card.documents import slots as card_slots
from flowgate.flow.card.settings import fields, repository
from flowgate.flow.card.settings.runtime import auto_approval, flow_access, run_reads, run_steps
from flowgate.flow.graph.canvas.flow_guard import with_flow_guard
from flowgate.flow.graph.engine.nodes import dispatch as node_dispatch

_log = logging.getLogger(__name__)


def view(flow_id: str, node: dict, stored: dict) -> dict:
    """``{omitted, written}`` of a test card's brief for the screen: omitted (the instruction AI row is dimmed) and
    written (a brief with a body: the instruction AI is not called, shown as not used)."""
    omitted = card_slots.brief_omitted(stored)
    try:
        written = bool(card_lines.brief_line_state(flow_id, node)["body"])
    except Exception:  # noqa: BLE001 — a settings read is never failed by its brief
        _log.warning("brief not read flow=%s node=%s", flow_id, node.get("node_key"), exc_info=True)
        written = False
    return {"omitted": omitted, "written": written}


def due(flow_id: str, node: dict, stored: dict) -> Optional[tuple[dict, str]]:
    """``(brief document, instruction AI)`` when the card's instruction AI writes its brief now, else None."""
    if fields.card_kind(node.get("node_type"), node.get("doc_type")) != fields.TEST:
        return None
    provider = fields.brief_writer(stored)
    if provider is None:
        return None
    state = card_lines.brief_line_state(flow_id, node)
    if state["document"] is None or not state["readable"] or state["body"]:
        return None
    return state["document"], provider


def defer(ctx, node: dict, a: dict, issued_to: str, stored: dict) -> bool:
    """At the node's opening: queue the brief writer when it is due; True when the case writing stage ``a`` (an AI's
    or a person's) waits for it, False when it acts now."""
    from flowgate.flow.card.settings.stages import assignment as sa  # noqa: PLC0415

    if (a.get("reused_doc_id") or a.get("actor") not in (sa.AI, sa.PERSON)
            or a.get("stage_state") not in (sa.ACTIVE, sa.WAITING)):
        return False
    try:
        found = due(ctx.flow_id, node, stored)
    except Exception:  # noqa: BLE001 — an unreadable brief writes the cases as before
        _log.warning("brief writer not judged flow=%s node=%s", ctx.flow_id, node.get("node_key"), exc_info=True)
        return False
    if found is None:
        return False
    doc, provider = found
    job = {"flow_id": ctx.flow_id, "project_id": ctx.project_id, "run_id": ctx.run_id, "node_key": node["node_key"],
           "attempt_id": a["attempt_id"], "doc_id": doc["doc_id"], "provider_id": provider, "issued_to": issued_to,
           "root_doc_id": run_steps.root_doc_id(ctx)}
    ctx.jobs.append(lambda: start(job))
    return True


def start(job: dict) -> None:
    """Post-commit: start the instruction AI on the brief, or fail the waiting case writing stage."""
    try:
        _launch(job)
    except Exception as exc:  # noqa: BLE001
        _log.warning("brief writer start failed flow=%s node=%s: %s", job["flow_id"], job["node_key"], exc)
        _fail(job["flow_id"], job["run_id"], job["node_key"], job["attempt_id"],
              node_dispatch._start_failure(exc))


def _launch(job: dict) -> None:
    from flowgate.account.identity.tokens import service as token_service  # noqa: PLC0415
    from flowgate.ai.invoke import service as ai_invoke_service  # noqa: PLC0415
    from flowgate.ai.prompt.mention import service as mention_service  # noqa: PLC0415
    from flowgate.flow.card.identity import card_memo_hooks  # noqa: PLC0415
    from flowgate.flow.graph.engine.nodes.ai_node_starter import _module_of, api_base_url  # noqa: PLC0415
    from flowgate.workspace.document.repository import documents as db_documents  # noqa: PLC0415

    flow_id, project_id, doc_id, issued_to = job["flow_id"], job["project_id"] or "", job["doc_id"], job["issued_to"]
    parent = db_documents.get_by_id(doc_id)
    if parent is None:
        raise RuntimeError("the card's brief document is gone")
    root = job.get("root_doc_id")
    refs = [root] if root and root != doc_id else None

    def _issue(ai_run_id: Optional[str] = None) -> dict:
        issue = token_service.issue(project=project_id, group_id=flow_id, action_scope="edit", doc_ref=doc_id,
                                    issued_to=issued_to, provider_id=job["provider_id"], ai_run_id=ai_run_id)
        mention = mention_service.build_mention_from_token_rec(
            token_rec={"project": project_id, "group_id": flow_id, "scratch_dir": issue["scratch_dir"]},
            head_type=card_slots.BRIEF_DOC_TYPE, head_status="pending", parent_doc=parent,
            api_base_url=api_base_url(issued_to), raw_token=issue["raw_token"], ref_doc_ids=refs,
            action_scope="edit", first_write=True)
        mention = card_memo_hooks.prepend_memo_section(mention or "", flow_id, node_key=job["node_key"])
        return {"raw_token": issue["raw_token"], "token_id": issue["token_id"], "scratch_dir": issue["scratch_dir"],
                "mention": mention or ""}

    ai_invoke_service.start_run(
        project_id=project_id, module=_module_of(flow_id), group_id=flow_id, doc_ref=doc_id, action_scope="edit",
        mode="single", continuation_target_seq=None, continuation_review_mode=False,
        continuation_instruction_mode=None, continuation_locale=None, issued_to=issued_to,
        api_base_url=api_base_url(issued_to), mention_builder=lambda _raw, _scratch: None,
        provider_id=job["provider_id"], issue_builder=_issue, invocation_origin=origin(job))


BOUND = "brief_writer"


def origin(job: dict) -> dict:
    """The brief writer's ``invocation_origin``: the Graph run, node and attempt it was started for."""
    return {"origin_kind": "non_card",
            BOUND: {"graph_run_id": job["run_id"], "node_key": job["node_key"], "attempt_id": job["attempt_id"]}}


def bound(run: dict) -> Optional[dict]:
    """``{graph_run_id, node_key, attempt_id}`` of an ended brief writer run, else None."""
    found = (run.get("invocation_origin") or {}).get(BOUND)
    return found if isinstance(found, dict) and found.get("attempt_id") and found.get("node_key") else None


def _waiting(flow_id: str, doc_id: Optional[str]) -> Optional[dict]:
    """The test card of the Flow's active run whose case writing stage waits for its brief ``doc_id``, else None."""
    from flowgate.flow.card.settings.stages import assignment as sa  # noqa: PLC0415

    if not doc_id or not repository.available():
        return None
    active = run_reads.active_run(flow_id)
    if active is None:
        return None
    for row in run_reads.node_runs(active["run_id"]):
        # A one-stage card's write-and-run (the result stage, its scenario recorded) waits as well
        if row.get("status") != "open" or row.get("result_doc_id") or not (
                row.get("stage") == sa.INSTRUCTION and not row.get("instruction_doc_id")
                or row.get("stage") == sa.RESULT):
            continue
        node = run_steps.run_node_row(flow_id, active, row["node_key"])
        if not node or fields.card_kind(node.get("node_type"), node.get("doc_type")) != fields.TEST:
            continue
        brief = card_lines.brief_line_state(flow_id, node)["document"]
        if not brief or brief.get("doc_id") != doc_id:
            continue
        attempt_id = run_reads.active_attempt_id(active["run_id"], row["node_key"])
        if not attempt_id or sa.is_legacy_attempt(attempt_id):
            continue
        a = _waiting_stage(attempt_id, row.get("stage"))
        if (a is None or a.get("reused_doc_id") or a.get("intent_exec_id") or a.get("actor") not in (sa.AI, sa.PERSON)
                or a.get("stage_state") not in (sa.ACTIVE, sa.WAITING)):
            continue
        return {"run": active, "row": row, "node": node, "attempt_id": attempt_id, "assignment": a}
    return None


def _waiting_stage(attempt_id: str, stage: Optional[str]) -> Optional[dict]:
    """The attempt's stage assignment that may wait for the brief: the case writing stage (instruction, seq 0), or
    the write-and-run of a one-stage attempt (result, seq 0, its plan without an instruction). None otherwise."""
    from flowgate.flow.card.settings.stages import assignment as sa  # noqa: PLC0415

    if stage == sa.INSTRUCTION:
        return sa.store.read(attempt_id, sa.INSTRUCTION, 0)
    if stage == sa.RESULT and sa.store.read(attempt_id, sa.INSTRUCTION, 0) is None:
        plan = sa.stage_plan(attempt_id)
        if plan is not None and not plan.get("instruction_type"):
            return sa.store.read(attempt_id, sa.RESULT, 0)
    return None


def finish(run: dict) -> bool:
    """``on_run_ended``: True when ``run`` was a test card's brief writer or brief review (handled here)."""
    from flowgate.flow.card.settings.review import stage as review_stage  # noqa: PLC0415

    flow_id = run.get("group_id")
    if run.get("mode") != "single" or run.get("action_scope") not in ("edit", "review"):
        return False
    loop = bool(run.get("document_review_loop"))
    if loop != (run.get("action_scope") == "review"):
        return False
    writer = None if loop else bound(run)
    if not loop and writer is None:
        return False
    try:
        target = _waiting(flow_id, run.get("doc_ref"))
        started_for = writer["attempt_id"] if writer else run_reads.attempt_of_ai_run(run)
    except Exception:  # noqa: BLE001 — not judged: the other run-end stages take it
        _log.warning("brief run end not judged flow=%s run=%s", flow_id, run.get("run_id"), exc_info=True)
        return False
    if target is None:
        return writer is not None               # a brief writer whose case writing stage no longer waits
    key, attempt_id, run_id = target["node"]["node_key"], target["attempt_id"], target["run"]["run_id"]
    if started_for != attempt_id or (writer and (writer["node_key"], writer.get("graph_run_id")) != (key, run_id)):
        _log.info("brief run of another attempt ignored flow=%s node=%s run=%s attempt=%s waiting=%s", flow_id, key,
                  run.get("run_id"), started_for, attempt_id)
        return True
    issuer = run.get("issued_to") or ""
    if loop:
        from flowgate.flow.card.settings.wait import question_loop as question_loop_wait  # noqa: PLC0415

        if question_loop_wait.parked(run):
            return False                        # parked for its questions: its later end comes back here
        _proceed(flow_id, key, attempt_id, issuer)
        return True
    node = target["node"]
    if not review_stage.ended_cleanly(run) or not card_lines.brief_line_state(flow_id, node)["body"]:
        _log.info("brief writer failed flow=%s node=%s run=%s: %s/%s", flow_id, key, run.get("run_id"),
                  run.get("end_reason"), run.get("stop_code") or "no brief written")
        _fail(flow_id, run_id, key, attempt_id, "invoke_failed")
        return True
    if _review(flow_id, run_id, node, run["doc_ref"], issuer, attempt_id):
        return True
    _proceed(flow_id, key, attempt_id, issuer)
    return True


def _review(flow_id: str, run_id: str, node: dict, doc_id: str, issuer: str, attempt_id: str) -> bool:
    """Start the brief's review loop when ``instruction_review_count`` asks for one (as stored: no max repeat count is
    applied to it again); True when it started."""
    key = node["node_key"]
    stored = repository.values(flow_id, key)
    count = stored.get("instruction_review_count")
    if (not isinstance(count, int) or isinstance(count, bool) or count == 0
            or count not in flow_access.stored_repeat_choices()):
        return False
    project_id = run_reads.project_of(flow_id)
    reviewer = stored.get("instruction_review_ai") or auto_approval.default_reviewer(project_id)
    reworker = fields.brief_writer(stored)
    if not reviewer or not reworker:
        _log.warning("brief review missing provider flow=%s node=%s", flow_id, key)
        return False
    if not run_reads.attempt_owns(run_id, key, attempt_id, "brief_review_start"):
        return True
    loop = fields.review_loop({**stored, "review_count": count}, reviewer=reviewer, reworker=reworker)
    criteria = loop["review_criteria"]
    started = auto_approval.start_review_loop(project_id, flow_id, doc_id, issuer, loop,
                                              lambda last: fields.review_basis_note(criteria, last), key,
                                              attempt_id=attempt_id)
    return started is not None


def _proceed(flow_id: str, key: str, attempt_id: str, issuer: str) -> None:
    """The brief is over: the waiting case writing stage acts now (``act_instruction_stage``)."""
    from flowgate.flow.card.settings.stages import assignment as sa  # noqa: PLC0415
    from flowgate.flow.graph.engine.run.apply import load_context  # noqa: PLC0415

    jobs: list = []

    def body() -> None:
        brief = None
        active = run_reads.active_run(flow_id)
        if active is None or run_reads.active_attempt_id(active["run_id"], key) != attempt_id:
            return
        node = run_steps.run_node_row(flow_id, active, key)
        if node is not None:
            brief = card_lines.brief_line_state(flow_id, node)["document"]
        target = _waiting(flow_id, (brief or {}).get("doc_id"))
        if target is None or target["node"]["node_key"] != key or target["attempt_id"] != attempt_id:
            return
        run_id = active["run_id"]
        if not run_reads.attempt_owns(run_id, key, attempt_id, "brief_proceed"):
            return
        ctx = load_context(active, run_reads.project_of(flow_id), issuer or None, jobs)
        node = (getattr(ctx, "node_rows", None) or {}).get(key) or target["node"]
        plan = sa.stage_plan(attempt_id) or sa.stage_plan_of(fields.TEST, node, {})
        a, token = target["assignment"], {"token_id": run_steps.live_dispatch_token(run_id, key)}
        if a["stage"] == sa.RESULT:         # A one-stage card's write-and-run, on its recorded scenario
            error = sa.act_result_stage(ctx, node, a, sa.issued_to_of(node, active, issuer),
                                        target["row"].get("instruction_doc_id"), plan, token)
        else:
            found = sa.instruction_line_document(flow_id, node, plan)
            error = sa.act_instruction_stage(ctx, node, a, sa.issued_to_of(node, active, issuer), token, found, plan)
        if error:
            run_steps.set_dispatch_error(run_id, key, error)

    with_flow_guard(flow_id, body)
    for job in jobs:
        job()
    run_reads.settle_graph_run(flow_id)


def _fail(flow_id: str, run_id: str, key: str, attempt_id: str, cause: str) -> None:
    """The brief writer did not write the brief: the waiting case writing stage fails (``ai_unavailable:<cause>``)."""
    from flowgate.flow.card.settings.stages import assignment as sa  # noqa: PLC0415

    def body() -> None:
        if run_reads.active_attempt_id(run_id, key) != attempt_id:
            return
        a = sa.store.read(attempt_id, sa.INSTRUCTION, 0) or _waiting_stage(attempt_id, sa.RESULT)
        if a is None or a.get("intent_exec_id") or a.get("stage_state") not in (sa.ACTIVE, sa.WAITING):
            return
        failed = sa.fail(a, cause)
        run_steps.set_dispatch_error(run_id, key, "ai_unavailable:" + str(failed.get("fail_cause") or cause))

    try:
        with_flow_guard(flow_id, body)
    finally:
        run_reads.settle_graph_run(flow_id)
