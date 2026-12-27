"""Test card scenario API (F198-4 design 5.1): the one entrance of the execution AI, the review AI and the case window.

Who may do what (5.1): a person or a chat follows its permission on the scenario's anchor document. A card's
execution AI token (``test_run``, or ``edit`` for its rework, bound to the anchor document) writes its own scenario's
cases, runs, manual results and evidence; its review AI token (``review``) reads, registers and changes cases,
records reviews and writes or
resolves case remarks (a remark tells the reason of a fail, on a case that is itself wrong too). It registers cases
before the last review of the card's review count only (``CASE_REGISTRATION_CLOSED``): the execution AI runs them and
the next review judges them. No card AI token removes a case (a person or a chat does). No token
writes a code case result (a person may record one as broken), no AI token writes another card's scenario and no AI
token secures a scenario. A chat AI judges a case only with an approved self-check (``self_check_requests``).
"""
from __future__ import annotations

import functools
from typing import Callable, Optional

from fastapi import APIRouter, Body, File, Form, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse

from flowgate.ai.source.auth_outbound import is_chat_token, verify_bearer
from flowgate.delivery.gate.flow_uploads import FlowUploadRoute, of_flow
from flowgate.delivery.verify.repository import scenario_store as store
from flowgate.delivery.verify.runs import routes as run_routes
from flowgate.flow.card.scenario import executor  # noqa: F401 -- registers the code case engine job
from flowgate.flow.card.scenario import flow_cases, self_check_requests, service
from flowgate.flow.graph.ports import graph_source_hooks
from flowgate.workspace.document.attachments.errors import AttachmentError

router = APIRouter(prefix="/api/v1", tags=["TestScenario"], route_class=FlowUploadRoute)

_READ, _UPDATE, _RUN = run_routes._READ, run_routes._UPDATE, run_routes._RUN
_VIEW, _WRITE = run_routes._VIEW, run_routes._WRITE
EXECUTION_SCOPES, REVIEW_SCOPES = ("test_run", "edit"), ("review",)
CASE_REGISTRATION_CLOSED = "case_registration_closed"


def _bound(scopes: tuple) -> Callable[[dict, dict], bool]:
    def bound(auth: dict, doc: dict) -> bool:
        return (auth.get("action_scope") in scopes and auth.get("doc_ref") == doc.get("doc_id")
                and bool(doc.get("group_id")) and auth.get("group_id") == doc.get("group_id"))
    return bound


_execution, _review, _reader = _bound(EXECUTION_SCOPES), _bound(REVIEW_SCOPES), _bound(EXECUTION_SCOPES + REVIEW_SCOPES)


class _Stop(Exception):
    def __init__(self, response: JSONResponse):
        super().__init__(response.status_code)
        self.response = response


def _answer(call: Callable[[], object], status: int = 200):
    """Run one request: refusals of the service (HTTPException), of the attachment store (``AttachmentError``: the
    evidence limit, a file that is gone) and of the gates (``_Stop``) become responses."""
    from fastapi import HTTPException
    try:
        result = call()
    except _Stop as stop:
        return stop.response
    except HTTPException as exc:
        detail = exc.detail if isinstance(exc.detail, dict) else {"error": str(exc.detail)}
        return JSONResponse(status_code=exc.status_code, content=detail)
    except AttachmentError as exc:
        return JSONResponse(status_code=exc.status_code,
                            content={**exc.details, "error": exc.code, "message": exc.message})
    if isinstance(result, (JSONResponse, FileResponse)):
        return result
    return JSONResponse(status_code=status, content=result)


def _auth(request: Request) -> dict:
    auth = verify_bearer(request)
    if isinstance(auth, JSONResponse):
        raise _Stop(auth)
    return auth


