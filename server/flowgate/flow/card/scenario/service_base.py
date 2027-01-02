"""Test card scenario service, its reads and shared rules: the codes, the refusals and replays, the scenario of a
card, the lookups, a case's computed state, the views and approval snapshots, the evidence reads and the remark
reads.

``service`` imports these names and exports them again, so ``service.<name>`` keeps working; this module never
imports ``service``.
"""
from __future__ import annotations

import base64
import hashlib
import json
from typing import Optional

import sqlalchemy as sa
from fastapi import HTTPException

from flowgate.delivery.verify.repository import scenario_store as store
from flowgate.delivery.verify.runs import basis as test_basis
from flowgate.delivery.verify.runs import spec as test_spec
from flowgate.flow.card.identity import card_ids, card_numbers
from flowgate.flow.card.scenario import after_fix
from flowgate.flow.graph.ports import graph_source_hooks
from flowgate.infra.db import tables
from flowgate.infra.db.connection import get_store
from flowgate.shared import locale as request_locale
from flowgate.workspace.document.repository import documents as db_docs

# run state (3.1): stored run states plus the computed ones
NOT_RUN, RERUN = "not_run", "rerun_needed"
RERUN_DEFINITION, RERUN_SOURCE, RERUN_UNVERIFIABLE = "definition_changed", "source_changed", "source_unverifiable"
# review result (3.1)
REVIEW_PASS, REVIEW_FAIL, REVIEW_FAIL_NO_RUN = "pass", "fail", "fail_no_run"
REVIEW_WAITING, REVIEW_NONE = "waiting", "unreviewed"
# refusals (5.3)
CODE_CASE_SERVER_ONLY = "code_case_server_only"
STALE_RUN, EXEC_REQUIRED, RUN_IN_PROGRESS = "stale_run", "exec_required", "run_in_progress"
CASE_RUN_STALE, RUN_NOT_YOURS, KEY_CONFLICT = "case_run_stale", "run_not_yours", "idempotency_key_conflict"
BASIS_UNAVAILABLE = "basis_unavailable"
RETEST_ANSWER_REQUIRED = "retest_answer_required"
RETEST_NONE = "none"                      # ``retest_of`` of a new case that tests no failed case again
# a code case run that ended without its output file, and the run of an engine job that ended without it
OUTPUT_EVIDENCE_MISSING, ENGINE_JOB_LOST, DEFINITION_CHANGED = (
    "output_evidence_missing", "engine_job_lost", "definition_changed")
DISPLAY_FIELDS = ("title", "category", "order_no")
EXEC_KIND = "scenario_execution"          # ``test_runs.result_meta.run_kind`` of a code case engine job
GUIDES = {
    "ko": "케이스·실행·검수는 시나리오 API로 관리합니다 (scenario_id: {scenario_id}).\n",
    "en": "Cases, runs and reviews are managed through the scenario API (scenario_id: {scenario_id}).\n",
    "ja": "ケース・実行・レビューはシナリオAPIで管理します (scenario_id: {scenario_id})。\n",
}
GUIDE = GUIDES["ko"]


def refuse(status: int, code: str, **extra) -> HTTPException:
    return HTTPException(status_code=status, detail={"error": code, **extra})


class _Lost(Exception):
    """A concurrent call stored the card's scenario first: roll this call's writes back and return it."""

    def __init__(self, row: dict):
        super().__init__(row["scenario_id"])
        self.row = row


class _Replay(Exception):
    """A concurrent request with the same idempotency key stored first: roll this one back and answer as it did."""

    def __init__(self, result: dict):
        super().__init__("replay")
        self.result = result or {}


# ── retried requests (5.1, 5.2): one idempotency key = one request ────────────────────────────────────────────────

def request_sha(value) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")).hexdigest()


def _kept(scenario_id: str, operation: str, key: Optional[str], sha: str) -> Optional[dict]:
    """What the first request with ``key`` stored (None: no such request). The same key on another request is
    refused (``idempotency_key_conflict``) before anything is read or written."""
    if not key:
        return None
    row = store.get_request(scenario_id, operation, key)
    if row is None:
        return None
    if row["request_sha256"] != sha:
        raise refuse(409, KEY_CONFLICT, operation=operation, idempotency_key=key)
    return row["result"] or {}


def _keep(scenario_id: str, operation: str, key: Optional[str], sha: str, result: dict) -> None:
    """Keep a keyed request's result in the caller's transaction; a concurrent same-key request that kept its own
    first rolls this one back (``_Replay``)."""
    if not key:
        return
    row, created = store.insert_request(scenario_id, operation, key, request_sha256=sha, result=result)
    if not created:
        if row["request_sha256"] != sha:
            raise refuse(409, KEY_CONFLICT, operation=operation, idempotency_key=key)
        raise _Replay(row["result"])


# ── scenarios (3.0) ────────────────────────────────────────────────────────────────────────────────────────────────

