"""Remote TS test execution endpoints."""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Body, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from flowgate.account.identity.repository.users import SYSTEM_USER_ID
from flowgate.workspace.document.repository import documents as db_docs
from flowgate.delivery.gate.flow_uploads import FlowUploadRoute, of_flow
from flowgate.delivery.verify.repository import ts_runs as db_test_runs
from flowgate.delivery.verify.runs import service as test_run_service
from flowgate.account.identity.tokens import service as token_service
from flowgate.ai.source.auth_outbound import (
    _reader_user, chat_edge_refusal, is_chat_token, verify_bearer, worker_text_gate,
)
from flowgate.flow.graph.ports import graph_source_hooks
from flowgate.account.identity.rbac.permission import has_permission
from flowgate.shared import ai_run_ports

router = APIRouter(prefix="/api/v1", tags=["TestRun"], route_class=FlowUploadRoute)


class TestRunBody(BaseModel):
    doc_id: str


def _err(exc) -> JSONResponse:
    detail = exc.detail if hasattr(exc, "detail") else {"error": "internal_error"}
    if isinstance(detail, dict):
        return JSONResponse(status_code=exc.status_code, content=detail)
    return JSONResponse(status_code=exc.status_code, content={"error": str(detail)})


_RUN = "project.run"
_READ = "project.document.read"
_UPDATE = "project.document.update"
_VIEW, _WRITE, _EDIT = "view", "write", "edit"
_CHAT_MODES = {_VIEW: {"read_only", "execute", "edit"}, _WRITE: {"execute", "edit"}, _EDIT: {"edit"}}


class _Refused(Exception):
    def __init__(self, status: int, error: str, **extra):
        super().__init__(error)
        self.status, self.body = status, {"error": error, **extra}

    def response(self) -> JSONResponse:
        return JSONResponse(status_code=self.status, content=self.body)


def _chat_mode(auth: dict) -> str:
    try:
        return ai_run_ports.command_access_for_token(auth) or "read_only"
    except Exception:  # noqa: BLE001
        return "read_only"


def _card(*scopes: str, grouped: bool = True):
    def bound(auth: dict, doc: dict) -> bool:
        return (doc.get("type_code") == "TS" and auth.get("action_scope") in scopes
                and auth.get("doc_ref") == doc.get("doc_id")
                and (not grouped or bool(doc.get("group_id")))
                and auth.get("group_id") == doc.get("group_id"))
    return bound


def _own_cycle(doc: Optional[dict]) -> bool:
    """``doc`` is a test card's scenario in the card's own cycle (``test_cycle.scenario_only``)."""
    from flowgate.delivery.verify.runs import spec_results  # noqa: PLC0415
    return bool(doc) and spec_results.scenario_only(doc)


def _case_card(*more: str, grouped: bool = True):
    """The card tokens that run and record a TS's cases: its execution AI's (``test_run``) and, on a test card's own
    cycle, its rework AI's after a rejection (``edit``); ``more`` adds other scopes."""
    run, rework = _card("test_run", *more, grouped=grouped), _card("edit", grouped=grouped)

    def bound(auth: dict, doc: dict) -> bool:
        return run(auth, doc) or (rework(auth, doc) and _own_cycle(doc))
    return bound


def _card_refused_first(auth: dict, allowed: bool, refusal: str) -> Optional[JSONResponse]:
    """A card AI refusal that came before the target lookup still comes before it.

    Results, cancel and test assets refused a card token before reading the document or run, so a token outside
    its scope got the refusal (403 ``test_run_scope_forbidden`` / ``user_session_required``), never a 404 about a
    target it may not ask about. A person and a chat are not judged here; they go on to ``_test_actor``.
    """
    if auth.get("_is_user_jwt") or is_chat_token(auth) or allowed:
        return None
    return JSONResponse(status_code=403, content={"error": refusal})


