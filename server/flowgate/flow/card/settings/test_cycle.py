"""A test card's cycle, the same as a work card's.

The instruction AI writes the brief. The execution AI writes the scenario (TS) and runs its cases itself:
a code case through the case run route, any other case through the result entry. The server records what ran and
its evidence. It never runs a case by itself and never runs one again.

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
    """The self-check: the required cases not done (done or skipped) on the current source, in the
    scenario's order. A case done on another source counts as not done, and so does a done case whose source cannot
    be confirmed (``_live_basis_id`` None: ``basis_unconfirmed``) — it never goes to the review on an unknown source."""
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
_JUDGED = ("pass", "fail")


def verdict_refusal(doc: Optional[dict], verdict: Optional[str]) -> Optional[dict]:
    """Why the review verdict ``verdict`` on ``doc`` is refused, or None. Only a test card's scenario in the card's own
    cycle (``scenario_only``) is judged: its review AI writes a result (pass / fail) for every case of the current
    scenario before a ``pass`` or ``issues`` verdict (``case-reviews``). A case left without one — not run included —
    refuses the verdict (``CASE_REVIEWS_MISSING``), and a ``pass`` over a required case whose result is fail is refused
    too (``CASE_REVIEW_FAILED``). A ``hold`` (a person decides) is never refused here. ``{"code", "cases"}``."""
    if verdict not in ("pass", "issues") or not scenario_only(doc):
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