def _actor(auth: dict, doc: dict, *, need: str, permission: str, card, refusal: str = "scenario_scope_forbidden",
           external: bool = False) -> dict:
    """Who calls, as a run or a review records it: ``kind`` ai / human / external, ``name``, ``user_id``."""
    try:
        found = run_routes._test_actor(auth, doc, need, permission, card=card, refusal=refusal)
    except run_routes._Refused as refused:
        raise _Stop(refused.response())
    kind = "human" if found["kind"] == "user" else "ai"
    try:
        name = run_routes._remark_author_name(auth)
    except Exception:  # noqa: BLE001 -- a run without its provider name is still recorded
        name = "AI"
    if external:
        if found["kind"] != "user":
            raise _Stop(JSONResponse(status_code=403, content={"error": "external_requires_person"}))
        kind = "external"
    ref = auth.get("token_id") if found["kind"] in ("card", "chat") else found.get("user_id")
    return {"kind": kind, "user_id": found.get("user_id"), "is_admin": bool(found.get("is_admin")),
            "name": name, "card": found["kind"] == "card", "ref": ref}


def _writable(auth: dict, operation: str = "test_run", **more) -> None:
    try:
        graph_source_hooks.require_writable(auth, operation, **more)
    except graph_source_hooks.GraphSourceError as exc:
        raise _Stop(JSONResponse(status_code=409, content={"ok": False, "error": exc.detail}))


def _registration_open(auth: dict, doc: dict) -> None:
    """The review AI registers no case in the last review of the card's review count: no review would judge it."""
    from flowgate.flow.card.settings import test_cycle

    if _review(auth, doc) and test_cycle.registration_closed(doc, auth.get("ai_run_id")):
        raise _Stop(JSONResponse(status_code=409, content={
            "error": CASE_REGISTRATION_CLOSED,
            "message": "This is the last review of the card's review count: no case can be registered any more. "
                       "Judge the cases the scenario has, then tell the end of the review."}))


def _scenario(scenario_id: str) -> tuple[dict, dict]:
    scenario = service.scenario_or_404(scenario_id)
    return scenario, service.anchor_of(scenario)


def _of_case(case_id: str) -> tuple[dict, dict, dict]:
    case = service.case_or_404(case_id)
    scenario, doc = _scenario(case["scenario_id"])
    return case, scenario, doc


def _of_run(exec_id: str) -> tuple[dict, dict, dict]:
    run = service.run_or_404(exec_id)
    scenario, doc = _scenario(run["scenario_id"])
    return run, scenario, doc


def _key(request: Request, body: dict) -> Optional[str]:
    return request.headers.get("idempotency-key") or (body or {}).get("idempotency_key") or None


def _token(auth: dict) -> Optional[dict]:
    return None if auth.get("_is_user_jwt") or is_chat_token(auth) else auth


def _text_gate(request: Request, auth: dict, values) -> None:
    """Text a token writes passes the shared encoding gate before anything is stored; a person's session is not
    checked."""
    if auth.get("_is_user_jwt"):
        return
    from flowgate.ai.invoke import text_guard
    fields = {}

    def walk(name, value):
        if isinstance(value, str):
            fields[name or "body"] = value
        elif isinstance(value, dict):
            for key, item in value.items():
                walk(f"{name}.{key}" if name else str(key), item)
        elif isinstance(value, list):
            for index, item in enumerate(value):
                walk(f"{name}[{index}]", item)

    walk("", values)
    locale = auth.get("continuation_locale") or request.headers.get("x-locale") or "ko"
    violation, _ = text_guard.check(auth, fields, (), locale)
    if violation is not None:
        raise _Stop(JSONResponse(status_code=422, content={"error": violation["code"], "field": violation["field"],
                                                            "signal": violation["signal"],
                                                            "message": violation["message"]}))


# ── scenarios ──────────────────────────────────────────────────────────────────────────────────────────────────────

def _flow_doc(flow_id: str) -> dict:
    from flowgate.workspace.project.repository import groups as db_groups
    group = db_groups.get_by_id(flow_id)
    if group is None:
        raise _Stop(JSONResponse(status_code=404, content={"error": "flow_not_found", "flow_id": flow_id}))
    return {"doc_id": None, "project_id": group.get("project_id"), "group_id": flow_id}


