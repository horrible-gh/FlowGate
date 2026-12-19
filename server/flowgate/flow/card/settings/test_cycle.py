"""A test card's cycle, the same as a work card's.

The instruction AI writes the brief. The result stage's opening secures the card's scenario (``secure_scenario``): its
anchor TS is the stage's document and its cases, runs and reviews live in the scenario tables. The execution AI
registers and runs the cases through the scenario API; the anchor's body is never written (``scenario_is_api_only``).

When the execution AI ends, the self-check returns the work to it while a required case is not done on the
current source. A return is no review and spends no review count; the card's ``restart`` bounds the returns. Once
every required case is done, the scenario goes to the review AI. The review AI writes each case's result (pass / fail).
A rejection goes to the execution AI's rework, and a spent review count approves as a work card does
(``review.assigned``). No report (TSR) is written.

An attempt opened before this cycle (its plan's result is a TSR) keeps its old path.
"""
from __future__ import annotations

import json
import logging
from typing import Optional

_log = logging.getLogger(__name__)

RESULT_TYPE = "TS"                      # the plan's result: the scenario itself
SELF_CHECK = "self_check"               # the job flag of a request the self-check returned
SELF_CHECK_FAILED = "test_self_check_failed"
UNLIMITED = -1


def direct_plan(plan: Optional[dict]) -> bool:
    """The plan is this cycle's: no instruction stage, the scenario as the result."""
    return bool(plan) and not plan.get("instruction_type") and plan.get("result_type") == RESULT_TYPE


def direct_attempt(attempt_id: Optional[str]) -> bool:
    from flowgate.flow.card.settings.stages import assignment as stages  # noqa: PLC0415 — the stages use this module
    return direct_plan(stages.stage_plan(attempt_id))


SCENARIO_API_ONLY = "scenario_is_api_only"


def scenario_of(doc: Optional[dict]) -> Optional[dict]:
    """The scenario ``doc`` anchors, else None (a TS of the document era: the document path below)."""
    from flowgate.delivery.verify.repository import scenario_store  # noqa: PLC0415
    return scenario_store.scenario_of_anchor(doc)


def secure_scenario(ctx, node: dict, by: Optional[str]) -> Optional[str]:
    """The result stage's opening: the card's scenario secured in the step's own guard, its anchor's doc id. None:
    the scenario line holds a TS written in the document era (the migration moves it); that attempt keeps the
    document path."""
    from fastapi import HTTPException  # noqa: PLC0415
    from flowgate.flow.card.scenario import service  # noqa: PLC0415
    try:
        return service.ensure_scenario_held(ctx.flow_id, node, by=by)["anchor_doc_id"]
    except HTTPException as exc:
        if exc.status_code == 409 and (exc.detail or {}).get("error") == "scenario_document_written":
            return None
        raise


def new_scenario_refusal(token_rec: Optional[dict]) -> Optional[dict]:
    """A TS new document asked with a test card's token whose card keeps a scenario (mapped to the card, or bound
    to its anchor): refused as ``SCENARIO_API_ONLY``, ``{scenario_id, node_key}``. None: not such a token."""
    from flowgate.delivery.verify.repository import scenario_store  # noqa: PLC0415
    from flowgate.infra.db.connection import get_store  # noqa: PLC0415
    from flowgate.workspace.document.repository import documents  # noqa: PLC0415
    token_rec = token_rec or {}
    flow_id = token_rec.get("group_id")
    if not token_rec.get("token_id") or not flow_id:
        return None
    rows = get_store()._fetch_all("SELECT node_key FROM graph_run_token_map WHERE token_id = ?",
                                  [token_rec["token_id"]]) or []
    found = [scenario_store.get_scenario_for_card(flow_id, row["node_key"]) for row in rows]
    if token_rec.get("doc_ref"):
        found.append(scenario_store.scenario_of_anchor(documents.get_by_id(token_rec["doc_ref"])))
    scenario = next((row for row in found if row), None)
    return None if scenario is None else {"scenario_id": scenario["scenario_id"], "node_key": scenario["node_key"]}


