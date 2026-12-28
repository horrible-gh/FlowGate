"""The AI start of a Graph document node (``start_ai_invoke``, the design).

A post-commit job: the guard that opened the node has committed and released. The
node is started once, single mode, through the existing AI invoke service — called, never
changed — exactly as a v0.1 next step is (``action_scope="new"``, ``doc_ref`` = the Flow's root
document, the mention of ``mention_service.build_mention_from_token_rec`` for the node's
document type).

- The AI invoke service mints the run's own token through ``issue_builder`` so the token carries
  the AI run id (its group lease admits only that token). The node executor's token stays valid
  for a person; the AI token is recorded with ``map_token`` in a new guard before the
  worker can submit (the earlier implementation "map_token the returned token_id after commit
  in a new guard scope"). The result binder accepts either token, first result only.
- Any refusal (no root document to work from, no provider, a group AI run already in progress,
  the node no longer open) raises; ``node_dispatch.start_ai`` then records ``ai_invoke_failed``.
- the card's run settings ride the job (``node_dispatch``): its time limit is
  the run's budget (``continuation_step_timeout_sec``, honoured by a single run since the earlier implementation) and
  its restarts are the no-output retries on the same AI (``node_restart_max_attempts``). ``None`` keeps
  the engine's own single-run default (the per-document budget, no restart). The mention asks for the
  job's ``result_doc_type``: the node's own type, or the card's report when its instruction is omitted
  (the result binder binds that same type, asking the card as the dispatch did).
- The card's review (review AI / count / basis) and what follows it (the approval) are not part of this
  start: they begin when this run has ended and released the group lease (``ai_run_end_hooks``).
- the same start serves both stages of an AI card with its instruction used
  (``node_dispatch``). The instruction stage asks for the card's instruction type; when the card's
  instruction line already has its (empty) document the AI writes into it — ``action_scope`` edit on that
  document, the shape of the v0.1 edit AI invoke, so no new document is made — with the Flow's root
  attached as a reference. The result stage asks for the node's result as before, with the instruction
  attached as a reference document (``ref_doc_ids``: the mention's reference section, as v0.1 hands a next
  step its instruction). The run's token is mapped with the stage it was started for (``map_token``'s ``stage``):
  what the instruction AI registers with it is never the node's result, however late its registration lands.
- the card's memos turned on for AI reading open the mention of both stages (and of every
  reissue of the run's token) as one "User memos" section (``card_memo_hooks``); none, or no handler: unchanged.
- the earlier change T-B1e: before the memos, every document the run hands over (its start, target and reference
  documents and the card's line documents) is checked for a readable body (``ai_start_precheck``): an unreadable one
  puts the "unreadable documents" section between the memos and the mention; all readable: unchanged.
- a person may register the node's result with its dispatch token (the card line write) once
  the AI start holds the group lease but before its token is mapped. The mapping guard then finds that result
  registered (its consume is committed before the Graph is told) and refuses the start, as for a node no longer
  open: the token is revoked and the AI never runs on a node a person already answered. The judgement is the run
  reconciliation's own (``result_binder.next_missing_event``), so it sees what the contact or a reconciliation
  binds next, whoever registered it. The line write refuses in turn once an AI token is mapped while its run
  holds the lease (``node_ai_working``): under the Flow guard, whichever comes first wins.
- the earlier change T-B4d (set 3, the earlier implementation 2.4, the plan, ): the mapping guard maps the token as
  ``ai_start`` and, just before, lets the card's first AI start claim its title opportunity (``node_title_ai``, in its
  own savepoint). Only a start that claimed it gets the title request at the very end of its prompt, after the memos
  ([memos] [unreadable documents] [mention] [title request]): its token is recorded as asking
  (``node_title_hooks.request_title``) and the worker words the request for the provider it actually launches with
  that token (API: the ``register_document`` input, else the inbox body; ``_provider_prompt``) — the job often names
  no provider (the project default chain picks it) and a fallback may change the kind. The mention itself, and any
  other start's prompt, is byte for byte what it was; a failing request wording starts the AI with the mention.
"""
from __future__ import annotations

from typing import Optional