def card_node(flow_id: str, node_key: str) -> Optional[dict]:
    """The card ``node_key`` as the Flow's latest confirmed definition (else its draft) has it."""
    from flowgate.flow.graph.store import definition_store
    if not definition_store.available():
        return None
    latest = definition_store.latest_revision_no(flow_id)
    records = [definition_store.revision(flow_id, latest)] if latest is not None else []
    records.append(definition_store.draft(flow_id))
    for record in records:
        for node in (record or {}).get("nodes") or []:
            if node.get("node_key") == node_key:
                return node
    return None


def _scenario_line(flow_id: str, node_key: str) -> Optional[dict]:
    from flowgate.flow.card.documents import repository as line_store, slots
    return next((row for row in line_store.rows(flow_id, [node_key]) if row["slot"] == slots.SCENARIO), None)


def ensure_scenario(flow_id: str, node_key: str, *, by: Optional[str], created_via: str = "card_cycle",
                    title: Optional[str] = None, locale: Optional[str] = None) -> tuple[dict, bool]:
    """The test card's scenario, made with its anchor document when it has none: ``(scenario, made now)``.

    Making it is one transaction under the Flow guard: the anchor TS document, the card's scenario line pointing
    at it and the scenario row. A second or concurrent call gets the first scenario and leaves nothing of its own.
    A scenario line that already holds a written TS (a scenario of the document era) is not taken over."""
    found = store.get_scenario_for_card(flow_id, node_key)
    if found:
        return found, False
    from flowgate.flow.graph.canvas.flow_guard import with_flow_guard
    group, node = _test_card(flow_id, node_key, card_node(flow_id, node_key))

    def make() -> dict:
        again = store.get_scenario_for_card(flow_id, node_key)
        if again:
            raise _Lost(again)
        return _make_scenario(group, node, by=by, created_via=created_via, title=title, locale=locale)

    try:
        return with_flow_guard(flow_id, make), True
    except _Lost as lost:
        return lost.row, False


def ensure_scenario_held(flow_id: str, node: dict, *, by: Optional[str], locale: Optional[str] = None,
                         created_via: str = "card_cycle") -> dict:
    """``ensure_scenario`` for a caller that already holds the Flow's guard: the card cycle's dispatch step (the
    result stage's opening secures the card's scenario, ``created_via`` card_cycle) or a chat's card placement
    (``human``, the same as the chat's own ``POST .../test-scenario``), in the caller's own transaction."""
    found = store.get_scenario_for_card(flow_id, node["node_key"])
    if found:
        return found
    group, node = _test_card(flow_id, node["node_key"], node)
    try:
        return _make_scenario(group, node, by=by, created_via=created_via, title=None, locale=locale)
    except _Lost as lost:
        return lost.row


def _test_card(flow_id: str, node_key: str, node: Optional[dict]) -> tuple[dict, dict]:
    from flowgate.flow.card.documents import slots
    from flowgate.workspace.project.repository import groups as db_groups
    if node is None or not slots.is_test_card(node.get("node_type"), node.get("doc_type")):
        raise refuse(404, "test_card_not_found", flow_id=flow_id, node_key=node_key)
    group = db_groups.get_by_id(flow_id)
    if group is None:
        raise refuse(404, "flow_not_found", flow_id=flow_id)
    return group, node


def _written_document(line: Optional[dict]) -> Optional[str]:
    """The doc id of the TS the scenario ``line`` holds when it was written in the document era (a body and no
    scenario anchored on it): securing a scenario refuses it (``scenario_document_written``), the migration moves
    it. None otherwise."""
    from flowgate.flow.card.documents import lines
    held = db_docs.get_by_id(line["doc_id"]) if line and line.get("doc_id") else None
    if held and lines.has_body(held) and not store.get_scenario_by_anchor(held["doc_id"]):
        return held["doc_id"]
    return None


def scenario_document_written(flow_id: str, node_key: str) -> Optional[str]:
    """The test card's scenario line holds a TS of the document era (``_written_document``): its doc id, else None.
    A refusal names the migration then, never ``POST .../test-scenario`` (which would refuse the same line)."""
    return _written_document(_scenario_line(flow_id, node_key))


def _make_scenario(group: dict, node: dict, *, by, created_via, title, locale) -> dict:
    from flowgate.flow.card.documents import document_access as card_docs, lines, repository as line_store, slots
    flow_id, node_key = group["group_id"], node["node_key"]
    line = _scenario_line(flow_id, node_key)
    written = _written_document(line)
    if written:
        raise refuse(409, "scenario_document_written", doc_id=written)
    scenario_id = store.new_scenario_id()
    slot = slots.CardSlot(slots.SCENARIO, "TS", slots.RUN)
    body = GUIDES[request_locale.normalize(locale)].format(scenario_id=scenario_id)
    anchor_id = card_docs.create_document(group, node, slot, by, body=body, locale=locale)
    if line:
        lines.adopt_result(flow_id, node_key, anchor_id)
    else:
        line_store.insert(flow_id, node_key, slots.SCENARIO, "TS", anchor_id, True, 1, by)
    row, created = store.insert_scenario(scenario_id=scenario_id, flow_id=flow_id, node_key=node_key,
                                         anchor_doc_id=anchor_id, created_via=created_via,
                                         title=title or node.get("label") or "")
    if not created:
        raise _Lost(row)
    return row


