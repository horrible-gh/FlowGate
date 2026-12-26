"""The self-check of a chat AI: it may judge test cases it carried out once a person approved its request.

A person and a card's review AI judge cases without one. A chat AI names the cases first (``requested_cases``); its
request is made and decided by the chat (``interaction.chat.runtime.case_self_check``). An approval gives one verdict
per named case, on the run it was asked for. ``approvals`` refuses verdicts without one before they are looked at;
``claim`` looks again and takes them in the transaction that records the verdicts, so a refused or lost verdict uses
up no approval and a run takes one self-check verdict however many approvals it has.
"""
from __future__ import annotations

from typing import Optional

from flowgate.delivery.verify.repository import case_self_checks as db
from flowgate.delivery.verify.repository import scenario_store as store
from flowgate.flow.card.scenario import service
from flowgate.infra.db.connection import after_commit

REQUEST_URL = "/flowgate/api/v1/case-self-checks"
EVENT = "case_self_check_updated"

REQUIRED = "case_self_check_required"
NOT_REQUESTABLE = "case_self_check_not_requestable"

# Why a case cannot be asked for or judged.
NOT_IN_SCENARIO, BROKEN, JUDGED = "not_in_scenario", "broken", "judged"
NOT_APPROVED, WAITING, REJECTED, RERUN, USED = "not_approved", "waiting", "rejected", "rerun", "used"


def requested_cases(scenario: dict, case_ids: object) -> list[dict]:
    """The cases of a request with the run each is asked for. Refused, naming every case that is not carried out
    (``done`` or ``skipped``) and waiting for a verdict."""
    if not isinstance(case_ids, list) or not case_ids or not all(isinstance(one, str) and one for one in case_ids):
        raise service.refuse(422, "case_ids_required")
    active = {case["case_id"]: case for case in store.list_cases(scenario["scenario_id"])}
    wanted = list(dict.fromkeys(case_ids))
    states = service.case_states(scenario, [active[one] for one in wanted if one in active], measure=True)
    refused = []
    for one in wanted:
        reason = _unrequestable(states[one]) if one in active else NOT_IN_SCENARIO
        if reason:
            refused.append({"case_id": one, "case_label": active[one]["case_label"] if one in active else None,
                            "reason": reason})
    if refused:
        raise service.refuse(409, NOT_REQUESTABLE, cases=refused)
    return [{"case_id": one, "case_label": active[one]["case_label"], "exec_id": states[one]["exec_id"]}
            for one in wanted]


def _unrequestable(state: dict) -> Optional[str]:
    if service.left_broken(state):
        return BROKEN
    if state["run_state"] not in ("done", "skipped"):
        return state["run_state"]
    return None if state["review_result"] == service.REVIEW_WAITING else JUDGED


def approvals(scenario: dict, results: object, ai_run_id: Optional[str]) -> list[tuple[dict, dict]]:
    """``(request, result)`` for every case in ``results``: the approved request of the chat run ``ai_run_id`` that
    covers its verdict. Refused, naming every case without one. A result list that is empty or no list is left to the
    refusal of the verdicts themselves."""
    if not isinstance(results, list) or not results:
        return []
    asked = db.list_for_run(ai_run_id, scenario["scenario_id"]) if ai_run_id else []
    covered, refused = [], []
    for result in results:
        result = result if isinstance(result, dict) else {}
        found, reason = _approval(asked, result)
        if reason:
            refused.append({"case_id": result.get("case_id"), "reason": reason})
        else:
            covered.append((found, result))
    if refused:
        raise _required(scenario, refused)
    return covered


def claim(scenario: dict, results: object, ai_run_id: Optional[str]) -> None:
    """Take the approved verdict of every case in ``results``, all or none. Runs in the transaction that records the
    verdicts, after it holds their runs (``service.record_reviews``): what another request stored by then is seen,
    and a rollback gives the approvals back. The chat shows the verdicts once they are committed."""
    covered = approvals(scenario, results, ai_run_id)
    refused = [{"case_id": result["case_id"], "reason": USED} for request, result in covered
               if not db.claim_verdict(request["request_id"], result["case_id"], result["exec_id"], result["verdict"])]
    if refused:
        raise _required(scenario, refused)
    request_ids = list(dict.fromkeys(request["request_id"] for request, _ in covered))
    after_commit(lambda: [announce(db.get(one)) for one in request_ids])


def _required(scenario: dict, refused: list[dict]) -> Exception:
    return service.refuse(
        403, REQUIRED, cases=refused,
        message="A chat AI judges a case only with an approved self-check. Ask for one only when the user told you to "
                "judge the cases yourself.",
        request={"method": "POST", "url": REQUEST_URL,
                 "body": {"scenario_id": scenario["scenario_id"],
                          "case_ids": [one["case_id"] for one in refused if one["case_id"]]}})


def _approval(asked: list[dict], result: dict) -> tuple[Optional[dict], Optional[str]]:
    """The approved request that covers this verdict, or why none does (as the newest request of the case tells)."""
    reason = NOT_APPROVED
    if result.get("verdict") not in store.VERDICTS:
        return None, reason
    for request in asked:
        item = next((one for one in request["items"] if one["case_id"] == result.get("case_id")), None)
        if item is None:
            continue
        if request["status"] == db.PENDING:
            reason = WAITING
        elif request["status"] == db.REJECTED:
            reason = REJECTED
        elif request["status"] != db.APPROVED or request["ended_at"]:
            reason = NOT_APPROVED
        elif item["verdict"]:
            reason = USED
        elif item["exec_id"] != result.get("exec_id"):
            reason = RERUN
        elif store.list_run_reviews(item["exec_id"]):
            reason = JUDGED
        else:
            return request, None
    return None, reason


def announce(row: Optional[dict]) -> None:
    """Tell the open chat screens to read the request again. Never fails the change it follows."""
    if not row:
        return
    try:
        from flowgate.delivery.gate.merge import review as git_service

        git_service._emit(EVENT, row["project_id"], row["group_id"], {
            "project_id": row["project_id"], "group_id": row["group_id"], "doc_id": row["doc_id"],
            "ai_run_id": row["ai_run_id"], "request_id": row["request_id"], "status": row["status"]})
    except Exception:  # noqa: BLE001 -- a screen that missed it reads the request at its next read
        pass