from flowgate.workspace.document.repository import documents as db_documents
from flowgate.flow.graph.store import run_store
from flowgate.ai.invoke import (
    service as ai_invoke_service,
    start_precheck as ai_start_precheck,
)
from flowgate.flow.card.identity import (
    card_memo_hooks,
    node_title_hooks,
)
from flowgate.ai.prompt.mention import (
    service as mention_service,
)
from flowgate.account.identity.tokens import (
    service as token_service,
)

from flowgate.flow.graph.canvas.flow_guard import with_flow_guard


def api_base_url(user_id: Optional[str] = None) -> str:
    """B7: the operator base of a Graph AI start, absolute as an HTTP-started run's is (``token_routes``);
    a relative base made the CLI launch refuse the run before its provider chain
    (``provider_api._resolve_agent_api_base``). The local CLI resolves its agent base downstream.

    the start is a post-commit or recovery job with no request to read the origin
    from. Loopback alone made a remote CLI refuse every Graph start before its Job
    (``remote_api_base_unreachable: api_base_loopback``) while chat on the same Agent worked, because chat hands
    over the person's request origin. ``operator_base.resolve`` answers the configured
    ``FLOWGATE_OPERATOR_API_BASE``, else ``user_id``'s own latest non-loopback request origin, else loopback."""
    from flowgate.account.settings.system.operator_base import resolve                             # noqa: PLC0415

    return resolve(user_id)


class NodeNotStartable(RuntimeError):
    """The node cannot be handed to the AI (the reason is the message)."""


def _module_of(flow_id: str) -> Optional[str]:
    parts = flow_id.split(".")
    return parts[1] if len(parts) > 2 and parts[1] != "none" else None


def _map_if_open(job: dict, token_id: str, ai_run_id: Optional[str] = None) -> bool:
    """Map the AI start's token inside the Flow guard; True when the start claimed the card's title opportunity."""
    def body() -> bool:
        run = run_store.run_by_id(job["run_id"])                   # re-read inside the guard
        row = next((r for r in run_store.node_runs(job["run_id"]) if r["node_key"] == job["node_key"]), None)
        if run is None or run_store.completed(run) or row is None or row["status"] != "open":
            raise NodeNotStartable(f"node {job['node_key']} is no longer open")
        from flowgate.flow.graph.ports import graph_execution_hooks
        graph_execution_hooks.call("validate_write", job)
        if _result_registered(run, job):
            raise NodeNotStartable(f"node {job['node_key']} already has a registered result")
        from flowgate.flow.graph.canvas.node_title_ai import claim_on_ai_start                  # noqa: PLC0415 - 0064 T-B4d, never raises
        requested = claim_on_ai_start(job, token_id, ai_run_id)
        from flowgate.flow.graph.engine.run import result_slot_binding
        result_slot_binding.check_job(job)
        run_store.map_token(token_id, job["run_id"], job["node_key"], job.get("stage"), map_kind=run_store.MAP_AI_START)
        return requested

    return with_flow_guard(job["flow_id"], body)


def _result_registered(run: dict, job: dict) -> bool:
    """Inside the mapping guard: a result of the node is registered but not bound yet (the next event the run
    reconciliation would apply to the node is ``result_submitted``)."""
    from flowgate.flow.graph.engine.run import result_binder                                   # noqa: PLC0415 - the run engine, on use
    from flowgate.flow.graph.engine.run.apply import load_context, read_run_state           # noqa: PLC0415

    ctx = load_context(run, job.get("project_id"), None, [])
    event = result_binder.next_missing_event(ctx, read_run_state(ctx), job["node_key"])
    return event is not None and event.kind == "result_submitted"


def _scenario_rewrite(scope: str, job: dict, parent: Optional[dict]) -> bool:
    """The instruction stage's edit writes into a TS that already holds a body. The stage asked for a write, so
    that body is no written scenario (``instruction_document``: no specification with cases) -- it is rewritten."""
    if scope != "edit" or job.get("stage") != "instruction" or not parent or parent.get("type_code") != "TS":
        return False
    try:
        from flowgate.flow.card.documents import lines as card_lines                # noqa: PLC0415
        return bool(card_lines.has_body(parent))
    except Exception:  # noqa: BLE001 — unreadable: worded as the first write, as before
        return False


