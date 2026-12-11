"""Worker-token scenario save route through the card document editor."""
from fastapi import APIRouter, Body, Request
from fastapi.responses import JSONResponse

from flowgate.ai.source.auth_outbound import verify_bearer
from flowgate.flow.graph.ports import graph_source_hooks

router = APIRouter(prefix="/api/v1", tags=["TestRun"])


@router.post("/documents/{ts_id}/test-spec/scenario")
def post_spec_scenario(ts_id: str, request: Request, payload: dict = Body(...)):
    """the work AI of a one-stage test card saves its scenario with its test_run token (not consumed).

    Body ``{expected_revision, content, body_sha256?, body_chars?, force_encoding_reason?}`` -> ``{ok, doc_id,
    revision_no, updated_at, replayed, token_consumed: false}``. Refusals: 403 ``test_run_scope_forbidden`` (another
    document or token) / ``scenario_write_forbidden`` (not the active one-stage attempt), 409 ``run_in_progress``,
    422 ``invalid_spec`` (``errors``, ``message``: an automated case that is new or changed and cannot run, e.g. no
    ``run_command``; the editor's save refuses the same), and the card document store's own (``revision_conflict``,
    an invalid specification, encoding, identity).
    """
    with graph_source_hooks.write_session():
        return _post_spec_scenario_in_session(ts_id, payload, request)


def _post_spec_scenario_in_session(ts_id: str, payload: dict, request: Request):
    auth = verify_bearer(request)
    if isinstance(auth, JSONResponse):
        return auth
    if auth.get("_is_user_jwt"):
        # A person saves the scenario in its editor; this path is the worker's own.
        return JSONResponse(status_code=403, content={"error": "test_run_token_required"})
    try:
        graph_source_hooks.require_writable(auth, "test_run")
    except graph_source_hooks.GraphSourceError as exc:
        return JSONResponse(status_code=409, content={"ok": False, "error": exc.detail})
    from flowgate.flow.card.document_edit.agent import scenario_save
    from flowgate.flow.card.document_edit.agent import errors as agent_errors
    from flowgate.flow.graph.engine.errors import GraphApiError
    from flowgate.workspace.project.templates import provision as template_provision
    locale = template_provision.normalize_locale(auth.get("continuation_locale") or request.headers.get("x-locale"))
    try:
        return scenario_save.save_scenario(auth, ts_id, payload, locale=locale)
    except scenario_save.ScenarioSaveRefused as exc:
        return JSONResponse(status_code=exc.status, content=exc.payload)
    except GraphApiError as exc:
        return agent_errors.response(exc)