def scenario_or_404(scenario_id: str) -> dict:
    row = store.get_scenario(scenario_id)
    if row is None:
        raise refuse(404, "scenario_not_found", scenario_id=scenario_id)
    return row


def anchor_of(scenario: dict) -> dict:
    doc = db_docs.get_by_id(scenario["anchor_doc_id"])
    if doc is None:
        raise refuse(409, "anchor_document_missing", doc_id=scenario["anchor_doc_id"])
    return doc


def case_or_404(case_id: str) -> dict:
    row = store.get_case(case_id)
    if row is None:
        raise refuse(404, "case_not_found", case_id=case_id)
    return row


def run_or_404(exec_id: str) -> dict:
    row = store.get_run(exec_id)
    if row is None:
        raise refuse(404, "run_not_found", exec_id=exec_id)
    return row


# ── cases ──────────────────────────────────────────────────────────────────────────────────────────────────────────

def _definition(raw: dict, base: Optional[dict] = None) -> dict:
    """The definition fields of a request (``procedure`` is stored as ``case_procedure``), over ``base``."""
    values = {key: (base or {}).get(key) for key in store.DEFINITION_FIELDS}
    for key, value in raw.items():
        column = "case_procedure" if key == "procedure" else key
        if column in store.DEFINITION_FIELDS:
            values[column] = value
    if values.get("check_method") not in store.CHECK_METHODS:
        raise refuse(422, "invalid_case", field="check_method", allowed=list(store.CHECK_METHODS))
    if values.get("checker") not in (None, *store.CHECKERS):
        raise refuse(422, "invalid_case", field="checker", allowed=list(store.CHECKERS))
    if values["check_method"] == "code":
        values["checker"] = None
        values["timeout_sec"] = test_spec.case_timeout_value(values.get("timeout_sec")) \
            if values.get("timeout_sec") not in (None, "") else None
    else:
        values["timeout_sec"] = None
    return values


def _same_case(case: dict, item: dict) -> bool:
    wanted = _definition(item)
    return (all(case.get(key) == wanted[key] for key in store.DEFINITION_FIELDS)
            and case.get("title") == (item.get("title") or "")
            and (not item.get("retest_of") or (case.get("retest_of") or RETEST_NONE) == item["retest_of"]))


def _retested(scenario: dict, item: dict, case_id: Optional[str] = None) -> Optional[str]:
    """The case an item names as the one it tests again (``retest_of``): another case of the same Flow, of the same
    test card too; ``RETEST_NONE`` names none. ``case_id``: the item's own case, which it cannot name."""
    named = item.get("retest_of") or None
    if named in (None, RETEST_NONE):
        return None
    case = store.get_case(named) if isinstance(named, str) and named != case_id else None
    home = store.get_scenario(case["scenario_id"]) if case else None
    if home is None or home["flow_id"] != scenario["flow_id"]:
        raise refuse(422, "invalid_case", field="retest_of", case_label=item["case_label"])
    return named


def _ask_retests(scenario: dict, items: list[tuple[str, dict]]) -> None:
    """New cases that do not say which failed case they test again are refused while the Flow has failed cases that did
    not pass since (``retest_answer_required``), unless a case of another test card has their label and title."""
    silent = [(label, item.get("title") or "") for label, item in items if not item.get("retest_of")]
    labels, failed = after_fix.unanswered(scenario, silent) if silent else ([], [])
    if not labels:
        return
    numbers = card_numbers.numbers(scenario["flow_id"])

    def card(case: dict) -> str:
        ref = card_ids.card_ref(scenario["flow_id"], numbers.get(case["node_key"]))
        return f"{ref['short']}({case['scenario_title']})" if ref else case["scenario_title"] or ""

    raise refuse(409, RETEST_ANSWER_REQUIRED, case_labels=labels, failed_cases=[
        {"case_id": case["case_id"], "card": card(case), "case_label": case["case_label"], "title": case["title"]}
        for case in failed],
        message="These cases of the Flow failed and did not pass since. Nothing was registered. Send the request again "
                "with `retest_of` on each case of `case_labels`: the `case_id` of the failed case it tests again (the "
                f"same one on each case it is split into), or \"{RETEST_NONE}\" when it tests none of them again.")


def _cases_of(result: dict) -> list[dict]:
    return [{**store.get_case(case_id), "replayed": True} for case_id in result.get("case_ids") or []]


