"""consume human decisions before dispatch and through normal Graph completion.

No pending node is completed here: only the frontier opens it. Reads can repair a lost
post-commit job for open/review nodes. Decisions, reviews and assignments stay immutable;
the completion's decision_id is the explicit override of earlier review waits.
"""
from __future__ import annotations

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store
from flowgate.shared import locale as request_locale
from flowgate.flow.graph.model.frontier import RunEvent, resolve
from flowgate.flow.graph.model.run_policies import policies_of
from flowgate.flow.graph.engine.run import apply as run_apply, result_binder, service as run_service
from flowgate.flow.graph.engine.errors import GraphApiError
from flowgate.flow.graph.store import run_store
from flowgate.flow.card.documents import decision_context, decision_repository, lines, slots
from flowgate.flow.card.completion import completion, gates, run_records as legacy, outputs, own_effects, repository

_decision = tables.graph_document_decisions.c


def _document(flow_id, node, slot):
    if slot == slots.INSTRUCTION:
        slot = slots.preparation_slot(node.get("node_type"), node.get("doc_type"))
    line = lines.line_document(flow_id, node['node_key'], slot, node.get('node_type'), node.get('doc_type')) or {}
    doc = line.get('document')
    if not doc or doc.get('group_id') != flow_id or not lines.legacy.is_alive(doc, flow_id):
        return None
    # A document an ended attempt left behind is history, unless a person approved
    # this exact revision/body afterwards: that human decision
    # is the evidence, the same as outputs.card_lines_of treats an approved line.
    if doc['doc_id'] in legacy.stale_documents(flow_id, node['node_key']) \
            and not decision_repository.valid_approval(flow_id, node['node_key'], slot, doc):
        return None
    return doc


def instruction_approval(flow_id, node, doc_id):
    doc = _document(flow_id, node, slots.INSTRUCTION)
    if not doc or doc['doc_id'] != doc_id:
        return None
    approval = decision_repository.valid_approval(flow_id, node['node_key'],
        slots.preparation_slot(node.get("node_type"), node.get("doc_type")), doc)
    from flowgate.flow.graph.time_machine import rejection_store
    carry = rejection_store.carried(flow_id, node['node_key'], doc)
    if approval or carry:
        gates.require_gates(doc, request_locale.current_locale())
    return approval or ({'cause': 'preserved_instruction'} if carry else None)


def _scenario_is_result(flow_id, node):
    """A one-stage test card's scenario is its result (``slots.card_slots``: no TSR is made), so a person's approval
    of it is the card's human-approved result -- only once the node's run has a result (in review, or done). A
    two-stage card's scenario is its instruction (``outputs.instruction_type`` names it), and a scenario approved
    before the node ran is no result."""
    if not slots.is_test_card(node.get('node_type'), node.get('doc_type')) or outputs.instruction_type(flow_id, node):
        return False
    run = legacy.active_run(flow_id)
    row = legacy.node_run(run['run_id'], node['node_key']) if run else None
    return bool(row and row.get('status') in ('review', 'done'))


def evidence(flow_id, node):
    """Required live outputs with a human-approved result, or None. No raw badge shortcut."""
    if not node or node.get('node_type') in ('gate', 'exec') or node.get('doc_type') in ('R', 'B'):
        return None
    preparation = slots.preparation_slot(node.get("node_type"), node.get("doc_type"))
    result_slots = [s.slot for s in slots.approval_slots(node.get('node_type'), node.get('doc_type'))
                    if s.slot != preparation]
    scenario_result = not result_slots and _scenario_is_result(flow_id, node)
    if scenario_result:
        result_slots = [preparation]
    for slot in result_slots:
        doc = _document(flow_id, node, slot)
        decision = decision_repository.valid_approval(flow_id, node['node_key'], slot, doc)
        if not decision or (scenario_result and decision.get('actor_kind') != 'user'):
            continue
        # a test report (TSR) or a one-stage test card's scenario (TS) a person approved is judged on its body
        # alone, and so is the instruction approved with it; its result's state (FAIL, stale, none) never holds
        # the card back.
        check = gates.require_body if scenario_result or str(doc.get('type_code') or '').upper() == 'TSR' \
            else gates.require_gates
        try:
            check(doc)
            wanted = outputs.instruction_type(flow_id, node)
            instruction = _document(flow_id, node, slots.INSTRUCTION) if wanted else None
            # A new attempt has no stage yet; do not mistake that for a legacy one-stage card.
            if wanted and str(doc.get('type_code') or '').upper() != wanted:
                if not instruction or instruction.get('type_code') != wanted:
                    return None
                check(instruction)
                projection = decision_repository.projection(flow_id, node['node_key'],
                    slots.preparation_slot(node.get("node_type"), node.get("doc_type")), instruction)
                if projection.get('doc_review_status', instruction.get('doc_review_status')) not in outputs.APPROVED:
                    return None
            if doc.get('type_code') == 'TR2' and not own_effects._tr2_succeeded(doc['doc_id'], int(doc.get('revision_no') or 0)):
                return None
        except gates.GateRefused:
            return None
        return {'doc': doc, 'decision': decision, 'instruction': instruction}
    return None