def _one_stage_test(job: dict) -> bool:
    """The test execution belongs to an attempt planned without an instruction stage (a test card run without
    ``scenario_pre_approval``): its writer writes or corrects the scenario, then runs it. Unreadable: two-stage wording."""
    try:
        from flowgate.flow.card.settings.stages import assignment as stage_assignment  # noqa: PLC0415
        from flowgate.flow.graph.store import run_store                                  # noqa: PLC0415
        attempt = job.get("graph_attempt_id") or (run_store.active_attempt_id(job["run_id"], job["node_key"])
                                                  if job.get("run_id") else None)
        return stage_assignment.one_stage_test_attempt(attempt)
    except Exception:  # noqa: BLE001
        return False


def _direct_test(job: dict) -> tuple[bool, list]:
    """``(direct, cases)``: the test execution runs the card's own cycle (``test_cycle``) -- its AI writes the scenario
    and runs the cases itself -- and the cases a self-check return names. Unreadable: (False, []) -- as before."""
    try:
        from flowgate.flow.card.settings import test_cycle                          # noqa: PLC0415
        from flowgate.flow.card.settings.stages import assignment as stage_assignment  # noqa: PLC0415
        attempt = job.get("graph_attempt_id") or (run_store.active_attempt_id(job["run_id"], job["node_key"])
                                                  if job.get("run_id") else None)
        if not stage_assignment.direct_test_attempt(attempt):
            return False, []
        return True, test_cycle.self_check_case_ids(job)
    except Exception:  # noqa: BLE001
        return False, []


def _rejected_report(flow_id: str, job: dict) -> Optional[str]:
    """The card's report (TSR) is rejected while its test execution starts -- the attempt was opened to run the
    test again after its review (``report_rerun``, the review AI's automatic one or a person's command; the new attempt
    keeps the card's report). Its doc id, for the mention to tell where the review findings are read; else None.
    Unreadable: None (the mention as before)."""
    try:
        from flowgate.flow.card.documents import lines as card_lines                # noqa: PLC0415
        node = job.get("node") or {}
        line = card_lines.line_document(flow_id, job["node_key"], "report", node.get("node_type"),
                                        node.get("doc_type")) or {}
        doc = line.get("document")
    except Exception:  # noqa: BLE001
        return None
    if doc and doc.get("type_code") == "TSR" and doc.get("doc_review_status") == "rejected":
        return doc["doc_id"]
    return None


def _code_run_of_attempt(ts: dict, job: dict) -> tuple[bool, set]:
    """``(code_ran, recorded case id keys)``: FlowGate has run the scenario's code Cases for this attempt
    (``ts_code_first``), or the scenario has none and this is the request for its Cases left
    (``ts_code_first.CASES_LEFT``), and the Cases the attempt has a result for. Unreadable: (False, set()) -- the
    mention as before."""
    try:
        from flowgate.flow.card.settings import ts_code_first                       # noqa: PLC0415
        attempt = job.get("graph_attempt_id") or (run_store.active_attempt_id(job["run_id"], job["node_key"])
                                                  if job.get("run_id") else None)
        now = ts_code_first.state(ts, attempt)
        if now != ts_code_first.DONE and not (now == ts_code_first.NONE and ts_code_first.cases_left_request(job)):
            return False, set()
        return True, ts_code_first.recorded_case_ids(ts, attempt)
    except Exception:  # noqa: BLE001
        return False, set()


def _start_card_document(flow_id: str) -> Optional[str]:
    """The doc id of the Flow's start card document (requirement R or bug B) -- the one-stage mention tells
    its writer to read it (the requirement its cases are written from). The Flow's bound root (``card_numbers.root_doc``:
    else its first R/B document), followed to the live end of its supersede chain as the run's root is. Not the job's
    ``doc_ref``: a card with a report slot has that bound to its report. Not found or unreadable: None (the mention as
    before)."""
    try:
        from flowgate.flow.card.identity import card_numbers                        # noqa: PLC0415
        from flowgate.workspace.document.core.roots import live as live_roots       # noqa: PLC0415
        root = db_documents.get_by_id(card_numbers.root_doc(flow_id) or "")
        if not live_roots.is_root_type(root):
            return None
        return live_roots.live_end_doc_id(root)
    except Exception:  # noqa: BLE001
        return None