# ── what runs a case (the engine's case shape) ─────────────────────────────────────────────────────────────────────

def spec_case(case: dict, definition_version: Optional[int] = None) -> dict:
    """A case in the shape the test run engine and the Basis read (``spec.parse_spec``'s case), with its
    ``definition`` (``{case_id, definition_version}``) for a per-case Basis."""
    version = int(definition_version or case["definition_version"])
    return {
        "case_id": case["case_label"], "title": case.get("title") or "", "category": case.get("category"),
        "content": case.get("content") or "", "procedure": case.get("case_procedure") or "",
        "expected": case.get("expected") or "", "check": case["check_method"], "checker": case.get("checker"),
        "execution_mode": test_spec.mode_of_check(case["check_method"], case.get("checker")) or None,
        "required": bool(case.get("required")), "input": case.get("input") or "",
        "check_points": case.get("check_points") or "", "automation_ref": case.get("automation_ref") or "",
        "run_command": case.get("run_command") or "", "run_cwd": case.get("run_cwd") or "",
        "timeout_sec": case.get("timeout_sec"), "test_assets": case.get("test_assets") or "",
        "definition": {"case_id": case["case_id"], "definition_version": version},
    }


def runnable(case: dict) -> dict:
    """The engine's locator of a code case; 422 when the server cannot run it."""
    loc = test_basis.locator(spec_case(case))
    if loc["capability"] not in ("case_selectable", "suite_only"):
        raise refuse(422, "case_not_runnable", case_id=case["case_id"], capability=loc["capability"],
                     **({"reason": loc["reason"]} if loc.get("reason") else {}))
    return loc


# ── current state (3.1) ────────────────────────────────────────────────────────────────────────────────────────────

def _running(case: dict) -> Optional[dict]:
    return next((run for run in reversed(store.list_runs(case["case_id"])) if run["state"] == "running"), None)


def latest_run(case: dict, runs: Optional[list] = None) -> Optional[dict]:
    """The newest run of the case's current definition, cancelled runs left out. ``runs``: the case's runs when they
    are already read."""
    rows = runs if runs is not None else store.list_runs(case["case_id"])
    return next((run for run in reversed(rows) if run["state"] != "cancelled"
                 and int(run["definition_version"]) == int(case["definition_version"])), None)


def unresolved_legacy(review: dict) -> bool:
    """A migrated verdict whose run could not be found (a carried case whose first record is gone): history only."""
    legacy = review.get("legacy_record")
    return isinstance(legacy, dict) and bool(legacy.get("unresolved"))


def current_review(case: dict, latest: Optional[dict], reviews: Optional[list] = None) -> Optional[dict]:
    """The review that counts now: the newest on the latest run, or with no run of the current definition the
    newest 「no run」 verdict on that definition."""
    rows = reviews if reviews is not None else store.list_reviews(case["case_id"])
    if latest is not None:
        on_run = [row for row in rows if row.get("exec_id") == latest["exec_id"]]
    else:
        on_run = [row for row in rows if row.get("exec_id") is None and not unresolved_legacy(row)
                  and int(row["definition_version"]) == int(case["definition_version"])]
    return on_run[-1] if on_run else None


def _reconcile(case: dict) -> None:
    """A running code case run whose engine job is over (a restart failed it) is closed as broken, so it never
    holds the case (3.7); the scenario's change number goes up with it."""
    from flowgate.delivery.verify.repository import ts_runs
    for run in store.list_runs(case["case_id"]):
        if run["state"] != "running" or not run.get("engine_job_id"):
            continue
        job = ts_runs.get_run(run["engine_job_id"])
        if job is None or job.get("status") in ("failed", "cancelled", "passed"):
            if store.finish_run(run["exec_id"], state="broken", broken_reason=ENGINE_JOB_LOST) is not None:
                store.bump_change_seq(run["scenario_id"])


def engine_progress(run: dict) -> Optional[dict]:
    """Where a running code case run's engine job is (3.7): ``phase`` queued / preparing / executing / finished and
    the job's ``status``, read from the job by ``engine_job_id``. None for a run without a job."""
    if not run.get("engine_job_id"):
        return None
    from flowgate.delivery.verify.repository import ts_runs
    job = ts_runs.get_run(run["engine_job_id"])
    if job is None:
        return {"engine_job_id": run["engine_job_id"], "phase": None, "status": None}
    meta = test_spec.load_result_meta(job.get("result_meta"))
    return {"engine_job_id": job["run_id"], "phase": meta.get("phase"), "status": job.get("status")}