def _node(flow_id, run_id, key):
    run = run_store.run_by_id(run_id)
    if not run or run.get('group_id') != flow_id:
        return None
    return run_apply.load_context(run, legacy.project_of(flow_id), None).node_rows.get(key)


def require_evidence(flow_id, run_id, key, doc_id, decision_id, actor_kind, actor_id):
    found = evidence(flow_id, _node(flow_id, run_id, key))
    if not get_store().table_exists('graph_card_completion_decisions'):
        raise completion.CompletionRefused('human_completion_store_missing')
    if (not found or found['doc']['doc_id'] != doc_id or found['decision']['decision_id'] != decision_id
            or actor_kind != 'user' or not actor_id or found['decision']['actor_id'] != actor_id):
        raise completion.CompletionRefused('human_decision_invalid')


def record_valid(rec):
    found = evidence(rec['group_id'], _node(rec['group_id'], rec['run_id'], rec['node_key']))
    if not found or found['doc']['doc_id'] != rec['result_doc_id'] or not rec.get('decision_id'):
        return False
    original = get_store()._fetch_one(
        sa.select(tables.graph_document_decisions).where(_decision.decision_id == rec['decision_id']))
    latest = decision_repository.latest(rec['group_id'], rec['node_key'], original['slot']) if original else None
    # Reaffirming unchanged output with a new request keeps the original completion.
    # A changed body/event or the earlier implementation's revoked completion cannot inherit that evidence.
    return bool(original and latest and original['document_mark_json'] == latest['document_mark_json']
                and original['action'] == 'approve' and original['doc_id'] == rec['result_doc_id'])


def result_approved(flow_id, run_id, key, doc_id):
    found = evidence(flow_id, _node(flow_id, run_id, key))
    return bool(found and found['doc']['doc_id'] == doc_id)


def _editable(ctx, key, found):
    docs = {'report': found['doc'], 'instruction': found['instruction']}
    try:
        decision_context.require_editable(ctx.flow_id, key, docs)
    except GraphApiError:
        return False
    return True


def before_dispatch(ctx, key):
    found = evidence(ctx.flow_id, ctx.node_rows.get(key))
    if not found or not _editable(ctx, key, found):
        return False
    # The opening is still pending inside apply_decision. It is bound after that
    # opening commits; the durable decisions let a run read repair a lost job.
    ctx.jobs.append(lambda: refresh(ctx.flow_id))
    return True


def _can_continue(ctx):
    from flowgate.flow.graph.run import command
    if ctx.command_pending:
        return False
    if ctx.run.get('status') == 'running':
        return True
    return command.approval_wakes(ctx) and command._waiting_command(ctx, human=True)


def _partial(ctx, row):
    if row.get('status') != 'open' or row.get('stage') != 'instruction' or not _can_continue(ctx):
        return None
    node = ctx.node_rows.get(row['node_key'])
    doc = _document(ctx.flow_id, node, slots.INSTRUCTION) if node else None
    if doc and instruction_approval(ctx.flow_id, node, doc['doc_id']):
        return doc
    return None