def record_approval(doc_id: str, cause: str, approved_by: Optional[str], *, run_id: Optional[str] = None,
                    node_key: Optional[str] = None, attempt_id: Optional[str] = None,
                    revision_no: Optional[int] = None) -> Optional[dict]:
    """A card completion of a scenario anchor was written: the scenario's approval snapshot, in the same
    transaction (``approval_kind``). None: not an anchor."""
    from flowgate.workspace.document.repository import documents  # noqa: PLC0415
    scenario = scenario_of(documents.get_by_id(doc_id))
    if scenario is None:
        return None
    from flowgate.flow.card.scenario import service  # noqa: PLC0415
    kind = approval_kind(cause, run_id=run_id, node_key=node_key, attempt_id=attempt_id, doc_id=doc_id,
                         revision_no=revision_no)
    return service.record_approval(scenario, approval_kind=kind, approved_by=approved_by)


def approval_kind(cause: str, *, run_id: Optional[str], node_key: Optional[str], attempt_id: Optional[str],
                  doc_id: str, revision_no: Optional[int]) -> str:
    """``review_pass`` for a passed review. An AI result approved without a pass (``no_review_submitted``) is
    ``review_exhausted_continue`` only when the review count's exhaustion decision (``review.exhaustion``) names this
    result and revision in the attempt, else ``no_review`` (the card has no review). ``human`` otherwise."""
    if cause == "ai_review_passed":
        return "review_pass"
    if cause != "no_review_submitted":
        return "human"
    if not run_id or not node_key:
        return "no_review"
    from flowgate.flow.card.settings.review import exhaustion  # noqa: PLC0415
    decided = exhaustion.records(run_id, node_key, attempt_id, exhaustion.DECIDED)
    return "review_exhausted_continue" if any(
        row.get("doc_id") == doc_id and (revision_no is None or int(row.get("revision_no") or 0) == int(revision_no))
        for row in decided) else "no_review"


def scenario_only(doc: Optional[dict]) -> bool:
    """``doc`` is a test card's scenario and no attempt of the old path (a TSR plan) is running it: its case runs
    write no report. A TS on no card (a v0.1 document) keeps its report."""
    if not doc or str(doc.get("type_code") or "").upper() != "TS" or not doc.get("group_id"):
        return False
    from flowgate.flow.card.documents import lines as card_lines  # noqa: PLC0415
    from flowgate.flow.card.settings.stages import assignment as stages  # noqa: PLC0415
    from flowgate.flow.graph.store import run_store  # noqa: PLC0415
    flow_id = doc["group_id"]
    keys = card_lines.node_keys_showing(flow_id, doc["doc_id"])
    if not keys:
        return False
    run = run_store.active_run(flow_id)
    if run:
        for key in keys:
            attempt = run_store.active_attempt_id(run["run_id"], key)
            plan = stages.stage_plan(attempt) if attempt else None
            if plan and plan.get("result_type") == "TSR":
                return False
    return True


def on_test_card(doc: Optional[dict]) -> bool:
    """``doc`` is a scenario a test card holds: no report (TSR) is written for it, whatever plan the running attempt
    has. A TS on no card (a v0.1 document) keeps its report."""
    if not doc or str(doc.get("type_code") or "").upper() != "TS" or not doc.get("group_id"):
        return False
    from flowgate.flow.card.documents import lines as card_lines  # noqa: PLC0415
    return bool(card_lines.node_keys_showing(doc["group_id"], doc["doc_id"]))


BASIS_UNCONFIRMED = "basis_unconfirmed"    # a done case's source could not be placed on the source now


def _live_basis_id(doc: dict, record: Optional[dict]) -> Optional[str]:
    """The Basis id of the source now, measured against the record's. None: not confirmed — no record, a record with
    no Basis, a measurement that failed, a verdict neither valid nor stale (unverifiable / unchecked), or a stale one
    with no live Basis (an outdated Basis). The self-check never takes a case it cannot place on the source now as
    done (``open_cases``): a None here is never "nothing is stale"."""
    if record is None:
        return None
    from flowgate.delivery.verify.runs import basis as test_basis  # noqa: PLC0415
    from flowgate.delivery.verify.runs import spec as test_spec  # noqa: PLC0415
    meta = test_spec.load_result_meta(record.get("result_meta"))
    basis = meta.get("test_basis") or ({"basis_id": meta["basis_id"]} if meta.get("basis_id") else None)
    if not basis:
        return None
    try:
        judged = test_basis.verdict(doc, basis)
    except Exception:  # noqa: BLE001 — a source that cannot be measured confirms nothing
        _log.warning("self-check basis not measured doc=%s", doc.get("doc_id"), exc_info=True)
        return None
    if judged.get("state") not in (test_basis.VALID, test_basis.STALE):
        return None
    return judged.get("live_basis_id") or None