def case_states(scenario: dict, cases: list[dict], *, measure: bool = False, refresh: bool = False) -> dict:
    """``{case_id: state}`` of active cases (3.1). Display (``measure`` False) reuses the last source
    measurement and says ``unchecked`` when none fits, or with ``refresh`` (``window_states``) measures a source that
    changed since once; decisions (self-check) measure the source. A run of a card that ended is the exception
    (``run_basis_verdict``): it shows what was recorded for it, and only a change of its case definition makes it a
    rerun -- never a source change.

    A run made on another source than the one now (``_changed_source_state``): a pass stands (``pass_kept``); a fail or
    a broken run is shown as recorded and has to run again (``rerun_due``); a run with no verdict is a rerun.
    A run made on another definition than the one now: a fail is shown as recorded until the case runs again
    (``_fail_shown``) and has to run again too; any other one is a rerun.

    ``previously_failed``: the case failed or was broken before its run now (``_previously_failed``)."""
    doc = db_docs.get_by_id(scenario["anchor_doc_id"])
    ended = card_ended(scenario)
    for case in cases:
        _reconcile(case)
    runs = {case["case_id"]: [run for run in store.list_runs(case["case_id"]) if run["state"] != "cancelled"]
            for case in cases}
    latest = {case["case_id"]: latest_run(case, runs[case["case_id"]]) for case in cases}
    judged_cases = [case for case in cases
                    if latest[case["case_id"]] and latest[case["case_id"]]["state"] != "running"]
    memo = False if measure else test_basis.MEMO_REFRESH if refresh else True
    # The Group worktree is measured for the window only when a run is judged on it.
    group_memo = memo if not refresh or any(
        _judged_on_group(latest[case["case_id"]], ended) for case in judged_cases) else True
    lives = test_basis.case_live_states(doc, [spec_case(case) for case in judged_cases], memo=group_memo) \
        if judged_cases else {}
    out = {}
    for case in cases:
        run = latest[case["case_id"]]
        reviews = store.list_reviews(case["case_id"])
        review = current_review(case, run, reviews)
        state = {"case_id": case["case_id"], "definition_version": case["definition_version"],
                 "run_state": None, "rerun_reason": None, "outcome": None, "basis_state": None,
                 "exec_id": run["exec_id"] if run else None,
                 "review_result": None, "review": review, "previous_review": None, "engine": None}
        older = runs[case["case_id"]] if run is None else []
        failed = _fail_shown(older[-1], current_review(case, older[-1], reviews)) if older else None
        if failed is not None:
            state.update(failed)
        elif run is None:
            state["run_state"] = RERUN if older else NOT_RUN
            state["rerun_reason"] = RERUN_DEFINITION if older else None
            state["previous_run"] = older[-1] if older else None
            if older and review is None:
                state["previous_review"] = current_review(case, older[-1], reviews)
            state["review_result"] = REVIEW_FAIL_NO_RUN if review else REVIEW_NONE
        elif run["state"] == "running":
            state["run_state"] = "running"
            state["engine"] = engine_progress(run)
            state["review_result"] = REVIEW_WAITING
        else:
            judged = run_basis_verdict(doc, run, case, lives[case["case_id"]], memo=memo, card_ended=ended)
            state["basis_state"] = judged["state"]
            state["basis_reasons"] = judged["reasons"]
            state["outcome"] = run.get("outcome")
            if judged["state"] == test_basis.STALE and test_basis.REASON_DEFINITION in judged["reasons"]:
                state["run_state"], state["rerun_reason"] = RERUN, RERUN_DEFINITION
                state.update(_fail_shown(run, review) or {})
            elif judged["state"] == test_basis.STALE:
                state["run_state"], state["rerun_reason"] = _changed_source_state(run, review)
            elif judged["state"] == test_basis.UNVERIFIABLE:
                state["run_state"], state["rerun_reason"] = RERUN, RERUN_UNVERIFIABLE
            else:
                state["run_state"] = run["state"]
            if state["run_state"] == RERUN:
                # The run no longer stands for the source now: its verdict is history, the case waits for a new run.
                state["previous_run"], state["previous_review"] = run, review
                state["review"], state["review_result"] = None, REVIEW_WAITING
            else:
                state["previous_run"] = None
                state["review_result"] = review["verdict"] if review else REVIEW_WAITING
        state["previously_failed"] = _previously_failed(case, state["exec_id"], runs[case["case_id"]], reviews)
        out[case["case_id"]] = state
    return out


def _previously_failed(case: dict, exec_id: Optional[str], runs: list[dict], reviews: list[dict]) -> bool:
    """A run before the case's run now (``exec_id``; None: it has none, so every run is before) was broken or failed, or
    a verdict before it was a fail. A verdict on the run now, or a 「no run」 one that counts now, is not before it."""
    at = next((index for index, run in enumerate(runs) if run["exec_id"] == exec_id), len(runs))
    earlier = {run["exec_id"]: run for run in runs[:at]}
    if any(run["state"] == "broken" or run.get("outcome") == "fail" for run in earlier.values()):
        return True
    # A 「no run」 verdict is refused once its definition has a run: one on the definition of the run now came before it.
    before = int(runs[at]["definition_version"]) + 1 if at < len(runs) else int(case["definition_version"])
    return any(review["verdict"] == REVIEW_FAIL and (
        review["exec_id"] in earlier if review.get("exec_id") else int(review["definition_version"]) < before)
        for review in reviews)


