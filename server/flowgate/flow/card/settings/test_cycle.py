"""A test card's cycle, the same as a work card's.

The instruction AI writes the brief. The result stage's opening secures the card's scenario (``secure_scenario``): its
anchor TS is the stage's document and its cases, runs and reviews live in the scenario tables. The execution AI
registers and runs the cases through the scenario API; the anchor's body is never written (``scenario_is_api_only``).

When the execution AI ends, the self-check returns the work to it while a case is not done (or skipped) on the
current source; a pass given on another source stands and is not returned. A return is no review and spends no review
count; the card's ``restart`` bounds the returns. Once every case is done or skipped, the scenario goes to the review
AI. The review AI writes each case's result (pass / fail) or, on a case that is itself wrong, a remark and no result.
Every case judged approves, fail results included (the code is fixed in a later card or a chat); an open remark sends
the work back to the execution AI's rework, which fixes or removes the case. A spent review count approves as a work
card does (``review.assigned``). No report (TSR) is written.

An attempt opened before this cycle (its plan's result is a TSR) keeps its old path.
"""
from __future__ import annotations

import json
import logging
from typing import Optional

import sqlalchemy as sa

from flowgate.infra.db import tables
from flowgate.shared.ai_run_ports import CASE_REMARKS_OPEN, CASE_REVIEWS_MISSING, NO_CASES, SCENARIO_API_ONLY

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


def scenario_of(doc: Optional[dict]) -> Optional[dict]:
    """The scenario ``doc`` anchors, else None (a TS of the document era: the document path below)."""
    from flowgate.delivery.verify.repository import scenario_store  # noqa: PLC0415
    return scenario_store.scenario_of_anchor(doc)


def card_of_scenario(doc: Optional[dict]) -> Optional[dict]:
    """The test card (kind ``test``) that holds the TS ``doc``: ``{doc_id, flow_id, node_key, scenario_id}``, the
    scenario id None while the card has no scenario yet. The scenario ``doc`` anchors names its card; otherwise the
    test cards whose lines show ``doc`` (a TS written in the document era, or the empty TS a placement made). None for
    any other document, and for a TS on no card (a v0.1 document)."""
    if not doc or str(doc.get("type_code") or "").upper() != "TS" or not doc.get("doc_id"):
        return None
    from flowgate.delivery.verify.repository import scenario_store  # noqa: PLC0415
    scenario = scenario_store.scenario_of_anchor(doc)
    if scenario is not None:
        return {"doc_id": doc["doc_id"], "flow_id": scenario["flow_id"], "node_key": scenario["node_key"],
                "scenario_id": scenario["scenario_id"]}
    flow_id = doc.get("group_id")
    if not flow_id:
        return None
    from flowgate.flow.card.documents import lines as card_lines  # noqa: PLC0415
    from flowgate.flow.card.documents import slots  # noqa: PLC0415
    from flowgate.flow.card.scenario import service  # noqa: PLC0415
    for key in card_lines.node_keys_showing(flow_id, doc["doc_id"]):
        node = service.card_node(flow_id, key)
        if node is None or not slots.is_test_card(node.get("node_type"), node.get("doc_type")):
            continue
        held = scenario_store.get_scenario_for_card(flow_id, key)
        return {"doc_id": doc["doc_id"], "flow_id": flow_id, "node_key": key,
                "scenario_id": held["scenario_id"] if held else None}
    return None


API_BASE = "/flowgate/api/v1"


USE_SCENARIO_API, SECURE_SCENARIO, MIGRATE_SCENARIO = "use_scenario_api", "secure_scenario", "migrate_scenario"
MIGRATION_TOOL = "flowgate.flow.card.scenario.migration.migrate_ts"


def written_document(flow_id: str, node_key: str) -> Optional[str]:
    """The doc id of a TS of the document era on the test card's scenario line (no scenario yet), else None: securing
    the scenario refuses that card (``scenario_document_written``) until the migration moves the TS."""
    from flowgate.flow.card.scenario import service  # noqa: PLC0415
    return service.scenario_document_written(flow_id, node_key)


def api_places(flow_id: str, node_key: str, scenario_id: Optional[str], *, written: Optional[str] = None) -> dict:
    """Where a test card's scenario is secured, read and written now (the scenario API), for a refusal's body.

    A card with no scenario whose scenario line holds a TS of the document era (``written``) gets no ``secure``:
    ``POST .../test-scenario`` would refuse it (``scenario_document_written``). Its ``migration`` names the TS and the
    server's migration, which a person runs; the scenario API serves the card after it."""
    card = f"{API_BASE}/flows/{flow_id}/nodes/{node_key}/test-scenario"
    places = {"card_scenario": card, "help": "cards/test"}
    if scenario_id:
        base = f"{API_BASE}/test-scenarios/{scenario_id}"
        places.update(secure=f"POST {card}", scenario=base, cases=f"{base}/cases", runs=f"{base}/runs",
                      reviews=f"{base}/reviews", open_cases=f"{base}/open-cases")
    elif written:
        places["migration"] = {
            "doc_id": written, "tool": MIGRATION_TOOL, "by": "person", "then": f"GET {card}",
            "why": "scenario_document_written",
            "message": "This test card's scenario line holds a TS written in the document era. POST test-scenario "
                       "refuses it (scenario_document_written) and its old test-spec path is closed. A person runs "
                       "the migration to move this TS into the card's scenario; then use the scenario API."}
    else:
        places["secure"] = f"POST {card}"
    return places