def due(ctx, key):
    row = legacy.node_run(ctx.run_id, key)
    if not row or row['status'] not in ('open', 'review') or ctx.run.get('status') == 'stopping':
        return False
    found = evidence(ctx.flow_id, ctx.node_rows.get(key))
    if found and _editable(ctx, key, found):
        if row.get('result_doc_id') not in (None, found['doc']['doc_id']):
            return False
        rec = repository.live(ctx.run_id, key, legacy.active_attempt_id(ctx.run_id, key), found['doc']['doc_id'])
        return (rec is None or row['status'] == 'open'
                or (rec.get('cause') == completion.HUMAN_APPROVED and not record_valid(rec)))
    return _partial(ctx, row) is not None


def _take_server_report(ctx, node, key, doc, attempt):
    """Register the server's test report with the node token when this attempt has not taken it.

    A person can record the results and approve the report while the attempt's own writer never
    finished. The result commit accepts only a document its attempt registered, so the report is
    taken here as a written result is. Reports an author wrote keep their author's attempt.
    """
    if not attempt or str(doc.get('type_code') or '').upper() != 'TSR':
        return
    owner = run_store.registered_document_attempt(ctx.flow_id, doc['doc_id'])
    if owner and owner.get('attempt_id') == attempt:
        return
    from flowgate.flow.card.settings.stages import assignment
    issued_to = assignment.issued_to_of(node, ctx.run)
    token_id = assignment.run_steps.live_dispatch_token(ctx.run_id, key)
    if token_id is None:
        fresh = assignment.run_steps.issue_node_token(
            ctx.flow_id, ctx.project_id, assignment.run_steps.root_doc_id(ctx), issued_to, None, run_id=ctx.run_id,
            node=node, stage=assignment.RESULT)
        if fresh is None:
            return
        assignment.run_steps.map_token(fresh['token_id'], ctx.run_id, key)
        token_id = fresh['token_id']
    assignment.run_steps.register_result(doc['doc_id'], token_id, issued_to)


def reconcile(ctx, key):
    if evidence(ctx.flow_id, ctx.node_rows.get(key)):
        ctx.human_approval = True
    if not due(ctx, key):
        return
    row = legacy.node_run(ctx.run_id, key)
    node = ctx.node_rows[key]
    found = evidence(ctx.flow_id, node)
    from flowgate.flow.card.settings.stages import assignment
    attempt = legacy.active_attempt_id(ctx.run_id, key)
    if not found:
        doc = _partial(ctx, row)
        if not doc:
            return
        decision_context.require_editable(ctx.flow_id, key, {'instruction': doc})
        from flowgate.flow.graph.run import command
        if ctx.run['status'] == 'idle':
            command.wake_approval(ctx)
        # Existing assignments/reviews remain history; the current human decision
        # is the override. No instruction author or AI verdict is rewritten.
        assignment.result_stage_start(ctx, node, row, doc['doc_id'], attempt)
        return
    doc, decision = found['doc'], found['decision']
    if row['status'] == 'open':
        _take_server_report(ctx, node, key, doc, attempt)
        assignment.run_steps.set_stage(ctx.run_id, key, assignment.RESULT,
                                       found['instruction']['doc_id'] if found['instruction'] else None)
        state = run_apply.read_run_state(ctx)
        change = resolve(ctx.revision, state, RunEvent('result_submitted', key, doc_id=doc['doc_id']),
                         policies_of(run_store.policy_entries(ctx.run_id)))
        if change.ignored:
            return
        run_apply.apply_decision(ctx, change, settle=False)
    completion.record(ctx.flow_id, ctx.run_id, key, attempt, doc['doc_id'],
                      cause=completion.HUMAN_APPROVED, actor_kind='user', actor_id=decision['actor_id'],
                      requested_by=completion.requested_by_of(ctx.run), revision_no=int(doc.get('revision_no') or 0),
                      decision_id=decision['decision_id'])


def refresh(flow_id):
    """After commit and on replay: repair from durable state, never create a run/command."""
    project_id = legacy.project_of(flow_id)
    result_binder.reconcile_if_needed(flow_id, project_id)
    run_service.settle_if_needed(flow_id, project_id)