@router.post("/flows/{flow_id}/nodes/{node_key}/test-scenario")
def post_card_scenario(flow_id: str, node_key: str, request: Request, body: dict = Body(default={})):
    """Secure the test card's scenario: it is made with its anchor document when the card has none (3.0)."""
    def call():
        auth = _auth(request)
        actor = _actor(auth, _flow_doc(flow_id), need=_WRITE, permission=_UPDATE, card=None,
                       refusal="scenario_ensure_forbidden")
        with graph_source_hooks.write_session():
            _writable(auth)
            row, created = service.ensure_scenario(
                flow_id, node_key, by=actor["user_id"], created_via="human", title=(body or {}).get("title"),
                locale=request.headers.get("x-locale") or "ko")
        return JSONResponse(status_code=201 if created else 200,
                            content={"ok": True, "created": created, "scenario": service.summary(row)})
    return _answer(call)


@router.get("/flows/{flow_id}/nodes/{node_key}/test-scenario")
def get_card_scenario(flow_id: str, node_key: str, request: Request):
    def call():
        auth = _auth(request)
        row = store.get_scenario_for_card(flow_id, node_key)
        if row is None:
            _actor(auth, _flow_doc(flow_id), need=_VIEW, permission=_READ, card=None)
        else:
            _actor(auth, service.anchor_of(row), need=_VIEW, permission=_READ, card=_reader)
        return {"ok": True, "scenario": service.summary(row)}
    return _answer(call)


@router.get("/test-scenarios/{scenario_id}")
def get_scenario(scenario_id: str, request: Request):
    def call():
        scenario, doc = _scenario(scenario_id)
        _actor(_auth(request), doc, need=_VIEW, permission=_READ, card=_reader)
        return {"ok": True, **service.scenario_view(scenario)}
    return _answer(call)


@router.get("/test-scenarios/{scenario_id}/open-cases")
def get_open_cases(scenario_id: str, request: Request):
    """The cases a self-check would send back now (the same judgement as the server's, source measured)."""
    def call():
        scenario, doc = _scenario(scenario_id)
        _actor(_auth(request), doc, need=_VIEW, permission=_READ, card=_reader)
        return {"ok": True, "scenario_id": scenario_id, "open_cases": service.open_cases(scenario)}
    return _answer(call)


@router.get("/test-scenarios/{scenario_id}/removed-cases")
def get_removed_cases(scenario_id: str, request: Request):
    """The removed cases (read only): the active ones come with the scenario, the removed ones only as a count."""
    def call():
        scenario, doc = _scenario(scenario_id)
        _actor(_auth(request), doc, need=_VIEW, permission=_READ, card=_reader)
        return {"ok": True, "scenario_id": scenario_id, "cases": service.removed_cases(scenario)}
    return _answer(call)


@router.get("/test-scenarios/{scenario_id}/approvals")
def get_approvals(scenario_id: str, request: Request):
    def call():
        scenario, doc = _scenario(scenario_id)
        _actor(_auth(request), doc, need=_VIEW, permission=_READ, card=_reader)
        return {"ok": True, **service.approvals_view(scenario)}
    return _answer(call)


# ── cases ──────────────────────────────────────────────────────────────────────────────────────────────────────────

@router.post("/test-scenarios/{scenario_id}/cases")
def post_cases(scenario_id: str, request: Request, body: dict = Body(...)):
    def call():
        scenario, doc = _scenario(scenario_id)
        auth = _auth(request)
        actor = _actor(auth, doc, need=_WRITE, permission=_UPDATE, card=_reader)
        _text_gate(request, auth, body)
        _writable(auth)
        _registration_open(auth, doc)
        cases = service.register_cases(scenario, (body or {}).get("cases"), by=actor["name"],
                                       idempotency_key=_key(request, body), ask_retests=actor["kind"] == "ai")
        return JSONResponse(status_code=201, content={"ok": True, "cases": cases})
    return _answer(call)


