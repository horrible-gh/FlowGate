"""Self-check of test cases by the chat AI that carried them out. Mounted under ``/api/v1``.

AI side (Bearer = the live chat run's own token; execute and edit modes)::

    POST /case-self-checks                          {"scenario_id", "case_ids", "wait_seconds"?}
    GET  /case-self-checks/{request_id}?wait=       keep waiting for the decision

User side (session)::

    POST /case-self-checks/{request_id}/decision    {"decision": "approve"|"reject"}

An approved request lets that run judge each named case once with ``POST /test-scenarios/{scenario_id}/reviews``.
"""
from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Body, Depends, Query, Request
from fastapi.responses import JSONResponse

from flowgate.ai.source.auth_outbound import is_chat_token, verify_bearer
from flowgate.flow.card.scenario import routes as scenario_routes
from flowgate.interaction.chat.runtime import case_self_check
from flowgate.interaction.chat.session import backends
from flowgate.interaction.chat.session import contracts as c

router = APIRouter(tags=["CaseSelfChecks"])

get_current_user = backends.current_user_dependency()


def _answer(call):
    """The scenario routes' answer; a refusal of the chat run is one of the conversation contract."""
    def answered():
        try:
            return call()
        except c.ConversationError as exc:
            return JSONResponse(status_code=exc.status, content=c.error_body(exc.code, exc.message))
    return scenario_routes._answer(answered)


def _worker(request: Request) -> tuple[dict, Optional[dict]]:
    auth = verify_bearer(request)
    if isinstance(auth, JSONResponse):
        raise scenario_routes._Stop(auth)
    if not is_chat_token(auth):
        raise c.ConversationError(403, case_self_check.ERR_FORBIDDEN, "a live AI chat run token is required")
    return auth, backends.get_run_record(str(auth.get("ai_run_id") or ""))


@router.post("/case-self-checks")
def create_case_self_check(request: Request, body: dict = Body(...)):
    def call():
        auth, run = _worker(request)
        scenario, doc = scenario_routes._scenario(str(body.get("scenario_id") or ""))
        # what a verdict of this chat needs, so an approval is never asked for in vain
        scenario_routes._actor(auth, doc, need=scenario_routes._WRITE, permission=scenario_routes._UPDATE, card=None)
        return case_self_check.create(run or {}, auth, scenario, body.get("case_ids"),
                                      body.get("wait_seconds", c.CLI_WAIT_DEFAULT_SEC))
    return _answer(call)


@router.get("/case-self-checks/{request_id}")
def read_case_self_check(request_id: str, request: Request, wait: Optional[str] = Query(default=None)):
    def call():
        auth, run = _worker(request)
        return case_self_check.read(case_self_check.live_run(auth, run), request_id,
                                    wait if wait is not None else c.CLI_WAIT_DEFAULT_SEC)
    return _answer(call)


@router.post("/case-self-checks/{request_id}/decision")
def decide_case_self_check(request_id: str, body: Optional[dict[str, Any]] = Body(default=None),
                           user=Depends(get_current_user)):
    def call():
        return {"ok": True, "request": case_self_check.public(
            case_self_check.decide(request_id, user, (body or {}).get("decision")))}
    return _answer(call)