def left_broken(state: dict) -> bool:
    """The case shows as broken: its run is, its verdict now is a fail (the recorded run stays as it is, so a pass on the
    same run takes it back), or it failed before and its new run failed too and has no verdict yet."""
    return (state["run_state"] == "broken" or state["review_result"] in (REVIEW_FAIL, REVIEW_FAIL_NO_RUN)
            or (state["run_state"] == "done" and state["outcome"] == "fail" and state["previously_failed"]
                and state["review_result"] == REVIEW_WAITING))


def retested(state: dict) -> bool:
    """The case failed or was broken before and was carried out again, judged a pass or not judged yet."""
    return state["run_state"] == "done" and state["previously_failed"] and not left_broken(state)


def _fail_shown(run: dict, review: Optional[dict]) -> Optional[dict]:
    """The state of a case whose definition changed since ``run``, its last one, when that run was done or skipped and
    judged a fail: the run and its fail stay shown until the case runs again, which it has to (``rerun_due``). None for
    any other run (passed, broken, not judged)."""
    if run["state"] not in ("done", "skipped") or (review or {}).get("verdict") != REVIEW_FAIL:
        return None
    return {"run_state": run["state"], "rerun_reason": RERUN_DEFINITION, "outcome": run.get("outcome"),
            "exec_id": run["exec_id"], "previous_run": None, "review": review, "review_result": REVIEW_FAIL}


def _changed_source_state(run: dict, review: Optional[dict]) -> tuple[str, Optional[str]]:
    """``(run_state, rerun_reason)`` of an ended run whose source changed since. A broken run is never a pass."""
    verdict = review["verdict"] if review else None
    if run["state"] == "broken" or verdict == REVIEW_FAIL:
        return run["state"], RERUN_SOURCE
    if verdict == REVIEW_PASS:
        return run["state"], None
    return RERUN, RERUN_SOURCE


def rerun_due(state: dict) -> bool:
    """The case has to run again because its source or its definition changed, also while its recorded fail or broken
    run is shown: it is left for the self-check, and its verdict decides nothing until then."""
    return state["rerun_reason"] is not None


def pass_kept(state: dict) -> bool:
    """The case's pass stands although its source changed since the run. Whether the change concerns the case is the
    execution AI's to tell: it may run the case again."""
    return state["review_result"] == REVIEW_PASS and state["basis_state"] == test_basis.STALE


def window_states(scenario: dict, cases: list[dict]) -> dict:
    """``case_states`` as the scenario window shows them: a source changed since its last measurement is measured
    once, so a run with no verdict made on another source shows as a rerun at once and comes back when the source
    does. While a case of the scenario runs the window reads every few seconds: the last measurement is reused until
    the run is over.
    Each state also says ``passed_after_fix`` (``after_fix``), which only the window shows, and how its execution
    shows: ``left_broken`` · ``retested``."""
    every = store.list_cases(scenario["scenario_id"])
    for case in every:
        _reconcile(case)
    states = case_states(scenario, cases, refresh=not any(_running(case) for case in every))
    fixed = after_fix.passed_after_fix(scenario, db_docs.get_by_id(scenario["anchor_doc_id"]), {
        case_id: state["review"] for case_id, state in states.items()
        if state["review_result"] == REVIEW_PASS and state["review"]})
    for case_id, state in states.items():
        state["passed_after_fix"] = case_id in fixed
        state["left_broken"], state["retested"] = left_broken(state), retested(state)
    return states


def card_ended(scenario: dict) -> bool:
    """The scenario's card has ended (its last attempt ended, none is open), read from the Graph records only
    (``graph_source_hooks.card_status``): no source is resolved for it."""
    return graph_source_hooks.card_status(scenario.get("flow_id"), scenario.get("node_key")) == "ended"


def _run_ended(run: dict, card_ended: bool) -> bool:
    """The card a run belongs to has ended, read from the records only: the card attempt the run was made in
    (``attempt_id``, else the attempt its card token was mapped to) by that attempt's status
    (``graph_source_hooks.attempt_status``); a run made in no card attempt -- a person's or an external checker's --
    by the scenario's card (``card_ended``)."""
    attempt_id = run.get("attempt_id")
    if not attempt_id:
        token_id = ((run.get("basis_detail") or {}).get("binding") or {}).get("execution_token_id")
        attempt_id = graph_source_hooks.binding({"token_id": token_id}) if token_id else None
    if attempt_id:
        return graph_source_hooks.attempt_status(attempt_id) == "ended"
    return card_ended


def _judged_on_group(run: dict, card_ended: bool) -> bool:
    """Whether ``run_basis_verdict`` compares the run with the Group worktree: made in no card attempt, and its card
    has not ended."""
    binding = (run.get("basis_detail") or {}).get("binding") or {}
    return not binding.get("execution_token_id") and not _run_ended(run, card_ended)


