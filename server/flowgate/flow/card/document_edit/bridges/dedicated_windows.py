"""TR2 window adapters. HTTP shapes stay owned by their existing transports."""
from fastapi.responses import JSONResponse
from flowgate.workspace.document.repository import documents
from flowgate.delivery.report.tr2 import service as tr2
from flowgate.flow.graph.ports import graph_source_hooks
from flowgate.flow.card.document_edit.bridges import dedicated as dedicated_bridge
from flowgate.flow.card.document_edit.contracts import Actor, DedicatedRequest, Origin


class ResponseFailure(Exception):
    def __init__(self, response):
        self.response = response


class Tr2Save:
    def __init__(self, build, needs_current):
        self.builder, self.needs_current = build, needs_current

    def precheck(self, doc):
        if not doc or doc.get("type_code") != tr2.TR2_TYPE_CODE:
            raise tr2.Tr2ValidationError("tr2_workflow_conflict", "doc_id")
        # every TR2 create/save/restore lands here; TR2 is read-only now.
        from flowgate.delivery.report.tr2 import retirement
        if retirement.is_retired():
            retirement.refuse("document")

    def invariant_failure(self, affected):
        return tr2.Tr2ValidationError("tr2_history_invariant_error", "revision_no",
                                      {"reason": f"revision CAS matched {affected} rows"})

    def conflict(self, doc):
        return tr2.Tr2ValidationError("tr2_spec_changed", "expected_revision",
            {"current_revision_no": (doc or {}).get("revision_no", 0), "updated_at": (doc or {}).get("updated_at")})

    def build(self, doc, body):
        from flowgate.flow.card.document_edit.rules.tr2_rules import build
        tr2._assert_mutable(doc)
        if self.needs_current and doc["revision_no"]:
            if not tr2._registered_at_canonical(doc, tr2.canonical_relative_path(doc)):
                raise tr2._body_error("tr2_storage_mismatch", doc, "file_path",
                                     "document is registered with a non-canonical file")
            if body.data is None:
                missing = body.state in {"file_path_missing", "file_not_found", "path_unresolved"}
                raise tr2._body_error("tr2_body_missing" if missing else "tr2_body_corrupt", doc,
                    "document.json", "proposal file does not exist" if missing else "proposal file cannot be read")
            current = tr2._decode_canonical(body.data, doc, loc="document.json")
        else:
            current = None
        return build(self.builder(current), doc)


def _tr2_result(result, actor, operation):
    doc = documents.get_by_id(result["doc_id"])
    return {"ok": True, "doc_id": result["doc_id"], "new_revision": result["revision_no"],
            "operation": operation, "body": result["body"], "derived": result["derived"],
            "dropped_keys": result["dropped_keys"], "updated_at": result["updated_at"],
            "updated_by": actor, "doc_review_status": doc.get("doc_review_status")}


def _tr2_origin(doc_id, actor, origin, token_id):
    if origin == tr2.ORIGIN_AI and token_id:
        from flowgate.account.identity.repository import tokens
        token, doc = tokens.get_by_id(token_id), documents.get_by_id(doc_id)
        if (token and doc and token.get('issued_to') == actor
                and token.get('project') == doc['project_id'] and token.get('group_id') == doc.get('group_id')
                and token.get('action_scope') in {'new', 'edit'}
                and (token['action_scope'] == 'new' or token.get('doc_ref') == doc_id)):
            return Origin('agent', token_id=token_id, run_id=token.get('ai_run_id'))
    return Origin('tr2_window')


def tr2_save(doc_id, build, *, actor, expected_revision, origin, operation, needs_current, token_id=None):
    req = DedicatedRequest(doc_id, expected_revision, Actor(actor, "worker" if origin == tr2.ORIGIN_AI else "person"),
                           Tr2Save(build, needs_current), _tr2_origin(doc_id, actor, origin, token_id), event_reason=operation)
    with graph_source_hooks.write_session():
        result = dedicated_bridge.dedicated_save(req)
    return _tr2_result(result, actor, operation)


def tr2_create(doc_id, raw_body, *, actor, origin, token_id=None):
    from flowgate.flow.card.document_edit.write.pending import enqueue
    req = DedicatedRequest(doc_id, 0, Actor(actor, "worker" if origin == tr2.ORIGIN_AI else "person"),
        Tr2Save(lambda _current: raw_body, False), _tr2_origin(doc_id, actor, origin, token_id), event_reason="create", new_document=True)
    result, pending = dedicated_bridge.dedicated_create(req)
    enqueue(pending)
    return _tr2_result(result, actor, "create")



def tr2_registration(flow_id, doc_id, path, stage):
    """The inbox's reserved new row, workflow binding and canonical first save commit together."""
    from flowgate.flow.graph.canvas import flow_guard
    from flowgate.infra.db.connection import in_transaction
    from flowgate.infra.storage import files
    from flowgate.flow.card.document_edit.errors import internal_error
    def create():
        if documents.get_by_id(doc_id) is not None or path.exists() or files.document_using_file(path, ()):
            raise internal_error()
        result = stage()
        if isinstance(result, JSONResponse) and result.status_code >= 400:
            raise ResponseFailure(result)
        return result
    try:
        with graph_source_hooks.write_session():
            if in_transaction():
                if flow_guard.held_guard() != ("flow", flow_id):
                    raise internal_error()
                return create()
            return flow_guard.with_flow_guard(flow_id, create)
    except ResponseFailure as exc:
        return exc.response