@router.get("/test-cases/{case_id}")
def get_case(case_id: str, request: Request):
    def call():
        case, scenario, doc = _of_case(case_id)
        _actor(_auth(request), doc, need=_VIEW, permission=_READ, card=_reader)
        state = service.window_states(scenario, [case])[case_id] if case["state"] == "active" else None
        return {"ok": True, "case": case, "current": state}
    return _answer(call)


def _case_list(case_id: str, request: Request, pick: Callable[[dict], dict]):
    def call():
        case, _, doc = _of_case(case_id)
        _actor(_auth(request), doc, need=_VIEW, permission=_READ, card=_reader)
        return {"ok": True, "case_id": case_id, **pick(case)}
    return _answer(call)


@router.get("/test-cases/{case_id}/versions")
def get_case_versions(case_id: str, request: Request):
    return _case_list(case_id, request, lambda case: {"versions": store.list_case_versions(case_id)})


@router.get("/test-cases/{case_id}/runs")
def get_case_runs(case_id: str, request: Request):
    return _case_list(case_id, request, lambda case: {"runs": service.case_history(case)["runs"]})


@router.get("/test-cases/{case_id}/reviews")
def get_case_reviews(case_id: str, request: Request):
    return _case_list(case_id, request, lambda case: {"reviews": store.list_reviews(case_id)})


@router.get("/test-cases/{case_id}/evidence")
def get_case_evidence(case_id: str, request: Request):
    def pick(case):
        history = service.case_history(case)
        return {"runs": [{"exec_id": run["exec_id"], "evidence": run["evidence"]} for run in history["runs"]],
                "unbound_evidence": history["unbound_evidence"]}
    return _case_list(case_id, request, pick)


@router.patch("/test-cases/{case_id}")
def patch_case(case_id: str, request: Request, body: dict = Body(...)):
    def call():
        case, _, doc = _of_case(case_id)
        auth = _auth(request)
        actor = _actor(auth, doc, need=_WRITE, permission=_UPDATE, card=_reader)
        _text_gate(request, auth, body)
        _writable(auth)
        return {"ok": True, "case": service.update_case(case, body or {}, by=actor["name"])}
    return _answer(call)


@router.post("/test-cases/{case_id}/remove")
def post_case_remove(case_id: str, request: Request):
    """A person or a chat removes a case. A card AI token (execution or review) is refused (403
    ``case_remove_card_forbidden``): a case it finds unneeded stays, skipped with its reason."""
    def call():
        auth = _auth(request)
        # a card AI token is refused before the case is looked up: the same 403 whether or not the case exists
        refused = run_routes._card_refused_first(auth, False, "case_remove_card_forbidden")
        if refused is not None:
            raise _Stop(refused)
        case, _, doc = _of_case(case_id)
        actor = _actor(auth, doc, need=_WRITE, permission=_UPDATE, card=None, refusal="case_remove_card_forbidden")
        _writable(auth)
        return {"ok": True, "case": service.remove_case(case, by=actor["name"])}
    return _answer(call)


@router.post("/test-scenarios/{scenario_id}/order")
def post_order(scenario_id: str, request: Request, body: dict = Body(...)):
    def call():
        scenario, doc = _scenario(scenario_id)
        auth = _auth(request)
        actor = _actor(auth, doc, need=_WRITE, permission=_UPDATE, card=_execution)
        _writable(auth)
        return {"ok": True, "cases": service.reorder(scenario, (body or {}).get("case_ids"), by=actor["name"])}
    return _answer(call)


# ── the cases of a whole Flow (its test case window) ───────────────────────────────────────────────────────────────