def _test_actor(auth: dict, doc: dict, need: str, permission: str, *, card=None,
                refusal: str = "test_run_scope_forbidden", card_after_permission: bool = False) -> dict:
    project_id = doc.get("project_id") or ""
    if auth.get("_is_user_jwt"):
        user, via = {"user_id": auth.get("issued_to"), "is_admin": bool(auth.get("is_admin"))}, "ui"
    elif is_chat_token(auth):
        mode = _chat_mode(auth)
        if mode not in _CHAT_MODES[need]:
            raise _Refused(403, "chat_read_mode_forbidden", chat_mode=mode)
        user, via = _reader_user(auth), "chat"
        if user is None or auth.get("project") != project_id:
            raise _Refused(403, "permission_denied")
    else:
        # The card condition is checked where the route checked it before: results judged the document's type and
        # Flow only after the permission (``card_after_permission``), every other route before it.
        if card is None or (not card_after_permission and not card(auth, doc)):
            raise _Refused(403, refusal)
        user_id = auth.get("issued_to")
        allowed = (test_run_service.token_can_run_tests(user_id, project_id) if permission == _RUN
                   else bool(auth.get("is_admin")) or has_permission(user_id, project_id, permission))
        if not allowed:
            raise _Refused(403, "permission_denied")
        if card_after_permission and not card(auth, doc):
            raise _Refused(403, refusal)
        return {"kind": "card", "user_id": user_id, "is_admin": bool(auth.get("is_admin")), "triggered_via": "token"}
    allowed = (test_run_service.user_can_run_tests(user["user_id"], project_id, user["is_admin"])
               if permission == _RUN else user["is_admin"] or has_permission(user["user_id"], project_id, permission))
    if not allowed:
        raise _Refused(403, "permission_denied")
    return {"kind": "chat" if via == "chat" else "user", **user, "triggered_via": via}


def _scenario_api_only(doc: Optional[dict], *, write: bool = True) -> Optional[dict]:
    """A test card's TS keeps its cases, runs, reviews and evidence in the scenario API: the document's case routes
    refuse it with the place to use (``scenario_is_api_only``). A write, a run or a result record is refused for
    every TS a test card holds, with or without its scenario yet (``test_cycle.api_only_refusal``); a read
    (``write=False``) only for a scenario's anchor, so a TS of the document era still shows what it recorded. None
    for any other TS. The card owns the cycle: reached through ``ai_run_ports``."""
    if write:
        return ai_run_ports.api_only_refusal(doc)
    from flowgate.delivery.verify.repository import scenario_store  # noqa: PLC0415
    scenario = scenario_store.scenario_of_anchor(doc)
    if scenario is None:
        return None
    return ai_run_ports.api_only_refusal(doc)


def _note_test_record(auth: dict, ts_id: str, kind: str, response):
    """A test_run card AI's successful evidence upload / result record is progress of its run.

    Only a success is credited: an error response (4xx/5xx) is passed back untouched and never
    counted. The engine decides whether this token belongs to a live test_run run on this TS; a
    failure to note it must never change the response the caller already earned.
    """
    if int(getattr(response, "status_code", 200) or 200) >= 400:
        return response
    try:
        ai_run_ports.note_test_record_progress(auth, ts_id, kind)
    except Exception:  # noqa: BLE001 -- progress telemetry never fails the request
        pass
    return response


@router.post("/documents/test-run")
def post_test_run(body: TestRunBody, request: Request):
    auth = verify_bearer(request)
    if isinstance(auth, JSONResponse):
        return auth
    try:
        graph_source_hooks.reject_group_source(auth, "test_run")
    except graph_source_hooks.GraphSourceError as exc:
        return JSONResponse(status_code=409, content={"ok": False, "error": exc.detail})
    doc = db_docs.get_by_id(body.doc_id)
    if doc is None:
        return JSONResponse(status_code=404, content={"error": "doc_not_found", "doc_id": body.doc_id})
    # A test card's TS is refused (``scenario_is_api_only``) only after the caller's own gate: a person without the
    # project's run permission, or a token not bound to this TS, still gets its 403 and never the card's places.
    if auth.get("_is_user_jwt"):
        # UI / human-session run — the existing permission gate.
        if not test_run_service.user_can_run_tests(
            auth["issued_to"], doc.get("project_id") or "", bool(auth.get("is_admin"))
        ):
            return JSONResponse(status_code=403, content={"error": "permission_denied"})
        api_only = _scenario_api_only(doc)
        if api_only is not None:
            return JSONResponse(status_code=409, content=api_only)
        triggered_via = "ui"
        locale = request.headers.get("x-locale") or "ko"
    elif auth.get("action_scope") == "test_run" and auth.get("doc_ref") == body.doc_id:
        api_only = _scenario_api_only(doc)
        if api_only is not None:
            # refused before the single-use token is consumed: the refusal spends nothing
            return JSONResponse(status_code=409, content=api_only)
        # (P §relaunch after repair): an auto-recovery repair token bound to THIS doc
        # opens the user_session wall so the unmanned chain re-fires itself without a human. Single-use
        # — consume it here so it cannot be replayed. The consumed token still carries the chain's
        # continuation fields, so a passing re-run auto-approves the TSR (_maybe_chain_auto_approve_tsr).
        # the token's own continuation_locale -- inherited hop-to-hop
        # by engine_recipe_service._emit_repair -- outranks the request header, the same priority order
        # every other continuation-token consumer in this codebase already uses (inbox_routes.py).
        locale = auth.get("continuation_locale") or request.headers.get("x-locale") or "ko"
        try:
            token_service.consume(auth["token_id"], doc.get("project_id") or "", body.doc_id)
        except Exception:
            pass
        triggered_via = "repair_token"
    else:
        return JSONResponse(status_code=403, content={"error": "user_session_required"})
    try:
        result = test_run_service.validate_and_create_run(
            doc_id=body.doc_id,
            runner_id=auth.get("issued_to") or SYSTEM_USER_ID,
            triggered_via=triggered_via,
            locale=locale,
        )
    except Exception as exc:
        if hasattr(exc, "status_code"):
            return _err(exc)
        raise
    return JSONResponse(status_code=202, content=result)