NO_CASES = "scenario_no_cases"             # a scenario with no active case: never a result, never a pass


def open_cases(doc: dict) -> list[dict]:
    """The self-check: the required cases not done (done or skipped) on the current source, in the
    scenario's order. A case done on another source counts as not done, and so does a done case whose source cannot
    be confirmed (``_live_basis_id`` None: ``basis_unconfirmed``) — it never goes to the review on an unknown source.
    A scenario with no active case returns one ``NO_CASES`` entry: the execution AI registers and runs cases first."""
    scenario = scenario_of(doc)
    if scenario is not None:
        from flowgate.delivery.verify.repository import scenario_store  # noqa: PLC0415
        from flowgate.flow.card.scenario import service  # noqa: PLC0415
        if not scenario_store.list_cases(scenario["scenario_id"]):
            return [{"case_id": NO_CASES, "scenario_case_id": None, "execution": "not_run", "stale": False,
                     "reason": NO_CASES}]
        return [{"case_id": row["case_label"], "scenario_case_id": row["case_id"], "execution": row["run_state"],
                 "stale": row["run_state"] == service.RERUN, "reason": row["rerun_reason"]}
                for row in service.open_cases(scenario)]
    from flowgate.delivery.verify.runs import spec as test_spec  # noqa: PLC0415
    from flowgate.delivery.verify.runs import spec_results  # noqa: PLC0415
    record, rows = spec_results.current_case_rows(doc)
    live = _live_basis_id(doc, record)
    out = []
    for row in rows:
        if not row.get("required"):
            continue
        done = row.get("execution") in ("done", "skipped")
        if not done:
            out.append({"case_id": row["case_id"], "execution": "not_run", "stale": False})
        elif live is None:
            out.append({"case_id": row["case_id"], "execution": row.get("execution"), "stale": True,
                        "reason": BASIS_UNCONFIRMED})
        elif test_spec.case_basis_stale(row, live):
            out.append({"case_id": row["case_id"], "execution": row.get("execution"), "stale": True})
    return out


# ── the review AI's verdict comes after a result for every case ──
CASE_REVIEWS_MISSING = "case_reviews_missing"      # a case of the scenario has no result written
CASE_REVIEW_FAILED = "case_review_failed"          # a pass verdict over a required case whose result is fail
CASE_RUN_STALE = "case_run_stale"                  # a pass verdict over a required case that needs a new run
_JUDGED = ("pass", "fail")
_SCENARIO_JUDGED = ("pass", "fail", "fail_no_run")


def verdict_refusal(doc: Optional[dict], verdict: Optional[str]) -> Optional[dict]:
    """Why the review verdict ``verdict`` on ``doc`` is refused, or None. Only a test card's scenario in the card's own
    cycle (``scenario_only``) is judged: its review AI writes a result (pass / fail) for every case of the current
    scenario before a ``pass`` or ``issues`` verdict (``case-reviews``). A case left without one — not run included —
    refuses the verdict (``CASE_REVIEWS_MISSING``), and a ``pass`` over a required case whose result is fail is refused
    too (``CASE_REVIEW_FAILED``). A ``hold`` (a person decides) is never refused here. ``{"code", "cases"}``."""
    if verdict not in ("pass", "issues"):
        return None
    scenario = scenario_of(doc)
    if scenario is not None:
        return _scenario_refusal(scenario, verdict)
    if not scenario_only(doc):
        return None
    from flowgate.delivery.verify.runs import spec_results  # noqa: PLC0415
    _record, rows = spec_results.current_case_rows(doc)
    missing = [{"case_id": row["case_id"], "required": bool(row.get("required")),
                "execution": row.get("execution") or "not_run"}
               for row in rows if row.get("review_result") not in _JUDGED]
    if missing:
        return {"code": CASE_REVIEWS_MISSING, "cases": missing}
    failed = [{"case_id": row["case_id"], "review_note": row.get("review_note") or ""}
              for row in rows if row.get("required") and row.get("review_result") == "fail"]
    if verdict == "pass" and failed:
        return {"code": CASE_REVIEW_FAILED, "cases": failed}
    return None