def _flow_case_read(flow_id: str, request: Request, read: Callable[[], dict]):
    def call():
        _actor(_auth(request), _flow_doc(flow_id), need=_VIEW, permission=_READ, card=None)
        return {"ok": True, **read()}
    return _answer(call)


def _flow_case_write(flow_id: str, request: Request, body: dict, write: Callable[[dict], Optional[dict]],
                     status: int = 200):
    """A person or a chat that may change cases; no card AI token."""
    def call():
        auth = _auth(request)
        actor = _actor(auth, _flow_doc(flow_id), need=_WRITE, permission=_UPDATE, card=None)
        _text_gate(request, auth, body)
        with graph_source_hooks.write_session():
            _writable(auth)
            return {"ok": True, **(write(actor) or {})}
    return _answer(call, status)


@router.get("/flows/{flow_id}/test-cases")
def get_flow_cases(flow_id: str, request: Request):
    return _flow_case_read(flow_id, request, lambda: {"flow_id": flow_id, **flow_cases.list_lines(flow_id)})


@router.get("/flows/{flow_id}/test-cases/{key}")
def get_flow_case(flow_id: str, key: str, request: Request):
    return _flow_case_read(flow_id, request, lambda: {"case": flow_cases.get_line(flow_id, key)})


@router.post("/flows/{flow_id}/test-cases")
def post_flow_case(flow_id: str, request: Request, body: dict = Body(...)):
    return _flow_case_write(flow_id, request, body, lambda actor: {
        "case": flow_cases.add(flow_id, body, by=actor["name"])}, status=201)


@router.patch("/flows/{flow_id}/test-cases/{key}")
def patch_flow_case(flow_id: str, key: str, request: Request, body: dict = Body(...)):
    return _flow_case_write(flow_id, request, body, lambda actor: {
        "case": flow_cases.change(flow_id, key, body, by=actor["name"])})


@router.delete("/flows/{flow_id}/test-cases/{key}")
def delete_flow_case(flow_id: str, key: str, request: Request):
    return _flow_case_write(flow_id, request, {}, lambda actor: flow_cases.delete(flow_id, key))


@router.post("/flows/{flow_id}/nodes/{node_key}/test-cases")
def post_card_flow_cases(flow_id: str, node_key: str, request: Request, body: dict = Body(...)):
    """New cases of the card from the Flow's (``keys``)."""
    return _flow_case_write(flow_id, request, body, lambda actor: flow_cases.put_in_card(
        flow_id, node_key, body.get("keys"), by=actor["name"], user_id=actor["user_id"],
        locale=request.headers.get("x-locale") or "ko"))


@router.post("/flows/{flow_id}/test-case-groups")
def post_flow_case_group(flow_id: str, request: Request, body: dict = Body(...)):
    return _flow_case_write(flow_id, request, body, lambda actor: {
        "group": flow_cases.add_group(flow_id, body.get("name"), by=actor["name"])}, status=201)


@router.post("/flows/{flow_id}/test-case-groups/assign")
def post_flow_case_group_assign(flow_id: str, request: Request, body: dict = Body(...)):
    return _flow_case_write(flow_id, request, body, lambda actor: flow_cases.assign(flow_id, body, by=actor["name"]))


# The path calls a case group ``case_group_id``: the access check reads a ``group_id`` as a Flow.
@router.patch("/flows/{flow_id}/test-case-groups/{case_group_id}")
def patch_flow_case_group(flow_id: str, case_group_id: str, request: Request, body: dict = Body(...)):
    return _flow_case_write(flow_id, request, body, lambda actor: {
        "group": flow_cases.rename_group(flow_id, case_group_id, body.get("name"), by=actor["name"])})


@router.delete("/flows/{flow_id}/test-case-groups/{case_group_id}")
def delete_flow_case_group(flow_id: str, case_group_id: str, request: Request):
    return _flow_case_write(flow_id, request, {}, lambda actor: flow_cases.delete_group(flow_id, case_group_id))