def run_basis_verdict(doc: dict, run: dict, case: dict, live_state: dict, *, memo: bool | str,
                      card_ended: bool = False) -> dict:
    """The Basis verdict of a finished run (``basis.case_verdict``). Once the card the run belongs to ended
    (``_run_ended``: its card attempt, or the scenario's card for a run made in no attempt), the run is not compared
    with any source: it keeps its result and review whatever the Group worktree or the commit the card left holds,
    also when neither can be reached; only a changed case definition makes the case wait for a new run. While the
    card runs, a run made in its attempt is judged against the attempt's own tree
    (``graph_source_hooks.judged_source``) whatever the Group worktree holds, so only a change of the card's own
    source makes the run stale. A run made in no card attempt of a card that has not ended is judged
    against the Group worktree (``live_state``)."""
    return test_basis.case_verdict(doc, run.get("basis_detail"), spec_case(case), live_state, memo=memo,
                                   source_root=graph_source_hooks.judged_source, ended=_run_ended(run, card_ended))


def open_cases(scenario: dict, *, measure: bool = True) -> list[dict]:
    """The active cases a self-check sends back: not done / skipped under the current definition and the current
    source (3.2), a fail on a changed source or definition included (``rerun_due``), a pass kept on a changed source
    not. Every case counts the same: the stored ``required`` flag of an older case is never read here."""
    cases = store.list_cases(scenario["scenario_id"])
    states = case_states(scenario, cases, measure=measure)
    return [{"case_id": case["case_id"], "case_label": case["case_label"], **{
        key: states[case["case_id"]][key] for key in ("run_state", "rerun_reason", "exec_id")}}
        for case in cases if states[case["case_id"]]["run_state"] not in ("done", "skipped")
        or rerun_due(states[case["case_id"]])]


def scenario_view(scenario: dict) -> dict:
    cases = store.list_cases(scenario["scenario_id"])
    states = window_states(scenario, cases)
    approval = store.get_approval(scenario["approved_snapshot_id"]) if scenario.get("approved_snapshot_id") else None
    return {"scenario": scenario, "change_seq": scenario["change_seq"],
            "cases": [{**case, "current": states[case["case_id"]]} for case in cases],
            "removed_case_count": len(removed_cases(scenario)),
            "approval": None if approval is None else {
                "snapshot_id": approval["snapshot_id"], "approval_kind": approval["approval_kind"],
                "approved_at": approval["approved_at"], "approved_by": approval["approved_by"],
                "changed_since": _changed_since(approval, cases, states)}}


def removed_cases(scenario: dict) -> list[dict]:
    """The scenario's removed cases (rows and history kept), in case order: the case window's removed list."""
    return [case for case in store.list_cases(scenario["scenario_id"], include_removed=True)
            if case["state"] == "removed"]


def _snapshot_case(case: dict, state: dict) -> dict:
    review = state.get("review")
    return {"case_id": case["case_id"], "definition_version": case["definition_version"],
            "exec_id": state.get("exec_id"), "review_id": review["review_id"] if review else None,
            "required": bool(case.get("required"))}


def _changed_since(approval: dict, cases: list[dict], states: dict) -> list[str]:
    then = {item["case_id"]: item for item in approval.get("cases") or []}
    now = {case["case_id"]: _snapshot_case(case, states[case["case_id"]]) for case in cases}
    return sorted(case_id for case_id in set(then) | set(now) if then.get(case_id) != now.get(case_id))


def approvals_view(scenario: dict) -> dict:
    cases = store.list_cases(scenario["scenario_id"])
    states = case_states(scenario, cases)
    return {"scenario_id": scenario["scenario_id"], "approvals": [
        {**row, "changed_since": _changed_since(row, cases, states)} for row in store.list_approvals(
            scenario["scenario_id"])]}


def record_approval(scenario: dict, *, approval_kind: str, approved_by: Optional[str]) -> dict:
    """The approval snapshot of the scenario as it is now (the card cycle calls it when the card is approved)."""
    cases = store.list_cases(scenario["scenario_id"])
    states = case_states(scenario, cases)
    current = store.get_scenario(scenario["scenario_id"])
    return store.insert_approval(scenario["scenario_id"], change_seq=current["change_seq"],
                                 approval_kind=approval_kind, approved_by=approved_by,
                                 cases=[_snapshot_case(case, states[case["case_id"]]) for case in cases])


# ── runs (3.2) ─────────────────────────────────────────────────────────────────────────────────────────────────────

def _replayed(case: dict, key: Optional[str]) -> Optional[dict]:
    if not key:
        return None
    return next((run for run in store.list_runs(case["case_id"]) if run.get("idempotency_key") == key), None)