class TestResultsBody(BaseModel):
    doc_id: str
    results: Optional[list] = None
    junit_xml: Optional[str] = None
    source_identity: Optional[dict] = None
    replace: bool = False
    overall: Optional[str] = None
    # the AI's few lines over the whole run (shown under the scenario list).
    overall_comment: Optional[str] = None


@router.post("/documents/test-results")
def post_test_results(body: TestResultsBody, request: Request):
    """Record results for an approved specification TS.

    Manual, external and imported automated (JUnit XML) results share this one model.
    A result for an automated Case the server runs is refused item by
    item (``refused_results``) -- its official result comes from a server run only.

    Same permission gate as starting a run (admin or project.run). The server maps the
    results onto the TS Case IDs, computes the overall verdict itself (a submitted
    ``overall`` is ignored), writes the TSR test report and applies the test gate.
    Plain ``def``: the synchronous DB/file work runs in the threadpool.
    """
    auth = verify_bearer(request)
    if isinstance(auth, JSONResponse):
        return auth
    try:
        graph_source_hooks.require_writable(auth, "test_run")
    except graph_source_hooks.GraphSourceError as exc:
        return JSONResponse(status_code=409, content={"ok": False, "error": exc.detail})
    # the execution AI's token, or its rework token after a rejection (``edit``), records the cases of its TS
    refused = _card_refused_first(
        auth, auth.get("doc_ref") == body.doc_id and (
            auth.get("action_scope") == "test_run"
            or auth.get("action_scope") == "edit" and _own_cycle(db_docs.get_by_id(body.doc_id))),
        "test_run_scope_forbidden")
    if refused is not None:
        return refused
    doc = db_docs.get_by_id(body.doc_id)
    if doc is None:
        return JSONResponse(status_code=404, content={"error": "doc_not_found", "doc_id": body.doc_id})
    try:
        actor = _test_actor(auth, doc, _WRITE, _RUN, card=_case_card(grouped=False),
                            card_after_permission=True)
    except _Refused as refused:
        return refused.response()
    api_only = _scenario_api_only(doc)
    if api_only is not None:
        return JSONResponse(status_code=409, content=api_only)
    locale = request.headers.get("x-locale") or "ko"
    if not body.results and not body.junit_xml:
        # no result at all. The report window saves only its overall comment; split
        # it off before any Basis measurement, result mapping or gate: only the newest
        # record's comment changes and no new record is written. An empty or blank comment
        # (nothing to save) is refused there with 422 spec_results_required, so an empty
        # request never reaches the Basis measurement (no 409 basis_unavailable for it).
        try:
            saved = test_run_service.save_overall_comment(
                doc_id=body.doc_id, overall_comment=body.overall_comment or "",
                runner_id=actor["user_id"] or "",
                triggered_via=actor["triggered_via"],
            )
        except Exception as exc:
            if hasattr(exc, "status_code"):
                return _err(exc)
            raise
        return _note_test_record(auth, body.doc_id, "overall_comment",
                                 JSONResponse(status_code=200, content=saved))
    try:
        recorded = test_run_service.record_spec_results(
            doc_id=body.doc_id,
            runner_id=actor["user_id"] or SYSTEM_USER_ID,
            triggered_via=actor["triggered_via"],
            results=body.results,
            junit_xml=body.junit_xml,
            source_identity=body.source_identity,
            replace=body.replace,
            locale=locale,
            submitted_overall=body.overall,
            overall_comment=body.overall_comment,
        )
    except Exception as exc:
        if hasattr(exc, "status_code"):
            return _err(exc)
        raise
    outcome = test_run_service.finalize_spec_results(
        recorded["doc"], recorded["run"], locale=locale
    )
    return _note_test_record(auth, body.doc_id, "results", JSONResponse(
        status_code=201,
        content=test_run_service.spec_result_response(recorded["run"]["run_id"], outcome),
    ))