# ── runs ───────────────────────────────────────────────────────────────────────────────────────────────────────────

def _start(scenario: dict, doc: dict, case_ids, request: Request, body: dict, *, open_cases: bool = False):
    """Who calls is checked before anything is read, measured or written (the open cases too)."""
    auth = _auth(request)
    actor = _actor(auth, doc, need=_WRITE, permission=_RUN, card=_execution,
                   external=bool((body or {}).get("external")))
    with graph_source_hooks.write_session():
        _writable(auth)
        runs = service.start_runs(scenario, case_ids, actor, idempotency_key=_key(request, body),
                                  token=_token(auth), locale=request.headers.get("x-locale") or "ko",
                                  open_cases_only=open_cases)
    return JSONResponse(status_code=202, content={"ok": True, "runs": runs})


@router.post("/test-cases/{case_id}/runs")
def post_case_run(case_id: str, request: Request, body: dict = Body(default={})):
    def call():
        case, scenario, doc = _of_case(case_id)
        return _start(scenario, doc, [case["case_id"]], request, body)
    return _answer(call)


@router.post("/test-cases/{case_id}/result")
def post_case_result(case_id: str, request: Request, body: dict = Body(...)):
    """A person records a code case as broken (``state: "broken"``, ``broken_reason``) without running it. An AI, a chat
    or an external submission, and any other result, are refused (``code_case_server_only``)."""
    def call():
        case, scenario, doc = _of_case(case_id)
        auth = _auth(request)
        actor = _actor(auth, doc, need=_WRITE, permission=_RUN, card=_execution,
                       external=bool((body or {}).get("external")))
        _text_gate(request, auth, body)
        with graph_source_hooks.write_session():
            _writable(auth)
            run = service.record_code_broken(scenario, case["case_id"], body or {}, actor,
                                             idempotency_key=_key(request, body))
        return {"ok": True, "run": run}
    return _answer(call)


@router.post("/test-scenarios/{scenario_id}/runs")
def post_scenario_runs(scenario_id: str, request: Request, body: dict = Body(default={})):
    """Several cases at once: ``case_ids``, or ``open_cases: true`` for every case a self-check would send back."""
    def call():
        scenario, doc = _scenario(scenario_id)
        return _start(scenario, doc, (body or {}).get("case_ids"), request, body,
                      open_cases=bool((body or {}).get("open_cases")))
    return _answer(call)


@router.post("/test-case-runs/{exec_id}/result")
def post_run_result(exec_id: str, request: Request, body: dict = Body(...)):
    """A manual case run's result. A code case run is refused (``code_case_server_only``): only the server ends
    it. The run's starter records it (the execution AI the runs its token or card attempt started, an external
    submission its own external run), a person with the document permission any run (``service.owns``)."""
    def call():
        run, _, doc = _of_run(exec_id)
        auth = _auth(request)
        actor = _actor(auth, doc, need=_WRITE, permission=_RUN, card=_execution,
                       external=bool((body or {}).get("external")))
        _text_gate(request, auth, body)
        with graph_source_hooks.write_session():
            _writable(auth)
            finished = service.record_result(run, body or {}, actor, idempotency_key=_key(request, body),
                                             token=_token(auth))
        return run_routes._note_test_record(auth, doc["doc_id"], "results", JSONResponse(
            status_code=200, content={"ok": True, "run": finished}))
    return _answer(call)


@router.post("/test-case-runs/{exec_id}/cancel")
def post_run_cancel(exec_id: str, request: Request):
    def call():
        run, _, doc = _of_run(exec_id)
        auth = _auth(request)
        _actor(auth, doc, need=_WRITE, permission=_RUN, card=_execution)
        _writable(auth)
        return {"ok": True, "run": service.cancel_run(run)}
    return _answer(call)


# ── evidence ───────────────────────────────────────────────────────────────────────────────────────────────────────