def start_ai_invoke(job: dict) -> dict:
    """Start the node's AI once (``job``: flow, run, node, provider, issued_to, doc_ref, doc_type,
    result_doc_type; ``action_scope`` edit with ``target_doc_id`` to write into that document, and
    ``ref_doc_ids`` for the mention's reference documents). After a join card, the result documents
    of the lines it joined are reference documents too (``graph_execution_hooks`` ``join_documents``)."""
    doc_ref = job.get("doc_ref")
    parent = db_documents.get_by_id(doc_ref) if doc_ref else None
    if parent is None:
        raise NodeNotStartable("the Flow has no root document for the AI to work from")
    project_id, flow_id = job.get("project_id") or "", job["flow_id"]
    test_execution = job.get("stage") == "result" and (job.get("result_doc_type") == "TSR" or job.get("doc_type") == "TS")
    scope = "test_run" if test_execution else "edit" if job.get("action_scope") == "edit" else "new"
    if test_execution:
        from flowgate.flow.card.documents import lines
        line = lines.line_document(flow_id, job["node_key"], "scenario",
                                   job["node"].get("node_type"), job["node"].get("doc_type")) or {}
        parent = line.get("document")
        if not parent or parent.get("type_code") != "TS":
            raise NodeNotStartable("the card's scenario document is gone")
        doc_ref = parent["doc_id"]
    if scope == "edit":
        parent = db_documents.get_by_id(job.get("target_doc_id") or "")
        if parent is None:
            raise NodeNotStartable("the card's instruction document is gone")
        doc_ref = parent["doc_id"]
    # A card right after a join card is also handed the result documents of the lines it joined
    from flowgate.flow.graph.ports import graph_execution_hooks                               # noqa: PLC0415
    try:
        joined = graph_execution_hooks.call("join_documents", job.get("run_id"), job["node_key"]) if job.get("run_id") \
            else None
    except Exception:  # noqa: BLE001 -- references only: the AI start goes on with the ones it had
        joined = None
    ref_doc_ids = [d for d in dict.fromkeys([*(job.get("ref_doc_ids") or []), *(joined or [])])
                   if d and d != doc_ref] or None

    def _issue(ai_run_id: Optional[str] = None) -> dict:
        issue = token_service.issue(
            project=project_id, group_id=flow_id, action_scope=scope, doc_ref=doc_ref,
            issued_to=job["issued_to"], provider_id=job.get("provider_id"), ai_run_id=ai_run_id,
        )
        try:
            title_requested = _map_if_open(job, issue["token_id"], ai_run_id)
        except Exception:
            token_service.revoke(issue["token_id"], reason="graph_node_not_open")
            raise
        mention = None
        if test_execution:
            from flowgate.delivery.verify.runs import service as test_run_service
            # The test execution stage of a card right after a join card is handed the lines' result
            # documents too (only those: its own mention never carried the job's references)
            one_stage = _one_stage_test(job)
            direct, returned_cases = _direct_test(job)
            code_ran, recorded = _code_run_of_attempt(parent, job)
            mention = test_run_service._build_test_run_mention(
                doc=parent, api_base_url=api_base_url(job["issued_to"]), raw_token=issue["raw_token"],
                locale=job.get("locale") or "ko", specification=True,
                ref_doc_ids=[d for d in dict.fromkeys(joined or []) if d and d != doc_ref] or None,
                one_stage=one_stage,
                # A rerun after the report's rejection reads the review findings first
                rejected_report_id=_rejected_report(flow_id, job) if one_stage else None,
                # A one-stage writer reads the requirement (the start card's document) its cases come from
                start_doc_id=_start_card_document(flow_id) if one_stage else None,
                # FlowGate ran the code Cases of this attempt: only the Cases still without a result are handed over
                code_ran=code_ran, recorded_case_ids=recorded,
                # the card's own cycle: write the scenario and run its cases (a self-check return names its cases)
                direct=direct, self_check_case_ids=returned_cases)
        if not test_execution:
            mention = mention_service.build_mention_from_token_rec(
            token_rec={
                "project": project_id, "group_id": flow_id, "scratch_dir": issue["scratch_dir"],
                "token_id": issue["token_id"], "action_scope": scope, "doc_ref": doc_ref,
                "issued_to": job["issued_to"], "ai_run_id": ai_run_id,
            },
            card_locale=job.get("locale"), card_node=job.get("node"),
            head_type=job.get("result_doc_type") or job["doc_type"], head_status="pending", parent_doc=parent,
            api_base_url=api_base_url(job["issued_to"]), raw_token=issue["raw_token"], ref_doc_ids=ref_doc_ids, action_scope=scope,
            # the instruction stage's edit writes the line's empty document for the first time —
            # no revision, no review feedback, and it keeps the document's own header (``first_write``).
            **({"first_write": True} if scope == "edit" and (job.get("stage") == "instruction"
                                                          or job.get("result_first_write")) else {}),
            # A rewind took the card's work out of the source: its rerun does the work again. A write continued
            # after its questions were answered (``result_retry``) is no rerun and keeps the revision text.
            **({"redo": True} if scope == "edit" and job.get("result_redo") and not job.get("result_retry") else {}),
            # A test card's scenario that already has a body (a description, a legacy scenario of an earlier
            # attempt) is rewritten as a specification -- the mention says so instead of "no body yet".
            **({"spec_rewrite": True} if _scenario_rewrite(scope, job, parent) else {}),
        )
        from flowgate.ai.prompt import invoke_mention as invoke_mention_service
        _, task = mention_service.terminal_prompt.split(mention or "")
        compact = bool(task and "mention" in task)
        material_locale = task["locale"] if compact else job.get("locale") or "ko"
        decorated = "" if compact else mention or ""
        stored = job.get("card_settings") or {}
        stage_note = stored.get("instruction_note" if job.get("stage") == "instruction" else "run_note")
        stage_prompt = stored.get("run_pre_instruction") if job.get("stage") == "result" else None
        from flowgate.flow.card.documents import lines as card_lines                # noqa: PLC0415
        brief = card_lines.brief_text(flow_id, {**(job.get("node") or {}), "node_key": job["node_key"]})
        if brief:
            # Into the text the final mention is built from; the mention itself is replaced below.
            decorated = invoke_mention_service.prepend_brief_section(decorated, brief, material_locale)
        messages = [value for value in (stage_note, stage_prompt) if value]
        if messages:
            decorated = invoke_mention_service.prepend_messages_section(decorated, messages, material_locale)
        # the earlier cards approved after their review count ran out, as a section of its own (both stages).
        from flowgate.flow.graph.ports import card_settings_ports                                # noqa: PLC0415
        notice = card_settings_ports.upstream_notice(dict(job, locale=material_locale) if compact else job)
        if notice:
            decorated = (notice + invoke_mention_service.SECTION_SEPARATOR + decorated
                         if decorated or not compact else notice)
        decorated = ai_start_precheck.node_mention(decorated, job, ai_run_id)    # T-B1e: memos go in front of it
        decorated = card_memo_hooks.prepend_memo_section(decorated, flow_id, node_key=job["node_key"])
        mention = mention_service.add_card_materials(task, decorated) if compact else decorated
        if title_requested:                     # T-B4d: worded at the provider boundary, at the very end
            node_title_hooks.request_title(issue["raw_token"], job.get("locale"))
        return {"raw_token": issue["raw_token"], "token_id": issue["token_id"],
                "scratch_dir": issue["scratch_dir"], "mention": mention or ""}

    return ai_invoke_service.start_run(
        project_id=project_id, module=_module_of(flow_id), group_id=flow_id, doc_ref=doc_ref,
        action_scope=scope, mode="single", continuation_target_seq=None, continuation_review_mode=False,
        continuation_instruction_mode=None, continuation_locale=None, issued_to=job["issued_to"],
        api_base_url=api_base_url(job["issued_to"]), mention_builder=lambda _raw, _scratch: None,
        provider_id=job.get("provider_id"), issue_builder=_issue,
        continuation_step_timeout_sec=job.get("step_timeout_sec"),
        node_restart_max_attempts=job.get("restart_max"),
        graph_exec_id=job.get("graph_exec_id"),
        graph_attempt_id=job.get("graph_attempt_id"),
        **({"invocation_origin": job["invocation_origin"]} if job.get("invocation_origin") else {}),
    )
