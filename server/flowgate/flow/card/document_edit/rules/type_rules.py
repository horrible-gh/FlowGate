"""L#1 §2.8: pure type builders; no revision, file, event or notification writes."""
import json
from pathlib import Path
from flowgate.flow.card.document_edit.contracts import Built
from flowgate.flow.card.document_edit.errors import invalid


def _failure(doc, details):
    raise invalid("invalid_content", "content", "invalid_format", doc, validation=details)


def _existing_text(doc):
    """The body an edit of ``doc`` replaces, or None when it cannot be read (no rule is added then)."""
    try:
        from flowgate.delivery.verify.runs import service as test_run_service
        return test_run_service._read_doc_content_or_empty(doc) if doc and doc.get("doc_id") else None
    except Exception:  # noqa: BLE001 — unreadable: judged as a new body
        return None


def card_scenario(doc) -> bool:
    """F134: ``doc`` is a TS bound to the scenario line of a TEST card of its Flow. Such a scenario is saved as a
    specification only (``inbox._spec_ts_submission_failure``); any other TS keeps the legacy revision rule. Lines
    that cannot be read: judged as a document outside a card (no rule is added)."""
    if not doc or doc.get("type_code") != "TS" or not doc.get("doc_id") or not doc.get("group_id"):
        return False
    try:
        from flowgate.flow.card.documents import repository, slots
        return any(r.get("slot") == slots.SCENARIO and r.get("doc_id") == doc["doc_id"]
                   for r in repository.rows(doc["group_id"]))
    except Exception:  # noqa: BLE001 — unreadable: judged as a TS outside a card
        return False


class MarkdownRule:
    def __init__(self, request=None, kind="MARKDOWN"):
        self.request, self.kind = request, kind

    def validate_and_build(self, text, doc, body):
        from flowgate.workspace.document.inbox import routes as inbox
        from flowgate.workspace.project.templates import provision as template_provision
        if not text.strip():
            _failure(doc, {"reason": "empty"})
        locale = getattr(self.request, "locale", "ko")
        if self.kind == "DESIGN":
            result = template_provision.validate_design_document_structure(doc["project_id"], doc["type_code"], locale, text)
            if not result.get("valid"):
                _failure(doc, result)
        # Structured cases/brief edits (L#2 §2.15.1) allow an empty spec so the last case can be
        # deleted and re-added; submission/approval/test-run keep the no_cases rejection.
        structured_edit = getattr(self.request, "structured", None) is not None
        if self.kind == "TS" and not structured_edit:
            result = inbox._spec_ts_submission_failure(text, _existing_text(doc), card_scenario=card_scenario(doc))
            if result is not None:
                _failure(doc, json.loads(result.body))
        try:
            meta = json.loads(doc.get("meta") or "{}")
        except (ValueError, TypeError):
            meta = {}
        if not isinstance(meta, dict):
            meta = {}
        meta.pop("content_sha256", None)
        meta.pop("content_sha256_norm", None)
        meta.update(inbox._content_fingerprints(text))
        meta.pop("tr_scope", None)
        if doc["type_code"] in inbox.tool_registry.MUTATING_STEP_TYPES:
            from flowgate.delivery.report.commit import scope as tr_scope_service
            token = self.request.origin.token if self.request is not None else None
            result = tr_scope_service.evaluate(
                project_id=doc["project_id"], group_id=doc.get("group_id"), body=text, locale=locale,
                prior_declared=inbox._prior_tr_declared(doc.get("group_id"), exclude_doc_id=doc["doc_id"]),
                attempt_scope=tr_scope_service.resolve_attempt_scope(token, doc["project_id"], doc.get("group_id")) if token else None)
            if result.get("verdict") == tr_scope_service.VERDICT_REJECT:
                _failure(doc, result)
            if result.get("verdict") != tr_scope_service.VERDICT_SKIPPED:
                meta["tr_scope"] = inbox._tr_scope_meta(result)
        extras = getattr(self.request, "transport_extras", {})
        reason = extras.get("encoding", {}).get("force_encoding_reason")
        if reason:
            meta["force_encoding_reason"] = reason
        return Built(text.encode("utf-8"), row_updates={"meta": json.dumps(meta) if meta else None})


class WorkPlanRule:
    def __init__(self, request=None):
        self.request = request

    def validate_and_build(self, text, doc, body):
        from flowgate.flow.workplan.plan import service as wp, apply
        from flowgate.flow.workplan.plan import attachment as attachments
        from flowgate.flow.card.document_edit.write.contacts import work_plan_refresh
        try:
            raw, previous = json.loads(text), json.loads(body.text)
            if not isinstance(raw, dict) or not isinstance(previous, dict):
                _failure(doc, {"reason": "not_an_object"})
            # Current plan comes only from the protected byte read, never load_previous_body().
            plan = wp.validate(wp.assign_card_ids(raw, previous, project_id=doc["project_id"], action="save"),
                               project_id=doc["project_id"], doc_id=doc["doc_id"], action="save",
                               allow_pre_instruction_attachments=False)
            errors = apply.instruction_mode_lock_errors(doc, previous, plan)
            if errors:
                raise wp.WorkPlanValidationError(errors, action="save")
            plan = wp.instruction_mode_defaults(previous, plan)
        except wp.WorkPlanValidationError as exc:
            _failure(doc, {"errors": exc.errors})
        except (ValueError, TypeError) as exc:
            _failure(doc, {"reason": "invalid_json"})
        locale = wp.resolve_title_locale(doc.get("meta"), current_title=doc.get("title"))
        title = wp.derived_title(plan, locale)
        meta = wp.metadata_with_title_locale(doc.get("meta"), locale)
        actor = self.request.actor.user_id if self.request is not None else doc.get("owner_id")
        return Built(wp.dumps(plan).encode("utf-8"), row_updates={"title": title, "meta": json.dumps(meta, ensure_ascii=False)},
                     body_saved_source="work_plan_save",
                     type_tasks=[lambda: work_plan_refresh(doc, actor), lambda: attachments.cleanup_unreferenced(doc, plan)],
                     result={"body": plan, "title": title})


class Tr2Rule:
    def validate_and_build(self, text, doc, body):
        from flowgate.delivery.report.tr2 import service as tr2
        from flowgate.flow.card.document_edit.rules.tr2_rules import build
        try:
            return build(text, doc)
        except tr2.Tr2ValidationError as exc:
            _failure(doc, {"code": exc.code, **exc.details})


def _base_rule_for(doc, request=None):
    from flowgate.workspace.project.templates import provision as template_provision
    code = doc.get("type_code")
    if code == "TSR":
        from flowgate.flow.card.document_edit.errors import GraphApiError
        raise GraphApiError(409, "report_server_generated", {
            "doc_id": doc["doc_id"], "scenario_doc_id": doc.get("target_id") or doc.get("triggered_by"),
            "next_action": "record_case_results_and_use_server_report", "question_required": False})
    if code == "CH":
        return None
    if code == "WP":
        return WorkPlanRule(request)
    if code == "TR2":
        return Tr2Rule()
    if code == "TS":
        return MarkdownRule(request, "TS")
    if template_provision.is_design_type(code):
        return MarkdownRule(request, "DESIGN")
    if Path(doc.get("file_path") or "").suffix.lower() == ".md":
        return MarkdownRule(request)
    return None


def rule_for(doc, request=None):
    rule = _base_rule_for(doc, request)
    if rule is not None and request is not None and request.origin.kind == "agent" and "submission" in request.transport_extras:
        from flowgate.flow.card.document_edit.agent.rules import AgentRule
        return AgentRule(request, rule)
    return rule