def _flow_of_run(request: Request) -> Optional[dict]:
    run = store.get_run(request.path_params["exec_id"])
    return service.anchor_of(service.scenario_or_404(run["scenario_id"])) if run else None


@router.post("/test-case-runs/{exec_id}/evidence")
@of_flow(_flow_of_run)
def post_run_evidence(exec_id: str, request: Request, file: UploadFile = File(...), kind: str = Form(...),
                      external: bool = Form(False), idempotency_key: Optional[str] = Form(None)):
    def call():
        run, _, doc = _of_run(exec_id)
        auth = _auth(request)
        actor = _actor(auth, doc, need=_WRITE, permission=_UPDATE, card=_execution, external=external)
        _text_gate(request, auth, {"filename": file.filename, "kind": kind})
        _writable(auth)
        from flowgate.workspace.document.attachments import upload_limit
        limit = upload_limit.get_max_bytes()
        data = file.file.read(limit + 1)
        if len(data) > limit:
            return JSONResponse(status_code=413, content={"error": "ATTACHMENT_TOO_LARGE", "limit_bytes": limit})
        row = service.upload_evidence(run, filename=file.filename or "evidence", data=data, kind=kind, actor=actor,
                                      idempotency_key=_key(request, {"idempotency_key": idempotency_key}),
                                      token=_token(auth))
        return run_routes._note_test_record(auth, doc["doc_id"], "evidence", JSONResponse(
            status_code=201, content={"ok": True, "evidence": row}))
    return _answer(call)


@router.get("/test-case-runs/{exec_id}/evidence")
def get_run_evidence(exec_id: str, request: Request):
    def call():
        run, _, doc = _of_run(exec_id)
        _actor(_auth(request), doc, need=_VIEW, permission=_READ, card=_reader)
        return {"ok": True, "exec_id": exec_id, "evidence": store.list_run_evidence(exec_id)}
    return _answer(call)


def _evidence(evidence_id: str, request: Request, *, need: str = _VIEW, permission: str = _READ, card=_reader):
    evidence = store.get_evidence(evidence_id)
    if evidence is None:
        raise _Stop(JSONResponse(status_code=404, content={"error": "evidence_not_found"}))
    _, doc = _scenario(evidence["scenario_id"])
    actor = _actor(_auth(request), doc, need=need, permission=permission, card=card)
    return evidence, actor


@router.get("/test-case-evidence/{evidence_id}/download")
def download_evidence(evidence_id: str, request: Request):
    def call():
        evidence, _ = _evidence(evidence_id, request)
        path, meta = service.evidence_file(evidence)
        return FileResponse(path, media_type=meta["media_type"], headers=meta["headers"])
    return _answer(call)


@router.get("/test-case-evidence/{evidence_id}/preview")
def preview_evidence(evidence_id: str, request: Request):
    def call():
        evidence, _ = _evidence(evidence_id, request)
        return {"ok": True, **service.preview_evidence(evidence)}
    return _answer(call)


@router.post("/test-case-evidence/{evidence_id}/delete-request")
def post_evidence_delete_request(evidence_id: str, request: Request):
    """A person asks to delete an evidence file (AI and chat tokens may not): an evidence delete request a person
    decides in the Flow's chat (``POST /evidence-delete-requests/{request_id}/decision``)."""
    def call():
        auth = _auth(request)
        if not auth.get("_is_user_jwt"):
            raise _Stop(JSONResponse(status_code=403, content={"error": "user_session_required"}))
        evidence, actor = _evidence(evidence_id, request, need=_WRITE, permission=_UPDATE, card=None)
        _writable(auth)
        return {"ok": True, **service.request_evidence_delete(evidence, actor)}
    return _answer(call)


# ── reviews ────────────────────────────────────────────────────────────────────────────────────────────────────────

def _without_notes(results):
    """A verdict keeps no note (a fail's reason is a remark on its case): a note still sent is dropped before the
    encoding gate, so it is neither judged, stored nor a reason to refuse the verdicts."""
    if not isinstance(results, list):
        return results
    return [{key: value for key, value in item.items() if key != "note"} if isinstance(item, dict) else item
            for item in results]