@router.post("/documents/test-run/{run_id}/cancel")
def post_test_run_cancel(run_id: str, request: Request):
    """Immediate cancel for a running/cancelling test run.

    Plain `def`, like the two routes above: FastAPI runs it in the threadpool, so the
    synchronous DB/process work below never blocks the event loop
    (test_event_loop_blocking_0279.py only flags `async def` handlers).

    Same permission gate as starting a run (admin or project.run) rather than
    start-author-only — another operator must be able to reclaim a
    runaway execution, and start-author-only would be inconsistent with the admin
    bypass that already exists. Worker tokens (test_run/repair_token scopes) are not
    accepted here; consumed automation tokens are not widened into a cancel grant.
    """
    auth = verify_bearer(request)
    if isinstance(auth, JSONResponse):
        return auth
    try:
        graph_source_hooks.reject_group_source(auth, "test_run")
    except graph_source_hooks.GraphSourceError as exc:
        return JSONResponse(status_code=409, content={"ok": False, "error": exc.detail})
    refused = _card_refused_first(auth, False, "user_session_required")
    if refused is not None:
        return refused
    run = db_test_runs.get_run(run_id)
    if run is None:
        return JSONResponse(status_code=404, content={"error": "run_not_found", "run_id": run_id})
    doc = db_docs.get_by_id(run.get("doc_id")) or {}
    try:
        _test_actor(auth, doc, _WRITE, _RUN, refusal="user_session_required")
    except _Refused as refused:
        return refused.response()
    try:
        result = test_run_service.request_cancel(run_id)
    except Exception as exc:
        if hasattr(exc, "status_code"):
            return _err(exc)
        raise
    return JSONResponse(status_code=200, content={"ok": True, **result})


@router.post("/documents/test-run-request")
def post_test_run_request(body: TestRunBody, request: Request):
    auth = verify_bearer(request)
    if isinstance(auth, JSONResponse):
        return auth
    try:
        graph_source_hooks.reject_group_source(auth, "test_run")
    except graph_source_hooks.GraphSourceError as exc:
        return JSONResponse(status_code=409, content={"ok": False, "error": exc.detail})
    if not auth.get("_is_user_jwt"):
        return JSONResponse(status_code=403, content={"error": "user_session_required"})
    doc = db_docs.get_by_id(body.doc_id)
    if doc is None:
        return JSONResponse(status_code=404, content={"error": "doc_not_found", "doc_id": body.doc_id})
    if not test_run_service.user_can_run_tests(
        auth["issued_to"], doc.get("project_id") or "", bool(auth.get("is_admin"))
    ):
        return JSONResponse(status_code=403, content={"error": "permission_denied"})
    api_only = _scenario_api_only(doc)
    if api_only is not None:
        return JSONResponse(status_code=409, content=api_only)
    try:
        result = test_run_service.issue_test_run_request(
            doc_id=body.doc_id,
            issued_to=auth["issued_to"],
            api_base_url=_build_api_base(request),
        )
    except LookupError as exc:
        _, _, doc_id = str(exc).partition(":")
        return JSONResponse(status_code=404, content={"error": "doc_not_found", "doc_id": doc_id})
    except ValueError as exc:
        return JSONResponse(status_code=400, content={"error": str(exc)})
    return JSONResponse(status_code=201, content=result)


def _build_api_base(request: Request) -> str:
    from config import settings

    base = str(request.base_url).rstrip("/")
    context = settings.CONTEXT.rstrip("/")
    return f"{base}{context}/api/v1"


@router.post("/documents/{ts_id}/test-spec/runs")
def post_spec_run(ts_id: str, request: Request):
    return _post_spec_execution(ts_id, None, request)


@router.post("/documents/{ts_id}/test-spec/cases/{case_id}/run")
def post_spec_case_run(ts_id: str, case_id: str, request: Request):
    return _post_spec_execution(ts_id, case_id, request)