def api_only_refusal(doc: Optional[dict]) -> Optional[dict]:
    """The 409 ``SCENARIO_API_ONLY`` body for a test card's TS, whether or not its card has a scenario yet: the old
    document path (the body with cases, ``/documents/{ts_id}/test-spec/...`` runs, results, remarks, case reviews and
    evidence) is closed and the body names the scenario API to use. ``next_action``: ``use_scenario_api`` (the card
    has its scenario), ``secure_scenario`` (none yet: ``POST .../test-scenario`` makes it) or ``migrate_scenario``
    (none yet and the scenario line holds a TS of the document era: a person runs the migration first, so
    ``question_required``). None for any other document."""
    held = card_of_scenario(doc)
    if held is None:
        return None
    sid = held["scenario_id"]
    written = None if sid else written_document(held["flow_id"], held["node_key"])
    action = USE_SCENARIO_API if sid else (MIGRATE_SCENARIO if written else SECURE_SCENARIO)
    return {"error": SCENARIO_API_ONLY, "doc_id": held["doc_id"], "flow_id": held["flow_id"],
            "node_key": held["node_key"], "scenario_id": sid,
            **api_places(held["flow_id"], held["node_key"], sid, written=written),
            "next_action": action, "question_required": bool(written)}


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
    """A TS new document asked with a test card's token (mapped to a test card, or bound to a test card's TS),
    whether or not the card keeps a scenario yet: refused as ``SCENARIO_API_ONLY``, ``{scenario_id, node_key}`` and
    the scenario API's places. None: not such a token."""
    from flowgate.delivery.verify.repository import scenario_store  # noqa: PLC0415
    from flowgate.flow.card.documents import slots  # noqa: PLC0415
    from flowgate.flow.card.scenario import service  # noqa: PLC0415
    from flowgate.infra.db.connection import get_store  # noqa: PLC0415
    from flowgate.workspace.document.repository import documents  # noqa: PLC0415
    token_rec = token_rec or {}
    flow_id = token_rec.get("group_id")
    if not token_rec.get("token_id") or not flow_id:
        return None
    rows = get_store()._fetch_all(sa.select(tables.graph_run_token_map.c.node_key)
                                  .where(tables.graph_run_token_map.c.token_id == token_rec["token_id"])) or []
    held = None
    for row in rows:
        scenario = scenario_store.get_scenario_for_card(flow_id, row["node_key"])
        if scenario is not None:
            held = {"flow_id": flow_id, "node_key": row["node_key"], "scenario_id": scenario["scenario_id"]}
            break
        node = service.card_node(flow_id, row["node_key"])
        if held is None and node is not None and slots.is_test_card(node.get("node_type"), node.get("doc_type")):
            held = {"flow_id": flow_id, "node_key": row["node_key"], "scenario_id": None}
    if (held is None or not held["scenario_id"]) and token_rec.get("doc_ref"):
        held = card_of_scenario(documents.get_by_id(token_rec["doc_ref"])) or held
    if held is None:
        return None
    sid = held["scenario_id"]
    written = None if sid else written_document(held["flow_id"], held["node_key"])
    return {"scenario_id": sid, "node_key": held["node_key"],
            **api_places(held["flow_id"], held["node_key"], sid, written=written),
            "next_action": USE_SCENARIO_API if sid else (MIGRATE_SCENARIO if written else SECURE_SCENARIO)}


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
    result and revision in the attempt, ``all_judged`` when the server's own decision does (``review.judged``: every
    case judged, the verdict missing; a withdrawn decision names nothing), the later assignment's when both do, else
    ``no_review`` (the card has no review). ``human`` otherwise."""
    if cause == "ai_review_passed":
        return "review_pass"
    if cause != "no_review_submitted":
        return "human"
    if not run_id or not node_key:
        return "no_review"
    from flowgate.flow.card.settings.review import exhaustion, judged  # noqa: PLC0415
    decided = ((exhaustion.records(run_id, node_key, attempt_id, exhaustion.DECIDED), "review_exhausted_continue"),
               (judged.decisions(run_id, node_key, attempt_id), judged.KIND))
    found = [(int(row.get("seq") or 0), kind) for rows, kind in decided for row in rows
             if row.get("doc_id") == doc_id
             and (revision_no is None or int(row.get("revision_no") or 0) == int(revision_no))]
    return max(found, key=lambda item: item[0])[1] if found else "no_review"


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


def open_cases(doc: dict) -> list[dict]:
    """The self-check: the cases not done (done or skipped) on the current source, all of them alike, in the
    scenario's order. A case done on another source counts as not done (in a card's scenario one that passed there
    stands, ``service.open_cases``), and so does a done case whose source cannot be confirmed (``_live_basis_id``
    None: ``basis_unconfirmed``) — it never goes to the review on an unknown source.
    A scenario with no active case returns one ``NO_CASES`` entry: the execution AI registers and runs cases first."""
    scenario = scenario_of(doc)
    if scenario is not None:
        from flowgate.delivery.verify.repository import scenario_store  # noqa: PLC0415
        from flowgate.flow.card.scenario import service  # noqa: PLC0415
        if not scenario_store.list_cases(scenario["scenario_id"]):
            return [{"case_id": NO_CASES, "scenario_case_id": None, "execution": "not_run", "stale": False,
                     "reason": NO_CASES}]
        return [{"case_id": row["case_label"], "scenario_case_id": row["case_id"], "execution": row["run_state"],
                 "stale": row["rerun_reason"] is not None, "reason": row["rerun_reason"]}
                for row in service.open_cases(scenario)]
    from flowgate.delivery.verify.runs import spec as test_spec  # noqa: PLC0415
    from flowgate.delivery.verify.runs import spec_results  # noqa: PLC0415
    record, rows = spec_results.current_case_rows(doc)
    live = _live_basis_id(doc, record)
    out = []
    for row in rows:
        done = row.get("execution") in ("done", "skipped")
        if not done:
            out.append({"case_id": row["case_id"], "execution": "not_run", "stale": False})
        elif live is None:
            out.append({"case_id": row["case_id"], "execution": row.get("execution"), "stale": True,
                        "reason": BASIS_UNCONFIRMED})
        elif test_spec.case_basis_stale(row, live):
            out.append({"case_id": row["case_id"], "execution": row.get("execution"), "stale": True})
    return out


# ── the review AI's verdict comes after a result for every case (codes: ``ai_run_ports``) ──
_JUDGED = ("pass", "fail")
_SCENARIO_JUDGED = ("pass", "fail", "fail_no_run")


def verdict_refusal(doc: Optional[dict], verdict: Optional[str]) -> Optional[dict]:
    """Why the review verdict ``verdict`` on ``doc`` is refused, or None. Only a test card's scenario in the card's own
    cycle (``scenario_only``) is judged: its review AI writes a result (pass / fail) for every case of the current
    scenario before a ``pass`` or ``issues`` verdict (``case-reviews``). A case left without one — not run included —
    refuses the verdict (``CASE_REVIEWS_MISSING``). Once every case has a result the pass stands, fail results
    included: a fail is the code's, fixed in a later card or a chat, never by this card. A ``hold`` (a person decides)
    is never refused here. ``{"code", "cases"}``."""
    if verdict not in ("pass", "issues"):
        return None
    scenario = scenario_of(doc)
    if scenario is not None:
        return _scenario_refusal(scenario, verdict)
    if not scenario_only(doc):
        return None
    from flowgate.delivery.verify.runs import spec_results  # noqa: PLC0415
    _record, rows = spec_results.current_case_rows(doc)
    missing = [{"case_id": row["case_id"], "execution": row.get("execution") or "not_run"}
               for row in rows if row.get("review_result") not in _JUDGED]
    if missing:
        return {"code": CASE_REVIEWS_MISSING, "cases": missing}
    return None


def _scenario_refusal(scenario: dict, verdict: str) -> Optional[dict]:
    """``verdict_refusal`` over the scenario's current state (3.3), the source measured. The reviewer gives every
    active case a verdict (pass / fail, a no-run fail included; a fail's reason is a remark on the case) or, when the
    case itself is wrong, an open remark and no verdict: the execution AI fixes or removes a remarked case. A pass over
    no active case is refused (``NO_CASES``; issues sends it back); a case with neither a verdict nor an open remark
    refuses both verdicts (``CASE_REVIEWS_MISSING``); a pass while a case without a verdict has an open remark is
    refused (``CASE_REMARKS_OPEN``: issues sends it back). A pass given on another source counts, a fail does not until
    the case runs again (``service.rerun_due``). Once every case has a verdict the pass stands, fail verdicts and their
    remarks included: a fail is the code's, fixed in a later card or a chat. ``reviews`` names the route the reviews
    are written through."""
    return _refusal_of(scenario, *_measured_cases(scenario), verdict)


def _measured_cases(scenario: dict) -> tuple[list[dict], dict]:
    """The scenario's active cases and their states, the source measured."""
    from flowgate.delivery.verify.repository import scenario_store  # noqa: PLC0415
    from flowgate.flow.card.scenario import service  # noqa: PLC0415
    cases = scenario_store.list_cases(scenario["scenario_id"])
    return cases, service.case_states(scenario, cases, measure=True)


def every_case_judged(doc: Optional[dict]) -> bool:
    """A pass on the scenario ``doc`` anchors would be taken now, by the pass's own judgement (``_refusal_of``: at least
    one case, each with a verdict that counts now), and no case is broken: the server approves in place of a
    review AI that ended without its verdict (``review.judged``). False for any other document. Raises on a source or
    a row that cannot be read."""
    scenario = scenario_of(doc)
    if scenario is None:
        return False
    cases, states = _measured_cases(scenario)
    if any(states[case["case_id"]]["run_state"] == "broken" for case in cases):
        return False
    return _refusal_of(scenario, cases, states, "pass") is None


def _judged(state: dict) -> bool:
    """The case's verdict counts now: a fail given on another source waits for the new run."""
    from flowgate.flow.card.scenario import service  # noqa: PLC0415
    return state["review_result"] in _SCENARIO_JUDGED and not service.rerun_due(state)


def _refusal_of(scenario: dict, cases: list[dict], states: dict, verdict: str) -> Optional[dict]:
    """``_scenario_refusal`` over the ``cases`` in their measured ``states``."""
    from flowgate.flow.card.scenario import service  # noqa: PLC0415
    path = f"/flowgate/api/v1/test-scenarios/{scenario['scenario_id']}/reviews"
    if not cases:
        return {"code": NO_CASES, "cases": [], "reviews": path} if verdict == "pass" else None
    remarked = service.open_remark_case_ids(scenario)

    def listed(keep) -> list[dict]:
        return [{"case_id": case["case_label"], "scenario_case_id": case["case_id"],
                 "execution": service.RERUN if service.rerun_due(states[case["case_id"]])
                 else states[case["case_id"]]["run_state"]}
                for case in cases if keep(case, states[case["case_id"]])]

    found = listed(lambda case, state: not _judged(state) and case["case_id"] not in remarked)
    if found:
        return {"code": CASE_REVIEWS_MISSING, "cases": found, "reviews": path}
    if verdict != "pass":
        return None
    found = listed(lambda case, state: not _judged(state) and case["case_id"] in remarked)
    if found:
        return {"code": CASE_REMARKS_OPEN, "cases": found, "reviews": path}
    return None


def reworked_since_rejection(doc: Optional[dict], after_rework: bool = False) -> bool:
    """``doc`` is a rejected scenario whose rework is already done, whoever did it (the execution AI of the card run
    again, a person, a chat): its next loop starts with the review, the document ``revised``. The cases moved since the
    rejection (an evidence file moves the change number, not the cases; a rejection stored without its cases is judged
    by the change number alone), every case is done or skipped on the current source and no case without a verdict has
    an open remark. A judged case's remark is the code's, as in ``_scenario_refusal``. A pass kept on a changed source
    (``service.pass_kept``) is the execution AI's to look at first, so the loop starts with it; ``after_rework``: it has
    just ended and ran no such case again, which is its answer. False for any other document."""
    if (doc or {}).get("doc_review_status") != "rejected":
        return False
    scenario = scenario_of(doc)
    if scenario is None:
        return False
    from flowgate.ai.invoke.engine import review  # noqa: PLC0415
    from flowgate.delivery.verify.repository import scenario_store  # noqa: PLC0415
    from flowgate.flow.card.scenario import service  # noqa: PLC0415
    rejection = review.last_scenario_rejection(doc)
    if rejection is None or not review.scenario_reworked(doc):
        return False
    if rejection.get("scenario_work") == scenario_store.work_digest(scenario["scenario_id"]):
        return False
    cases = scenario_store.list_cases(scenario["scenario_id"])
    if not cases:
        return False
    states = service.case_states(scenario, cases, measure=True)
    remarked = service.open_remark_case_ids(scenario)
    return all(states[case["case_id"]]["run_state"] in ("done", "skipped")
               and not service.rerun_due(states[case["case_id"]])
               and (after_rework or not service.pass_kept(states[case["case_id"]]))
               and (case["case_id"] not in remarked or _judged(states[case["case_id"]]))
               for case in cases)


def returns_used(attempt_id: str) -> int:
    """The self-check returns the attempt already made (its result requests flagged ``SELF_CHECK``)."""
    from flowgate.infra.db.connection import get_store  # noqa: PLC0415
    runs = tables.graph_attempt_runs.c
    rows = get_store()._fetch_all(
        sa.select(runs.request_json)
        .where(runs.attempt_id == attempt_id, runs.kind == 'write', runs.assignment_stage == 'result')) or []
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