@router.post("/test-scenarios/{scenario_id}/reviews")
def post_reviews(scenario_id: str, request: Request, body: dict = Body(...)):
    """Verdicts on cases: ``results: [{case_id, exec_id | null, verdict}]`` (3.3); a fail's reason is a remark (a
    ``note`` sent is dropped unread)."""
    def call():
        scenario, doc = _scenario(scenario_id)
        auth = _auth(request)
        actor = _actor(auth, doc, need=_WRITE, permission=_UPDATE, card=_review)
        sent = {**(body or {}), "results": _without_notes((body or {}).get("results"))}
        _text_gate(request, auth, sent)
        with graph_source_hooks.write_session():
            _writable(auth, "case_review", report=True)
            claim = None
            if actor["kind"] == "ai" and not actor["card"]:
                approved = (scenario, sent["results"], auth.get("ai_run_id"))
                self_check_requests.approvals(*approved)
                claim = functools.partial(self_check_requests.claim, *approved)
            rows = service.record_reviews(scenario, sent["results"],
                                          reviewer_kind="human" if actor["kind"] == "human" else "ai",
                                          reviewer_name=actor["name"],
                                          review_round_ref=(body or {}).get("review_round_ref"), claim=claim)
        from flowgate.flow.card.settings.review import assigned_entries  # noqa: PLC0415
        assigned_entries.approve_passed(doc["doc_id"])      # a card stopped on broken cases that all passed now
        return {"ok": True, "reviews": rows}
    return _answer(call)


# ── remarks ────────────────────────────────────────────────────────────────────────────────────────────────────────

def _remark_writable(auth: dict) -> None:
    """A review token's remark is part of its review (the same gate as its verdicts); any other caller's is a write."""
    if auth.get("action_scope") in REVIEW_SCOPES:
        _writable(auth, "case_review", report=True)
    else:
        _writable(auth)


@router.get("/test-cases/{case_id}/remarks")
def get_case_remarks(case_id: str, request: Request):
    def call():
        case, scenario, doc = _of_case(case_id)
        _actor(_auth(request), doc, need=_VIEW, permission=_READ, card=_reader)
        return {"ok": True, "remarks": service.list_remarks(scenario, case)}
    return _answer(call)


@router.post("/test-cases/{case_id}/remarks")
def post_case_remark(case_id: str, request: Request, body: dict = Body(...)):
    def call():
        case, scenario, doc = _of_case(case_id)
        auth = _auth(request)
        # the review AI points at a wrong case with a remark (no verdict); the execution AI answers it
        actor = _actor(auth, doc, need=_WRITE, permission=_UPDATE, card=_reader)
        _text_gate(request, auth, body)
        with graph_source_hooks.write_session():
            _remark_writable(auth)
            remark = service.add_remark(scenario, case, body or {}, author_kind="human" if actor["kind"] == "human"
                                        else "ai", author_name=actor["name"])
        return JSONResponse(status_code=201, content={"ok": True, "remark": remark})
    return _answer(call)


@router.patch("/test-case-remarks/{remark_id}")
def patch_case_remark(remark_id: str, request: Request, body: dict = Body(...)):
    def call():
        scenario_id = service.remark_scenario(remark_id)
        if not scenario_id:
            raise _Stop(JSONResponse(status_code=404, content={"error": "remark_not_found"}))
        _, doc = _scenario(scenario_id)
        auth = _auth(request)
        actor = _actor(auth, doc, need=_WRITE, permission=_UPDATE, card=_reader)
        _text_gate(request, auth, body)
        with graph_source_hooks.write_session():
            _remark_writable(auth)
            remark = service.update_remark(remark_id, body or {}, resolved_by=actor["name"])
        return {"ok": True, "remark": remark}
    return _answer(call)