def _post_spec_execution(ts_id: str, case_id: Optional[str], request: Request):
    with graph_source_hooks.write_session():
        return _post_spec_execution_in_session(ts_id, case_id, request)


def _post_spec_execution_in_session(ts_id: str, case_id: Optional[str], request: Request):
    auth = verify_bearer(request)
    if isinstance(auth, JSONResponse):
        return auth
    try:
        graph_source_hooks.require_writable(auth, "test_run")
    except graph_source_hooks.GraphSourceError as exc:
        return JSONResponse(status_code=409, content={"ok": False, "error": exc.detail})
    doc = db_docs.get_by_id(ts_id)
    if doc is None:
        return JSONResponse(status_code=404, content={"error": "doc_not_found", "doc_id": ts_id})
    try:
        actor = _test_actor(auth, doc, _WRITE, _RUN, card=_case_card() if case_id is not None else None)
    except _Refused as refused:
        return refused.response()
    api_only = _scenario_api_only(doc)
    if api_only is not None:
        return JSONResponse(status_code=409, content=api_only)
    from flowgate.ai.invoke import spec_execution as spec_execution_service
    try:
        result = spec_execution_service.admit(
            ts_id, case_id=case_id, runner_id=actor["user_id"] or SYSTEM_USER_ID,
            locale=request.headers.get("x-locale") or "ko",
            triggered_via=actor["triggered_via"],
            execution_token=auth if actor["kind"] == "card" else None,
        )
    except Exception as exc:
        if hasattr(exc, "status_code"):
            return _err(exc)
        raise
    return JSONResponse(status_code=202, content=result)


@router.get("/documents/{ts_id}/test-spec/case-reviews")
def get_case_reviews(ts_id: str, request: Request):
    """The scenario's cases, each with its execution (``execution``) and result (``review_result``). Its execution, rework
    and review AIs' tokens, or a person or chat that may read the document."""
    auth = verify_bearer(request)
    if isinstance(auth, JSONResponse):
        return auth
    doc = db_docs.get_by_id(ts_id)
    if doc is None or doc.get("type_code") != "TS":
        return JSONResponse(status_code=404, content={"error": "doc_not_found", "doc_id": ts_id})
    try:
        _test_actor(auth, doc, _VIEW, _READ, card=_case_card("review", grouped=False),
                    refusal="case_review_scope_forbidden")
        api_only = _scenario_api_only(doc, write=False)
        if api_only is not None:
            return JSONResponse(status_code=409, content=api_only)
        return JSONResponse(status_code=200, content=test_run_service.case_review_view(ts_id))
    except _Refused as refused:
        return refused.response()
    except Exception as exc:
        if hasattr(exc, "status_code"):
            return _err(exc)
        raise


def _guard_case_reviews(request: Request, auth: dict, body: dict) -> Optional[JSONResponse]:
    """A result keeps no note (a fail's reason is a remark on its case): a note still sent is dropped before anything
    judges its form or encoding, so it neither stores nor refuses. The text left of each result (its case id and
    result) passes the shared encoding gate."""
    results = (body or {}).get("results")
    items = [item for item in (results if isinstance(results, list) else []) if isinstance(item, dict)]
    for item in items:
        item.pop("note", None)
    texts = {f"results[{index}].{key}": value for index, item in enumerate(items, 1)
             for key, value in item.items() if isinstance(value, str)}
    rejected, _ = worker_text_gate(request, auth, texts)
    return rejected


@router.post("/documents/{ts_id}/test-spec/case-reviews")
def post_case_reviews(ts_id: str, request: Request, body: dict = Body(...)):
    """The review AI's result (pass / fail; a fail's reason is a remark) of the scenario's cases. A review token bound
    to the TS, or a person or chat that may update the document."""
    auth = verify_bearer(request)
    if isinstance(auth, JSONResponse):
        return auth
    doc = db_docs.get_by_id(ts_id)
    if doc is None or doc.get("type_code") != "TS":
        return JSONResponse(status_code=404, content={"error": "doc_not_found", "doc_id": ts_id})
    try:
        _test_actor(auth, doc, _WRITE, _UPDATE, card=_card("review", grouped=False),
                    refusal="case_review_scope_forbidden")
    except _Refused as refused:
        return refused.response()
    api_only = _scenario_api_only(doc)
    if api_only is not None:
        return JSONResponse(status_code=409, content=api_only)
    rejected = _guard_case_reviews(request, auth, body)
    if rejected is not None:
        return rejected
    with graph_source_hooks.write_session():
        try:
            graph_source_hooks.require_writable(auth, "case_review", report=True)
        except graph_source_hooks.GraphSourceError as exc:
            return JSONResponse(status_code=409, content={"ok": False, "error": exc.detail})
        try:
            saved = test_run_service.record_case_reviews(
                doc_id=ts_id, results=(body or {}).get("results"), reviewer=_remark_author_name(auth))
        except Exception as exc:
            if hasattr(exc, "status_code"):
                return _err(exc)
            raise
    return JSONResponse(status_code=200, content=saved)