def _attempt_id(token: Optional[dict], doc: dict) -> Optional[str]:
    if not token:
        return None
    try:
        scope = graph_source_hooks.attempt_scope(token, project_id=doc["project_id"], group_id=doc["group_id"])
    except Exception:  # noqa: BLE001 -- a token with no card attempt records none
        return None
    return (scope or {}).get("attempt_id")


def owns(run: dict, case: dict, actor: dict, *, attempt_id: Optional[str] = None) -> bool:
    """Who may end or add to a run (3.2, 5.1): a person or chat with the anchor document's permission any run; a
    card AI only a run it started (its token, or its card attempt); an external submission only the external
    manual run the same person started for a case whose checker is external."""
    if actor["kind"] == "external":
        return (run["actor_kind"] == "external" and run.get("actor_ref") == actor.get("ref")
                and case["check_method"] == "manual" and case.get("checker") == "external")
    if not actor.get("card"):
        return True
    if run["actor_kind"] not in ("ai", "server"):
        return False
    if run.get("actor_ref") and run["actor_ref"] == actor.get("ref"):
        return True
    return bool(run.get("attempt_id")) and run["attempt_id"] == attempt_id


def _runs_of(result: dict) -> list[dict]:
    return [{**store.get_run(exec_id), "replayed": True} for exec_id in result.get("exec_ids") or []]


RESULT_STATES = ("done", "broken", "skipped")


def _result_fields(body: dict) -> dict:
    state = body.get("state")
    return {"state": state, "outcome": body.get("outcome") if state == "done" else None,
            "actual": body.get("actual"),
            "skip_reason": body.get("skip_reason") if state == "skipped" else None,
            "broken_reason": body.get("broken_reason") if state == "broken" else None}


# ── evidence (3.5) ─────────────────────────────────────────────────────────────────────────────────────────────────

def _attachment_id(key: str) -> int:
    from flowgate.workspace.document.attachments.registry import registry_get
    raw = base64.urlsafe_b64decode(key + "=" * (-len(key) % 4)).decode("utf-8")
    doc_id, _, filename = raw.partition("\n")
    row = registry_get(doc_id, filename)
    if row is None:
        raise refuse(409, "evidence_file_missing")
    return int(row["id"])


def _attachment(evidence: dict) -> dict:
    row = get_store()._fetch_one(
        sa.select(tables.attachments).where(tables.attachments.c.id == evidence["attachment_id"]))
    if row is None or evidence["state"] == "deleted":
        raise refuse(404, "evidence_file_missing", evidence_id=evidence["evidence_id"])
    return row


def evidence_file(evidence: dict) -> tuple:
    """(path, response meta) of an evidence file, as the attachment download serves it."""
    from flowgate.workspace.document.attachments import service
    row = _attachment(evidence)
    return service.resolve_download(row["doc_id"], row["filename"])


def preview_evidence(evidence: dict) -> dict:
    """The evidence preview of the TS evidence (``evidence.preview_file``): text, an image, or a file."""
    from flowgate.delivery.verify.runs import evidence as ts_evidence
    path, _ = evidence_file(evidence)
    return ts_evidence.preview_file(path, _attachment(evidence)["filename"])


def list_remarks(scenario: dict, case: dict) -> list[dict]:
    from flowgate.delivery.verify.repository import ts_case_remarks as db_remarks
    return [test_spec.shape_remark(row) for row in db_remarks.list_by_scenario(scenario["scenario_id"],
                                                                              case["case_id"])]


def open_remark_case_ids(scenario: dict) -> set[str]:
    """The scenario's cases with an open remark: the reviewer's sign that the case itself is wrong (the execution AI
    fixes or removes it). Remarks are not read when their table is not there."""
    from flowgate.delivery.verify.repository import ts_case_remarks as db_remarks
    if not db_remarks.available():
        return set()
    return {str(row["scenario_case_id"]) for row in db_remarks.list_by_scenario(scenario["scenario_id"])
            if row.get("scenario_case_id") and (row.get("state") or "open") != "resolved"}


def remark_scenario(remark_id: str) -> Optional[str]:
    from flowgate.delivery.verify.repository import ts_case_remarks as db_remarks
    return (db_remarks.get(remark_id) or {}).get("scenario_id")


def case_history(case: dict) -> dict:
    """A case with its definition versions, runs (with their evidence), reviews and unbound evidence."""
    runs = store.list_runs(case["case_id"])
    return {"case": case, "versions": store.list_case_versions(case["case_id"]),
            "runs": [{**run, "evidence": store.list_run_evidence(run["exec_id"])} for run in runs],
            "reviews": store.list_reviews(case["case_id"]),
            "unbound_evidence": store.list_unbound_evidence(case["case_id"])}


def summary(scenario: Optional[dict]) -> Optional[dict]:
    if scenario is None:
        return None
    return {key: scenario[key] for key in ("scenario_id", "flow_id", "node_key", "anchor_doc_id", "title",
                                            "created_via", "change_seq", "approved_snapshot_id")}