def _scenario_refusal(scenario: dict, verdict: str) -> Optional[dict]:
    """``verdict_refusal`` over the scenario's current state (3.3), the source measured: a pass over no active case
    (``NO_CASES``; issues sends it back), an active case with no current review (a no-run fail counts as one), then
    for a pass a required case whose review fails or that needs a new run. ``reviews`` names the route the reviews
    are written through."""
    from flowgate.delivery.verify.repository import scenario_store  # noqa: PLC0415
    from flowgate.flow.card.scenario import service  # noqa: PLC0415
    cases = scenario_store.list_cases(scenario["scenario_id"])
    states = service.case_states(scenario, cases, measure=True)
    path = f"/flowgate/api/v1/test-scenarios/{scenario['scenario_id']}/reviews"
    if not cases:
        return {"code": NO_CASES, "cases": [], "reviews": path} if verdict == "pass" else None

    def listed(keep) -> list[dict]:
        return [{"case_id": case["case_label"], "scenario_case_id": case["case_id"],
                 "required": bool(case.get("required")), "execution": states[case["case_id"]]["run_state"],
                 "review_note": (states[case["case_id"]].get("review") or {}).get("note") or ""}
                for case in cases if keep(case, states[case["case_id"]])]

    found = listed(lambda case, state: state["review_result"] not in _SCENARIO_JUDGED)
    if found:
        return {"code": CASE_REVIEWS_MISSING, "cases": found, "reviews": path}
    if verdict != "pass":
        return None
    for code, keep in ((CASE_REVIEW_FAILED, lambda state: state["review_result"] in ("fail", "fail_no_run")),
                       (CASE_RUN_STALE, lambda state: state["run_state"] == service.RERUN)):
        found = listed(lambda case, state, keep=keep: bool(case.get("required")) and keep(state))
        if found:
            return {"code": code, "cases": found, "reviews": path}
    return None


def returns_used(attempt_id: str) -> int:
    """The self-check returns the attempt already made (its result requests flagged ``SELF_CHECK``)."""
    from flowgate.infra.db.connection import get_store  # noqa: PLC0415
    rows = get_store()._fetch_all(
        "SELECT request_json FROM graph_attempt_runs WHERE attempt_id = ? AND kind = 'write' "
        "AND assignment_stage = 'result'", [attempt_id]) or []
    used = 0
    for row in rows:
        try:
            job = (json.loads(row.get("request_json") or "{}") or {}).get("job") or {}
        except (TypeError, ValueError):
            continue
        used += 1 if job.get(SELF_CHECK) else 0
    return used


def return_limit(flow_id: str, node_key: str) -> int:
    """The card's ``restart`` bounds the self-check returns (-1: no bound)."""
    from flowgate.flow.card.settings import fields, repository  # noqa: PLC0415
    try:
        stored = repository.values(flow_id, node_key) or {}
    except Exception:  # noqa: BLE001 — unreadable settings: the default
        stored = {}
    value = stored.get("restart", fields.DEFAULT_RESTART_COUNT)
    return value if type(value) is int else fields.DEFAULT_RESTART_COUNT


def may_return(flow_id: str, node_key: str, attempt_id: str) -> bool:
    limit = return_limit(flow_id, node_key)
    return limit == UNLIMITED or returns_used(attempt_id) < limit


def self_check_case_ids(job: Optional[dict]) -> list[str]:
    """The cases a returned request names (empty: not a self-check return)."""
    value = (job or {}).get(SELF_CHECK)
    return [str(c) for c in value] if isinstance(value, list) else []