class TestRemarkBody(BaseModel):
    """A new remark on a case. ``phase`` is ``case_write`` (default) or ``test_run``."""

    text: str
    phase: Optional[str] = None


class TestRemarkUpdateBody(BaseModel):
    """Resolve / open again (``state``: ``open`` | ``resolved``) and / or the AI's one-line answer."""

    state: Optional[str] = None
    ai_reply: Optional[str] = None


def _remark_auth(ts_id: str, request: Request, permission: str, *, review: bool = False):
    """The caller of a TS's remarks. A card AI token is bound to that TS: its execution (``test_run``) or rework
    (``edit``) AI's, and with ``review`` its review AI's too, bound as for its results (``post_case_reviews``): it
    reads them and writes a fail's reason."""
    auth = verify_bearer(request)
    if isinstance(auth, JSONResponse):
        return auth
    doc = db_docs.get_by_id(ts_id)
    if doc is None:
        return JSONResponse(status_code=404, content={"error": "doc_not_found", "doc_id": ts_id})
    worker, reviewer = _card("edit", "test_run"), _card("review", grouped=False)
    try:
        _test_actor(auth, doc, _VIEW if permission == _READ else _WRITE, permission,
                    card=lambda a, d: worker(a, d) or (review and reviewer(a, d)), refusal="remark_scope_forbidden")
    except _Refused as refused:
        return refused.response()
    if permission != _READ:
        # a remark written or resolved is a write of the old document path: a test card's TS refuses it (after the
        # caller's own gate) with the scenario API's places; reading the remarks a TS of the document era left stays
        api_only = _scenario_api_only(doc)
        if api_only is not None:
            return JSONResponse(status_code=409, content=api_only)
    return auth


def _remark_author_name(auth: dict) -> str:
    if not auth.get("_is_user_jwt"):
        from flowgate.ai.invoke.engine.provenance import resolve_run_provenance
        provenance = resolve_run_provenance(auth.get("ai_run_id"), doc_id=None,
                                           allowed_action_scopes=("edit", "test_run", "chat"))
        return str(provenance.get("actual_provider_name") or "AI")
    from flowgate.account.identity.repository import users as db_users

    user = db_users.get_by_id(auth.get("issued_to") or "") or {}
    return str(user.get("display_name") or user.get("name") or user.get("username")
               or auth.get("issued_to") or "")


@router.get("/documents/{ts_id}/test-spec/remarks")
def get_spec_remarks(ts_id: str, request: Request, case_id: Optional[str] = None):
    """Remarks of a scenario: ``{ok, doc_id, remarks: [...], counts: {case: {open, resolved}}}``."""
    auth = _remark_auth(ts_id, request, "project.document.read", review=True)
    if isinstance(auth, JSONResponse):
        return auth
    from flowgate.delivery.verify.runs import remark as test_remark_service
    try:
        return {"ok": True, **test_remark_service.list_remarks(ts_id, case_id)}
    except Exception as exc:
        if hasattr(exc, "status_code"):
            return _err(exc)
        raise


@router.post("/documents/{ts_id}/test-spec/cases/{case_id}/remarks")
def post_spec_remark(ts_id: str, case_id: str, body: TestRemarkBody, request: Request):
    """A remark on a case -> 201 ``{ok, remark}``. Nothing is locked or approved by it. The review AI's remark (the
    reason of a fail) belongs to the test run: its phase is ``test_run`` unless it names one."""
    auth = _remark_auth(ts_id, request, "project.document.update", review=True)
    if isinstance(auth, JSONResponse):
        return auth
    from flowgate.delivery.verify.runs import remark as test_remark_service
    phase = body.phase or ("test_run" if auth.get("action_scope") == "review" and not auth.get("_is_user_jwt")
                           else None)
    try:
        remark = test_remark_service.add_remark(
            ts_id, case_id, {"text": body.text, **({"phase": phase} if phase else {})},
            author_kind="human" if auth.get("_is_user_jwt") else "ai", author_name=_remark_author_name(auth))
    except Exception as exc:
        if hasattr(exc, "status_code"):
            return _err(exc)
        raise
    return JSONResponse(status_code=201, content={"ok": True, "remark": remark})


