"""Graph document decisions, independent of execution/final approval.

GET returns a context to echo unchanged. POST uses a card-wide version and a durable
request key. The Flow guard serializes decisions, document saves, and Graph commands;
all cascaded badges, history, requests and audit rows commit together. the earlier implementation consumes
revision-bound human evidence; the earlier implementation owns recovery before rejection of completed work.
"""
from __future__ import annotations

import hashlib
import json
import re
import uuid

from flowgate.workspace.document.repository import documents as db_documents
from flowgate.flow.workflow.repository import events as db_events
from flowgate.infra.db.connection import now_iso
from flowgate.shared import locale as request_locale
from flowgate.flow.graph.canvas import canvas_events
from flowgate.flow.graph.engine.errors import GraphApiError
from flowgate.flow.graph.canvas.flow_guard import with_flow_guard, with_read_snapshot
from flowgate.infra.events.publisher import FlowEvent
from flowgate.flow.card.completion import gates, outputs, own_effects
from flowgate.flow.card.settings.review.report_baseline import fingerprint
from flowgate.flow.card.documents import decision_context as context, decision_repository as repository
from flowgate.flow.card.settings import repository as settings_store

BODY_KEYS = {"action", "doc_id", "expected_revision", "expected_decision_version", "expected_context", "request_key"}
REJECTION_REASON = "graph_document_rejected"
APPROVED = ("approved", "wf_done")