@router.patch("/documents/{ts_id}/test-spec/remarks/{remark_id}")
def patch_spec_remark(ts_id: str, remark_id: str, body: TestRemarkUpdateBody, request: Request):
    """Resolve a remark or open it again -> ``{ok, remark}``."""
    auth = _remark_auth(ts_id, request, "project.document.update")
    if isinstance(auth, JSONResponse):
        return auth
    from flowgate.delivery.verify.runs import remark as test_remark_service
    try:
        remark = test_remark_service.update_remark(
            ts_id, remark_id, body.model_dump(exclude_none=True),
            resolved_by=_remark_author_name(auth))
    except Exception as exc:
        if hasattr(exc, "status_code"):
            return _err(exc)
        raise
    return {"ok": True, "remark": remark}


class TestAssetWriteBody(BaseModel):
    expected_hash: str
    content: str


def _test_asset_auth(ts_id: str, request: Request, need: str = _VIEW):
    auth = verify_bearer(request)
    if isinstance(auth, JSONResponse):
        return auth
    try:
        graph_source_hooks.reject_group_source(auth, "test_run")
    except graph_source_hooks.GraphSourceError as exc:
        return JSONResponse(status_code=409, content={"ok": False, "error": exc.detail})
    refused = _card_refused_first(auth, False, "user_session_required")
    if refused is not None:
        return refused
    doc = db_docs.get_by_id(ts_id)
    if doc is None:
        return JSONResponse(status_code=404, content={"error": "doc_not_found", "doc_id": ts_id})
    try:
        _test_actor(auth, doc, need, _RUN, refusal="user_session_required")
    except _Refused as refused:
        return refused.response()
    return auth


@router.get("/documents/{ts_id}/test-spec/assets")
def get_spec_assets(ts_id: str, request: Request):
    auth = _test_asset_auth(ts_id, request)
    if isinstance(auth, JSONResponse):
        return auth
    from flowgate.delivery.verify.runs import asset as test_asset_service
    try:
        return test_asset_service.manifest(ts_id)
    except Exception as exc:
        if hasattr(exc, "status_code"):
            return _err(exc)
        raise


@router.get("/documents/{ts_id}/test-spec/assets/{path:path}")
def get_spec_asset(ts_id: str, path: str, request: Request):
    auth = _test_asset_auth(ts_id, request)
    if isinstance(auth, JSONResponse):
        return auth
    from flowgate.delivery.verify.runs import asset as test_asset_service
    try:
        return test_asset_service.content(ts_id, path)
    except Exception as exc:
        if hasattr(exc, "status_code"):
            return _err(exc)
        raise


@router.put("/documents/{ts_id}/test-spec/assets/{path:path}")
def put_spec_asset(ts_id: str, path: str, body: TestAssetWriteBody, request: Request):
    auth = _test_asset_auth(ts_id, request, _EDIT)
    if isinstance(auth, JSONResponse):
        return auth
    api_only = _scenario_api_only(db_docs.get_by_id(ts_id))
    if api_only is not None:
        return JSONResponse(status_code=409, content=api_only)
    refused = chat_edge_refusal(auth)
    if refused is not None:
        return refused
    from flowgate.delivery.verify.runs import asset as test_asset_service
    try:
        updated = test_asset_service.update(
            ts_id, path, expected_hash=body.expected_hash, content=body.content,
            actor_id=auth["issued_to"], locale=request.headers.get("x-locale") or "ko",
        )
    except Exception as exc:
        if hasattr(exc, "status_code"):
            return _err(exc)
        raise
    ai_run_ports.chat_edge_source_changed(auth)
    return updated


def _review_reads_evidence(auth, doc) -> bool:
    """a review token reads (never writes) the evidence of the TS it reviews, or of the TS whose report (the TSR
    whose target is that TS, in the same Flow) it reviews. The report lists its evidence files by key only; its
    reviewer was refused them (``evidence_scope_forbidden``) and rejected the report for evidence it could not open."""
    if auth.get("action_scope") != "review" or auth.get("group_id") != doc.get("group_id"):
        return False
    ref = auth.get("doc_ref")
    if ref == doc["doc_id"]:
        return True
    report = db_docs.get_by_id(ref) if ref else None
    return bool(report and report.get("type_code") == "TSR" and report.get("target_id") == doc["doc_id"]
                and report.get("group_id") == doc.get("group_id"))


# Evidence uses the same project permissions and the worker's exact document binding.
def _evidence_auth(ts_id, request, write=False, delete=False):
    from fastapi import HTTPException
    auth = verify_bearer(request)
    if isinstance(auth, JSONResponse):
        return auth
    if delete and is_chat_token(auth):
        raise HTTPException(403, detail={"error": "chat_evidence_delete_forbidden"})
    doc = db_docs.get_by_id(ts_id)
    if not doc or doc.get("type_code") != "TS":
        raise HTTPException(404, detail={"error": "doc_not_found"})
    # This grants only evidence on the exact bound TS, never general source access.
    bound = _card("test_run", "edit", grouped=False)
    card = bound if write else (lambda token, ts: bound(token, ts) or _review_reads_evidence(token, ts))
    try:
        actor = _test_actor(auth, doc, _WRITE if write else _VIEW, _UPDATE if write else _READ,
                            card=card, refusal="evidence_scope_forbidden")
    except _Refused as refused:
        raise HTTPException(refused.status, detail=refused.body)
    api_only = _scenario_api_only(doc, write=write)
    if api_only is not None:
        raise HTTPException(409, detail=api_only)
    review = actor["kind"] == "card" and auth.get("action_scope") == "review"
    return doc, {"user_id": actor["user_id"], "is_admin": actor["is_admin"]}, review, auth


def _invoke(call):
    from flowgate.workspace.document.attachments.flow_routes import invoke
    return invoke(call)


@router.get("/documents/{ts_id}/test-spec/evidence")
def get_test_evidence(ts_id: str, request: Request, case_id: Optional[str] = None, kind: Optional[str] = None):
    from flowgate.delivery.verify.runs import evidence as evidence
    auth = _evidence_auth(ts_id, request)
    if isinstance(auth, JSONResponse):
        return auth
    return evidence.listing(auth[0], case_id, kind, review=auth[2])


from fastapi import File, Form, UploadFile


@router.post("/documents/{ts_id}/test-spec/cases/{case_id}/evidence", status_code=201)
@of_flow(lambda request: db_docs.get_by_id(request.path_params["ts_id"]))
def post_test_evidence(ts_id: str, case_id: str, request: Request,
                       file: UploadFile = File(...), kind: str = Form(...), attempt: int = Form(...)):
    from flowgate.delivery.verify.runs import evidence as evidence
    auth = _evidence_auth(ts_id, request, write=True)
    if isinstance(auth, JSONResponse):
        return auth
    return _note_test_record(auth[3], ts_id, "evidence",
                             _invoke(lambda: evidence.upload(auth[0], case_id, kind, file, auth[1], attempt)))


@router.delete("/documents/{ts_id}/test-spec/evidence/{key}")
def delete_test_evidence(ts_id: str, key: str, request: Request):
    from flowgate.delivery.verify.runs import evidence as evidence
    auth = _evidence_auth(ts_id, request, write=True, delete=True)
    if isinstance(auth, JSONResponse):
        return auth
    return _invoke(lambda: evidence.remove(auth[0], key, auth[1]))


@router.get("/documents/{ts_id}/test-spec/evidence/{key}/preview")
def preview_test_evidence(ts_id: str, key: str, request: Request):
    from flowgate.delivery.verify.runs import evidence as evidence
    auth = _evidence_auth(ts_id, request)
    if isinstance(auth, JSONResponse):
        return auth
    return _invoke(lambda: evidence.preview(auth[0], key))


@router.get("/documents/{ts_id}/test-spec/evidence/{key}/download")
def download_test_evidence(ts_id: str, key: str, request: Request):
    from fastapi.responses import FileResponse
    from flowgate.delivery.verify.runs import evidence as evidence
    from flowgate.workspace.document.attachments import service
    auth = _evidence_auth(ts_id, request)
    if isinstance(auth, JSONResponse):
        return auth
    def download():
        row = evidence.file_row(auth[0], key)
        path, meta = service.resolve_download(row["doc_id"], row["filename"])
        return FileResponse(path, media_type=meta["media_type"], headers=meta["headers"])
    return _invoke(download)