def parse_body(body):
    errors = []
    if not isinstance(body, dict):
        return [{"field": "body", "reason": "not_an_object"}]
    errors.extend({"field": k, "reason": "unknown_field"} for k in sorted(set(body) - BODY_KEYS))
    if body.get("action") not in ("approve", "reject"):
        errors.append({"field": "action", "reason": "invalid_action"})
    for k in ("expected_revision", "expected_decision_version"):
        if type(body.get(k)) is not int or body[k] < 0:
            errors.append({"field": k, "reason": "required_version"})
    if not isinstance(body.get("doc_id"), str) or not body["doc_id"].strip():
        errors.append({"field": "doc_id", "reason": "required"})
    if not isinstance(body.get("expected_context"), dict):
        errors.append({"field": "expected_context", "reason": "required"})
    if not isinstance(body.get("request_key"), str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", body["request_key"]):
        errors.append({"field": "request_key", "reason": "invalid_key"})
    return errors


def _view(group, node_key, user_id):
    flow_id = group["group_id"]
    node, row, ctx, docs = context.current(flow_id, node_key)
    lock = None
    try:
        context.require_editable(flow_id, node_key, docs)
    except GraphApiError as exc:
        lock = {"code": exc.code, "params": exc.params}
    shown = {}
    for slot, doc in docs.items():
        mark = ctx["documents"][slot]
        shown[slot] = None if not doc else {
            "doc_id": doc["doc_id"], "doc_type": doc.get("type_code"), "revision_no": mark["revision_no"],
            "doc_review_status": doc.get("doc_review_status"),
            **repository.projection(flow_id, node_key, slot, doc,
                                    {k: v for k, v in mark.items() if k != "doc_review_status"}),
        }
    result = {"flow_id": flow_id, "node_key": node_key, "context": ctx,
              "decision_version": repository.version(flow_id, node_key), "documents": shown,
              "lock": lock, "capabilities": {}}
    for slot in docs:
        result["capabilities"][slot] = {}
        for action in ("approve", "reject"):
            try:
                context.authorize(user_id, group, action)
                if lock:
                    raise GraphApiError(409, lock["code"], lock["params"])
                _targets(flow_id, node_key, node, docs, slot, action)
                reason = None
            except GraphApiError as exc:
                reason = {"code": exc.code, "params": exc.params}
            result["capabilities"][slot][action] = {"allowed": reason is None, "reason": reason}
    return result


def read(group, node_key, user_id):
    return with_read_snapshot(lambda: _view(group, node_key, user_id))


def _targets(flow_id, node_key, node, docs, slot, action, *, recovering=False):
    doc = docs.get(slot)
    if not doc:
        context.refuse("document_slot_missing", slot=slot)
    from flowgate.flow.card.documents.slots import preparation_slot
    preparation = preparation_slot(node.get("node_type"), node.get("doc_type"))
    wanted = outputs.instruction_type(flow_id, node)
    # A recovered pending card has no stage until the next command. That is not
    # the legacy one-stage contract and must not suppress its instruction cascade.
    current_row = context.current(flow_id, node_key)[1]
    pending = current_row is not None and current_row.get('status') == 'pending'
    report_type = str((docs.get('report') or {}).get('type_code') or '').strip().upper()
    separate = bool(wanted) and report_type != wanted and (pending or not outputs._one_stage(
        flow_id, node, (docs.get("report") or {}).get("doc_id"), wanted))
    if slot == "instruction" and not wanted:
        context.refuse("document_slot_not_required", slot=slot)
    targets = [(slot, doc, None)]
    if slot == "report" and action == "approve" and separate:
        instruction = docs.get(preparation)
        if not instruction or instruction.get("type_code") != wanted:
            context.refuse("document_required_output_missing", slot=preparation)
        targets.insert(0, (preparation, instruction, doc["doc_id"]))
    elif slot == "report" and action == "approve" and not wanted:
        scenario = _scenario_of_report(flow_id, node, docs, doc)
        if scenario:
            targets.insert(0, (preparation, scenario, doc["doc_id"]))
    if slot == preparation and action == "reject":
        report = docs.get("report")
        if report and report.get("doc_review_status") in APPROVED:
            targets.append(("report", report, doc["doc_id"]))
    # a person may approve or reject a document an ended attempt
    # left behind (``stale_documents``, e.g. after a Stop). It stays card history for
    # the completion until a person approves it (``card_completion.human._document``);
    # old worker tokens stay fenced. Only the body/test gates and rejection safety apply.
    # a person's ✓ on a test report (TSR) approves it, and the scenario (TS) approved with it, on the body
    # alone; the result's state (FAIL, stale, none, a case result missing, another run) never refuses it.
    test_report = slot == "report" and str(doc.get("type_code") or "").upper() == "TSR"
    for target_slot, target, _cause in targets:
        try:
            gates.require_body(target, request_locale.current_locale())
            if action == "approve" and not test_report:
                gates.require_test_gate(target, request_locale.current_locale())
        except gates.GateRefused as exc:
            if str(exc) == "scenario_no_cases":
                context.refuse("scenario_no_cases", slot=target_slot)
            context.refuse("document_decision_gate_refused", slot=target_slot, detail=str(exc))
    if action == "reject" and not recovering:
        context.require_rejection_safe(flow_id, node_key, docs)
    return targets


def _scenario_of_report(flow_id, node, docs, report):
    """The scenario a one-stage test card's report approval records approved with it — the scenario line's
    TS the report was run from (its ``target_id`` / ``triggered_by``), not approved yet — else None.
    A legacy ``scenario_omitted`` card and any other card have none."""
    from flowgate.flow.card.documents import slots
    if not slots.is_test_card(node.get("node_type"), node.get("doc_type")) \
            or slots.scenario_omitted(settings_store.values(flow_id, node["node_key"])):
        return None
    scenario = docs.get(slots.SCENARIO)
    if (not scenario or scenario.get("type_code") != "TS" or scenario.get("doc_review_status") in APPROVED
            or scenario["doc_id"] not in (report.get("target_id"), report.get("triggered_by"))):
        return None
    return scenario


def _record(group, node_key, slot, doc, action, cascade, user_id, request_id, version, request_key, ctx):
    flow_id = group["group_id"]
    decision_id = "gdd_" + uuid.uuid4().hex
    mark = fingerprint(doc)
    before = doc.get("doc_review_status")
    after = "approved" if action == "approve" else "rejected"
    now = now_iso()
    reason = REJECTION_REASON if action == "reject" else None
    cause = "human_approved" if action == "approve" else "human_rejected"
    data = {"decision_id": decision_id, "request_id": request_id, "group_id": flow_id,
            "node_key": node_key, "slot": slot, "doc_id": doc["doc_id"],
            "revision_no": mark["revision_no"], "document_mark_json": json.dumps(mark),
            "decision_version": version, "action": action, "before_state": before, "after_state": after,
            "actor_kind": "user", "actor_id": user_id, "cause": cause, "reason": reason,
            "request_key": request_key, "cascade_from": cascade, "created_at": now}
    repository.append(data)
    fields = {"doc_review_status": after, "updated_at": now}
    if doc.get("status") == "draft":
        from flowgate.flow.workflow.pipeline.transition_rules import get_doc_rule
        rule = get_doc_rule("draft", "submit")
        if rule:
            fields["status"] = rule.next_state
    if action == "reject":
        history = doc.get("rejection_history") or []
        if isinstance(history, str):
            history = json.loads(history)
        if not isinstance(history, list):
            context.refuse("document_rejection_history_invalid", doc_id=doc["doc_id"])
        fields["rejection_reason"] = reason
        fields["rejection_history"] = json.dumps([*history, {
            "rejection_id": decision_id, "reason": reason, "rejected_at": now, "rejected_by": user_id,
            "source": "graph_document_decision", "decision_id": decision_id, "revision_no": mark["revision_no"],
        }], ensure_ascii=False)
    else:
        fields["rejection_reason"] = None
    if not db_documents.update(doc["doc_id"], fields):
        context.refuse("document_decision_context_changed", doc_id=doc["doc_id"])
    fresh = db_documents.get_by_id(doc["doc_id"])
    if fingerprint(fresh) != mark:
        context.refuse("document_decision_context_changed", doc_id=doc["doc_id"])
    db_events.insert_event(doc["doc_id"], "graph_document_decision", note=json.dumps(data, ensure_ascii=False))
    payload = {"flow_id": flow_id, "node_key": node_key, "doc_id": doc["doc_id"], "slot": slot,
               "doc_review_status": after, "previous_status": before, "revision_no": mark["revision_no"],
               "decision_version": version, "decision_id": decision_id, "request_id": request_id,
               "actor_kind": "user", "actor_id": user_id, "cascade_from": cascade,
               "run_id": ctx["run_id"], "attempt_id": ctx["attempt_id"]}
    canvas_events._queue(FlowEvent(event_type="doc_review_status_changed", payload=payload,
                                  audience="*", project=group.get("project_id"), group_id=flow_id, doc_id=doc["doc_id"]))


def write(group, node_key, slot, body, user_id, *, _recovery=None):
    """All preconditions are re-read under the same durable Flow guard as the write."""
    flow_id = group["group_id"]
    context.authorize(user_id, group, body["action"])
    canonical = json.dumps({"slot": slot, "actor_id": user_id, **body}, sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha256(canonical.encode()).hexdigest()

    def decide(*, validate_only=False, finalizing=None):
        context.authorize(user_id, group, body["action"])
        if not repository.available():
            context.refuse("document_decisions_unavailable")
        receipt = repository.request(flow_id, node_key, body["request_key"])
        if receipt:
            if receipt["request_hash"] != digest:
                context.refuse("document_decision_request_conflict", request_key=body["request_key"])
            result = json.loads(receipt["result_json"])
            return {**result, "replayed": True, "current": _view(group, node_key, user_id)}
        node, row, ctx, docs = context.current(flow_id, node_key)
        context.require_editable(flow_id, node_key, docs, **(
            {"recovery_operation": _recovery['operation_id']} if _recovery else {}))
        doc = docs.get(slot)
        if not doc or doc["doc_id"] != body["doc_id"]:
            context.refuse("document_slot_mismatch", slot=slot)
        compared = ctx
        if finalizing == doc["doc_id"]:
            # The strong TR2 finalize has just CASed this badge in this same guard.
            # Every other field, fingerprint, slot and card version must still match.
            compared = {**ctx, "documents": {**ctx["documents"], slot: {
                **ctx["documents"][slot],
                "doc_review_status": body["expected_context"]["documents"][slot]["doc_review_status"]}}}
        if body["expected_revision"] != int(doc.get("revision_no") or 0) or body["expected_context"] != compared \
                or body["expected_decision_version"] != repository.version(flow_id, node_key):
            context.refuse("document_decision_context_changed", current=_view(group, node_key, user_id))
        targets = _targets(flow_id, node_key, node, docs, slot, body["action"], recovering=bool(_recovery))
        if validate_only:
            return targets
        if finalizing:
            targets = [(s, {**d, "doc_review_status": body["expected_context"]["documents"][s]["doc_review_status"]}
                        if d["doc_id"] == finalizing else d, cascade) for s, d, cascade in targets]
        version = repository.version(flow_id, node_key) + 1
        request_id = "gdr_" + uuid.uuid4().hex

        def persist():
            repository.insert_request({"request_id": request_id, "group_id": flow_id, "node_key": node_key,
                "request_key": body["request_key"], "request_hash": digest, "decision_version": version,
                "actor_id": user_id, "context_json": json.dumps(ctx), "result_json": "{}", "created_at": now_iso()})
            for target_slot, target, cascade in targets:
                context.authorize(user_id, group, body["action"])
                _record(group, node_key, target_slot, target, body["action"], cascade,
                        user_id, request_id, version, body["request_key"], ctx)
            result = {**_view(group, node_key, user_id), "request_id": request_id, "replayed": False,
                      "changed_slots": [s for s, _d, _c in targets]}
            repository.finish_request(request_id, result)
            canvas_events.publish_canvas_changed(project_id=group.get("project_id"), flow_id=flow_id,
                reason="documents", actor_user_id=user_id, origin_client_id=None, node_keys=[node_key])
            return result

        # A scenario recorded with its one-stage report (no instruction used) was run already: no admission
        # nor is one a person's ✓ on its test report (TSR) approves with it (two-stage card): the report is
        # that run's outcome, so the scenario is judged on its body alone, as in ``_targets`` — no test run is admitted
        # and no automated test file is asked for (``ts_automation_assets``).
        test_report = slot == "report" and str(doc.get("type_code") or "").upper() == "TSR"
        ts = next((d for _s, d, c in targets if d.get("type_code") == "TS"
                   and (c is None or (not test_report and outputs.instruction_type(flow_id, node)))), None)
        if body["action"] == "approve" and ts:
            try:
                result = own_effects.run(ts, flow_id=flow_id, issuer=user_id, permissions=context.permissions(user_id),
                                         revision=int(ts.get("revision_no") or 0), write=persist)
                # Admission may bind a newly created TSR to the card. Return and replay
                # the state after that effect, still inside the same transaction.
                result = {**result, **_view(group, node_key, user_id)}
                repository.finish_request(request_id, result)
                return result
            except (own_effects.EffectRefused, own_effects.EffectRevisionMoved) as exc:
                context.refuse("document_decision_effect_refused", detail=str(exc))
        return persist()

    if _recovery:
        # Only the journal executor calls this, inside its final DB transaction.
        from flowgate.flow.graph.canvas.flow_guard import held_guard
        assert held_guard() == ("flow", flow_id)
        return decide()
    if body['action'] == 'reject':
        # a TR2 waiting for its approval is not rejected into a new proposal round
        # (no TR2 can be saved any more). An approved TR2's rejection is a Time Machine
        # rewind of its applied change and stays with document_rejection below.
        from flowgate.delivery.report.tr2 import retirement
        if retirement.is_retired():
            pending = with_flow_guard(flow_id, lambda: decide(validate_only=True))
            if isinstance(pending, list) and any(
                    d.get("type_code") == retirement.RETIRED_REPORT_TYPE
                    and d.get("doc_review_status") not in ("approved", "wf_done")
                    for _s, d, _c in pending):
                context.refuse("document_decision_effect_refused", detail=f"{retirement.RETIRED_CODE}: review")
        from flowgate.flow.graph.time_machine import document_rejection
        recovered = document_rejection.execute(group, node_key, slot, body, user_id,
                                               lambda: decide(validate_only=True), digest)
        if recovered is not None:
            return recovered

    # TR2 source work owns its source lock outside every DB transaction. The final
    # decision/cascade/receipt joins its guarded strong finalize, or all roll back.
    targets = with_flow_guard(flow_id, lambda: decide(validate_only=True))
    tr2 = next((d for _s, d, _c in targets if d.get("type_code") == "TR2"), None) if isinstance(targets, list) else None
    if body["action"] == "approve" and tr2 and not own_effects._tr2_succeeded(tr2["doc_id"], int(tr2.get("revision_no") or 0)):
        from flowgate.delivery.report.tr2 import (
            approval_service as tr2_approval_service,
            service as tr2_service,
        )
        from flowgate.flow.graph.canvas.flow_guard import held_guard
        from flowgate.workspace.document.core.mutation_policy import system_principal
        saved = {}

        def check():
            return decide(validate_only=True) if held_guard() == ("flow", flow_id) else with_flow_guard(
                flow_id, lambda: decide(validate_only=True))

        def finalized(_doc):
            saved["result"] = decide(finalizing=tr2["doc_id"])

        try:
            tr2_approval_service.approve(doc_id=tr2["doc_id"], actor_user_id=user_id,
                user_permissions=context.permissions(user_id),
                mutation_principal=system_principal(user_id=user_id, group_id=flow_id),
                expected_revision=int(tr2.get("revision_no") or 0), request_key="graph:" + digest[:48],
                locale=request_locale.current_locale(),
                completion_hook=finalized, decision_check=check,
                finalize_guard=lambda fn: with_flow_guard(flow_id, fn))
        except tr2_service.Tr2ValidationError as exc:
            context.refuse("document_decision_effect_refused", detail=str(exc))
        result = saved.get("result") or with_flow_guard(flow_id, decide)
    else:
        result = with_flow_guard(flow_id, decide)
    if body["action"] == "approve":
        from flowgate.flow.card.completion import human
        human.refresh(flow_id)
        if not (isinstance(result, dict) and result.get("replayed")):
            # A report written by an attempt the user stopped has no result merge left;
            # commit its kept changes now, outside the Flow guard (git takes the group lock).
            from flowgate.delivery.report.commit import commit as tr_commit
            tr_commit_result = tr_commit.on_graph_report_approved(flow_id, body["doc_id"])
            if tr_commit_result is not None:
                # The decision's own canvas event went out before this commit existed; the card's
                # reflection line reads again on this one.
                canvas_events.publish_canvas_changed(project_id=group.get("project_id"), flow_id=flow_id,
                    reason="documents", actor_user_id=user_id, origin_client_id=None, node_keys=[node_key])
                if isinstance(result, dict):
                    result = {**result, "tr_commit": tr_commit_result}
    return result
