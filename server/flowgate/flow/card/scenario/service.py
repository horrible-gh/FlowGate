"""Test card scenario service: the rules over the scenario tables (``scenario_store``).

Securing a card's scenario with its anchor document, a case's current state computed from its records, who may
write a run's result and when a code case passes, which reviews are accepted, the open cases a self-check returns
and the approval snapshots. Every route and the code case executor go through here; the store only reads and
writes rows. Nothing here writes a TS document body, a result record (``test_runs`` with case rows) or a TSR.
"""
from __future__ import annotations

import base64
import functools
import hashlib
import io
import json
from typing import Optional

from fastapi import HTTPException

from flowgate.delivery.verify.repository import scenario_store as store
from flowgate.delivery.verify.runs import basis as test_basis
from flowgate.delivery.verify.runs import spec as test_spec
from flowgate.flow.graph.ports import graph_source_hooks
from flowgate.infra.db.connection import get_store, now_iso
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
# a code case run that ended without its output file, and the run of an engine job that ended without it
OUTPUT_EVIDENCE_MISSING, ENGINE_JOB_LOST, DEFINITION_CHANGED = (
    "output_evidence_missing", "engine_job_lost", "definition_changed")
DISPLAY_FIELDS = ("title", "category", "order_no", "required")
EXEC_KIND = "scenario_execution"          # ``test_runs.result_meta.run_kind`` of a code case engine job
GUIDE = "케이스·실행·검수는 시나리오 API로 관리합니다 (scenario_id: {scenario_id}).\n"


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
    anchor_id = card_docs.create_document(group, node, slot, by, body=GUIDE.format(scenario_id=scenario_id),
                                          locale=locale)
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
            and case.get("title") == (item.get("title") or ""))


def _cases_of(result: dict) -> list[dict]:
    return [{**store.get_case(case_id), "replayed": True} for case_id in result.get("case_ids") or []]


def register_cases(scenario: dict, items: list, *, by: Optional[str],
                   idempotency_key: Optional[str] = None) -> list[dict]:
    """Register cases (several at once). A request sent again with its idempotency key gets the cases it stored,
    as they are now (also after they were changed); the key on another request is refused. Without a key, a label
    already registered with the same definition and title is returned as it is; with another, the request is refused
    and nothing is stored."""
    if not isinstance(items, list) or not items:
        raise refuse(422, "cases_required")
    sha = request_sha({"cases": items})
    kept = _kept(scenario["scenario_id"], "cases", idempotency_key, sha)
    if kept is not None:
        return _cases_of(kept)
    plan = []
    for item in items:
        if not isinstance(item, dict) or not str(item.get("case_label") or "").strip():
            raise refuse(422, "invalid_case", field="case_label")
        label = str(item["case_label"]).strip()
        existing = store.get_case_by_label(scenario["scenario_id"], label)
        if existing is not None and not _same_case(existing, item):
            raise refuse(409, "case_label_taken", case_label=label, case_id=existing["case_id"])
        plan.append((label, item, existing, _definition(item)))
    out = []
    try:
        with get_store().transaction():
            for label, item, existing, definition in plan:
                if existing is not None:
                    out.append({**existing, "reused": True})
                    continue
                try:
                    out.append(store.insert_case(
                        scenario["scenario_id"], case_label=label, definition=definition,
                        title=item.get("title") or "", category=item.get("category"),
                        required=item.get("required", True) is not False, order_no=int(item.get("order_no") or 0),
                        created_by=by, change_note=item.get("change_note")))
                except store.DuplicateKey:
                    raise refuse(409, "case_label_taken", case_label=label) from None
            if any(not row.get("reused") for row in out):
                store.bump_change_seq(scenario["scenario_id"])
            _keep(scenario["scenario_id"], "cases", idempotency_key, sha,
                  {"case_ids": [row["case_id"] for row in out]})
    except _Replay as replay:
        return _cases_of(replay.result)
    return out


def update_case(case: dict, body: dict, *, by: Optional[str]) -> dict:
    """Change a case. Definition fields need ``expected_definition_version`` (a concurrent change is refused) and
    raise the version; display fields and ``required`` keep it."""
    if case["state"] != "active":
        raise refuse(409, "case_removed", case_id=case["case_id"])
    raw = {("case_procedure" if key == "procedure" else key): value for key, value in body.items()}
    definition_change = {key: raw[key] for key in store.DEFINITION_FIELDS if key in raw}
    unknown = set(raw) - set(store.DEFINITION_FIELDS) - set(DISPLAY_FIELDS) - {
        "expected_definition_version", "change_note"}
    if unknown:
        raise refuse(422, "unknown_field", fields=sorted(unknown))
    with get_store().transaction():
        if definition_change:
            expected = raw.get("expected_definition_version")
            if expected is None:
                raise refuse(422, "expected_definition_version_required")
            values = _definition(definition_change, case)
            if all(case.get(key) == values[key] for key in store.DEFINITION_FIELDS):
                definition_change = {}
            else:
                updated = store.update_case_definition(
                    case["case_id"], expected_version=int(expected), definition=values,
                    title=raw.get("title"), required=raw.get("required"), changed_by=by,
                    change_note=raw.get("change_note"))
                if updated is None:
                    raise refuse(409, "definition_version_conflict", case_id=case["case_id"],
                                 definition_version=(store.get_case(case["case_id"]) or {}).get("definition_version"))
        display = {key: raw[key] for key in DISPLAY_FIELDS if key in raw}
        if display:
            store.update_case_display(case["case_id"], updated_by=by, **display)
        if definition_change or display:
            store.bump_change_seq(case["scenario_id"])
    return store.get_case(case["case_id"])


def remove_case(case: dict, *, by: Optional[str]) -> dict:
    if case["state"] == "removed":
        return case
    if _running(case):
        raise refuse(409, RUN_IN_PROGRESS, case_id=case["case_id"], exec_id=_running(case)["exec_id"])
    with get_store().transaction():
        row = store.set_case_state(case["case_id"], "removed", by=by)
        store.bump_change_seq(case["scenario_id"])
    return row


def reorder(scenario: dict, case_ids: list, *, by: Optional[str]) -> list[dict]:
    if not isinstance(case_ids, list) or not case_ids:
        raise refuse(422, "case_ids_required")
    known = {row["case_id"] for row in store.list_cases(scenario["scenario_id"], include_removed=True)}
    missing = [case_id for case_id in case_ids if case_id not in known]
    if missing:
        raise refuse(404, "case_not_found", case_ids=missing)
    with get_store().transaction():
        for order_no, case_id in enumerate(case_ids, start=1):
            store.update_case_display(case_id, order_no=order_no, updated_by=by)
        store.bump_change_seq(scenario["scenario_id"])
    return store.list_cases(scenario["scenario_id"])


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


def latest_run(case: dict) -> Optional[dict]:
    """The newest run of the case's current definition, cancelled runs left out."""
    runs = [run for run in store.list_runs(case["case_id"], definition_version=case["definition_version"])
            if run["state"] != "cancelled"]
    return runs[-1] if runs else None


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


def case_states(scenario: dict, cases: list[dict], *, measure: bool = False) -> dict:
    """``{case_id: state}`` of active cases (3.1). Display (``measure`` False) reuses the last source
    measurement and says ``unchecked`` when none fits; decisions (self-check) measure the source. A run of a card
    that ended is the exception (``run_basis_verdict``): it shows what was recorded for it, and only a change of its
    case definition makes it a rerun -- never a source change."""
    doc = db_docs.get_by_id(scenario["anchor_doc_id"])
    ended = card_ended(scenario)
    for case in cases:
        _reconcile(case)
    latest = {case["case_id"]: latest_run(case) for case in cases}
    judged_cases = [case for case in cases
                    if latest[case["case_id"]] and latest[case["case_id"]]["state"] != "running"]
    specs = [spec_case(case) for case in judged_cases]
    lives = test_basis.case_live_states(doc, specs, memo=not measure) if judged_cases else {}
    shared = {"cases": specs, "lives": {}}
    out = {}
    for case in cases:
        run = latest[case["case_id"]]
        reviews = store.list_reviews(case["case_id"])
        review = current_review(case, run, reviews)
        state = {"case_id": case["case_id"], "definition_version": case["definition_version"],
                 "required": bool(case.get("required")), "run_state": None, "rerun_reason": None,
                 "outcome": None, "basis_state": None, "exec_id": run["exec_id"] if run else None,
                 "review_result": None, "review": review, "previous_review": None, "engine": None}
        if run is None:
            older = [row for row in store.list_runs(case["case_id"]) if row["state"] != "cancelled"]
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
            judged = run_basis_verdict(doc, run, case, lives[case["case_id"]], measure=measure, card_ended=ended,
                                       shared=shared)
            state["basis_state"] = judged["state"]
            state["basis_reasons"] = judged["reasons"]
            state["outcome"] = run.get("outcome")
            if judged["state"] == test_basis.STALE:
                state["run_state"], state["rerun_reason"] = RERUN, (
                    RERUN_DEFINITION if test_basis.REASON_DEFINITION in judged["reasons"] else RERUN_SOURCE)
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
        out[case["case_id"]] = state
    return out


def card_ended(scenario: dict) -> bool:
    """The scenario's card has ended (its last attempt ended, none is open), read from the Graph records only
    (``graph_source_hooks.card_status``): no source is resolved for it."""
    return graph_source_hooks.card_status(scenario.get("flow_id"), scenario.get("node_key")) == "ended"


def _run_attempt(run: dict) -> Optional[str]:
    """The card attempt a run was made in: its ``attempt_id``, else the attempt its card token was mapped to. None for
    a person's or an external checker's run."""
    if run.get("attempt_id"):
        return run["attempt_id"]
    token_id = ((run.get("basis_detail") or {}).get("binding") or {}).get("execution_token_id")
    return graph_source_hooks.binding({"token_id": token_id}) if token_id else None


def run_basis_verdict(doc: dict, run: dict, case: dict, live_state: dict, *, measure: bool,
                      card_ended: bool = False, shared: Optional[dict] = None) -> dict:
    """The Basis verdict of a finished run (``basis.case_verdict``). Once the card the run belongs to ended
    (its card attempt, or the scenario's card for a run made in no attempt), the run is not compared
    with any source: it keeps its result and review whatever the Group worktree or the commit the card left holds,
    also when neither can be reached; only a changed case definition makes the case wait for a new run. While the
    card runs, a run made in its attempt is judged against the attempt's own tree
    (``graph_source_hooks.judged_source``) whatever the Group worktree holds, so only a change of the card's own
    source makes the case wait for a new run. A run made in no card attempt of a card that has not ended is judged
    against the Group worktree (``live_state``).

    A card stopped or rewound and started again keeps its runs while the source is the same: a run of the invalidated
    attempt is judged as a run of the attempt that carries the card on (``graph_source_hooks.succeeding_attempt``) --
    on that attempt's own tree, or as recorded once it ended. While there is no such attempt, or it has no tree yet,
    the run is judged against the Group worktree."""
    attempt_id = _run_attempt(run)
    status = graph_source_hooks.attempt_status(attempt_id) if attempt_id else None
    judged_source = graph_source_hooks.judged_source
    if status == "invalidated":
        heir = graph_source_hooks.succeeding_attempt(attempt_id)
        if heir is None or (heir["status"] != "ended" and not heir["prepared"]):
            return test_basis.judge(run.get("basis_detail"), live_state)
        status = heir["status"]
        judged_source = functools.partial(judged_source, attempt_id=heir["attempt_id"])
    return test_basis.case_verdict(doc, run.get("basis_detail"), spec_case(case), live_state, memo=not measure,
                                   source_root=judged_source, shared=shared,
                                   ended=status == "ended" if attempt_id else card_ended)


def open_cases(scenario: dict, *, measure: bool = True) -> list[dict]:
    """The required active cases a self-check sends back: not done / skipped under the current definition and
    the current source (3.2)."""
    cases = [case for case in store.list_cases(scenario["scenario_id"]) if case.get("required")]
    states = case_states(scenario, cases, measure=measure)
    return [{"case_id": case["case_id"], "case_label": case["case_label"], **{
        key: states[case["case_id"]][key] for key in ("run_state", "rerun_reason", "exec_id")}}
        for case in cases if states[case["case_id"]]["run_state"] not in ("done", "skipped")]


def scenario_view(scenario: dict) -> dict:
    cases = store.list_cases(scenario["scenario_id"])
    states = case_states(scenario, cases)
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


def start_runs(scenario: dict, case_ids: Optional[list], actor: dict, *, idempotency_key: Optional[str] = None,
               token: Optional[dict] = None, locale: str = "ko", open_cases_only: bool = False) -> list[dict]:
    """Start one run per case (``case_ids``, or with ``open_cases_only`` every case a self-check sends back now).
    A manual case run is the caller's to record; the code cases run on the server as one engine job
    (``executor``), whose runs only the server ends.

    Everything that decides is read again under the admission lock: the request kept for the idempotency key (sent
    again, it gets the runs it started, also after they ended; the key on another request is refused), the cases
    and their current definition, the open cases, a running run of a case and the scenario's engine job."""
    if not open_cases_only and (not isinstance(case_ids, list) or not case_ids):
        raise refuse(422, "case_ids_required")
    selection = {"open_cases": True} if open_cases_only else {"case_ids": list(dict.fromkeys(case_ids))}
    sha = request_sha(selection)
    doc = anchor_of(scenario)
    attempt_id = _attempt_id(token, doc)
    from flowgate.delivery.verify.runs.run_state import _admission_lock
    with _admission_lock:
        kept = _kept(scenario["scenario_id"], "runs", idempotency_key, sha)
        if kept is not None:
            return _runs_of(kept)
        ids = ([item["case_id"] for item in open_cases(scenario)] if open_cases_only else selection["case_ids"])
        if not ids:
            raise refuse(422, "no_open_cases")
        cases = []
        for case_id in ids:
            case = case_or_404(case_id)
            if case["scenario_id"] != scenario["scenario_id"]:
                raise refuse(404, "case_not_found", case_id=case_id)
            if case["state"] != "active":
                raise refuse(409, "case_removed", case_id=case_id)
            _reconcile(case)
            cases.append(case)
        replayed = [_replayed(case, idempotency_key) for case in cases]
        if all(replayed):
            return [{**run, "replayed": True} for run in replayed]
        code = [case for case, done in zip(cases, replayed) if not done and case["check_method"] == "code"]
        manual = [case for case, done in zip(cases, replayed) if not done and case["check_method"] != "code"]
        for case in code + manual:
            running = _running(case)
            if running:
                raise refuse(409, RUN_IN_PROGRESS, case_id=case["case_id"], exec_id=running["exec_id"])
        if manual and actor["kind"] == "external" and any(case.get("checker") != "external" for case in manual):
            raise refuse(403, "external_checker_only")
        if code and actor["kind"] == "external":
            raise refuse(403, CODE_CASE_SERVER_ONLY)
        for case in code:
            runnable(case)
        started: dict[str, dict] = {}
        try:
            with get_store().transaction():
                if code:
                    from flowgate.flow.card.scenario import executor
                    busy = executor.active_job(scenario)
                    if busy:
                        raise refuse(409, RUN_IN_PROGRESS, engine_job_id=busy["run_id"])
                    job = executor.open_job(scenario, doc, runner_id=actor.get("user_id") or "system",
                                            locale=locale, token=token)
                    for case in code:
                        run, _ = store.insert_run(
                            case["case_id"], definition_version=case["definition_version"], actor_kind="server",
                            actor_name=actor.get("name"), actor_ref=actor.get("ref"), attempt_id=attempt_id,
                            idempotency_key=idempotency_key, engine_job_id=job["run_id"])
                        started[case["case_id"]] = run
                    executor.bind_job(job, [started[case["case_id"]] for case in code])
                for case in manual:
                    run, _ = store.insert_run(case["case_id"], definition_version=case["definition_version"],
                                              actor_kind=actor["kind"], actor_name=actor.get("name"),
                                              actor_ref=actor.get("ref"), attempt_id=attempt_id,
                                              idempotency_key=idempotency_key)
                    started[case["case_id"]] = run
                store.bump_change_seq(scenario["scenario_id"])
                out = [started.get(case["case_id"]) or {**done, "replayed": True}
                       for case, done in zip(cases, replayed)]
                _keep(scenario["scenario_id"], "runs", idempotency_key, sha,
                      {"exec_ids": [run["exec_id"] for run in out]})
        except _Replay as replay:
            return _runs_of(replay.result)
    return out


RESULT_STATES = ("done", "broken", "skipped")


def _result_fields(body: dict) -> dict:
    state = body.get("state")
    return {"state": state, "outcome": body.get("outcome") if state == "done" else None,
            "actual": body.get("actual"),
            "skip_reason": body.get("skip_reason") if state == "skipped" else None,
            "broken_reason": body.get("broken_reason") if state == "broken" else None}


def record_result(run: dict, body: dict, actor: dict, *, idempotency_key: Optional[str] = None,
                  token: Optional[dict] = None) -> dict:
    """A manual case run's result: done + pass / fail, broken, or skipped with its reason. A code case run is the
    server's (``code_case_server_only``); only the run's starter or a person with the anchor document's permission
    records it (``owns``). The source the run was made on is measured once and kept on the run (``_measure_case``).
    Sent again with its idempotency key the result is given back as stored; without a key only the very same result
    is (another one on an ended run is ``run_finished``)."""
    case = case_or_404(run["case_id"])
    if case["check_method"] == "code" or run["actor_kind"] == "server":
        raise refuse(409, CODE_CASE_SERVER_ONLY, exec_id=run["exec_id"])
    if not owns(run, case, actor, attempt_id=_attempt_id(token, anchor_of(scenario_or_404(run["scenario_id"])))):
        raise refuse(403, RUN_NOT_YOURS, exec_id=run["exec_id"])
    fields = _result_fields(body)
    state, outcome = fields["state"], fields["outcome"]
    if state not in RESULT_STATES:
        raise refuse(422, "invalid_result", field="state", allowed=list(RESULT_STATES))
    if state == "done" and outcome not in store.OUTCOMES:
        raise refuse(422, "invalid_result", field="outcome", allowed=list(store.OUTCOMES))
    if state == "skipped" and not str(fields["skip_reason"] or "").strip():
        raise refuse(422, "skip_reason_required")
    if state == "broken" and not str(fields["broken_reason"] or "").strip():
        raise refuse(422, "broken_reason_required")
    sha = request_sha({"exec_id": run["exec_id"], **fields})
    if _kept(run["scenario_id"], "result", idempotency_key, sha) is not None:
        return {**store.get_run(run["exec_id"]), "replayed": True}
    if run["state"] != "running":
        if not idempotency_key and all(run.get(key) == value for key, value in fields.items()):
            return {**run, "replayed": True}
        raise refuse(409, "run_finished", exec_id=run["exec_id"], state=run["state"])
    if int(case["definition_version"]) != int(run["definition_version"]):
        if store.finish_run(run["exec_id"], state="broken", broken_reason=DEFINITION_CHANGED) is not None:
            store.bump_change_seq(run["scenario_id"])
        raise refuse(409, DEFINITION_CHANGED, exec_id=run["exec_id"])
    measured = _measure_case(anchor_of(scenario_or_404(run["scenario_id"])), case, run)
    try:
        with get_store().transaction():
            finished = store.finish_run(run["exec_id"], state=state, outcome=outcome, actual=fields["actual"],
                                        skip_reason=fields["skip_reason"], broken_reason=fields["broken_reason"],
                                        **measured)
            if finished is None:
                raise refuse(409, "run_finished", exec_id=run["exec_id"])
            store.bump_change_seq(run["scenario_id"])
            _keep(run["scenario_id"], "result", idempotency_key, sha, {"exec_id": run["exec_id"]})
    except _Replay:
        return {**store.get_run(run["exec_id"]), "replayed": True}
    return finished


def _unavailable(state: Optional[str], reasons: list) -> HTTPException:
    return refuse(409, BASIS_UNAVAILABLE, basis_state=state or test_basis.UNVERIFIABLE, reasons=list(reasons or []))


def run_source(run: dict) -> tuple[Optional[dict], bool]:
    """``(token, bound)`` of the source a run was made on: the card token that started it and whether that token
    works in a card attempt's own tree. A run started in an attempt whose token is gone has no source to measure."""
    token = None
    if run["actor_kind"] in ("ai", "server") and run.get("actor_ref"):
        from flowgate.account.identity.repository import tokens
        token = tokens.get_by_id(run["actor_ref"])
    bound = bool(token) and bool(graph_source_hooks.binding(token))
    if run.get("attempt_id") and not bound:
        raise _unavailable(test_basis.UNVERIFIABLE, [test_basis.REASON_UNMEASURABLE + ":execution_source_unavailable"])
    return token, bound


def _measure_case(doc: dict, case: dict, run: dict) -> dict:
    """The run fields of the Basis of one manual case, measured once on the source the run was made on (3.2, the
    manual submission rule of ``record_spec_results``): the Group worktree, or for a run started in a card attempt
    its own tree, kept with the Group worktree's Basis of that moment so the verdict follows ``case_verdict``. A
    source that cannot be measured is refused (``basis_unavailable``); only a Group without a worktree records the
    result without a Basis."""
    spec = spec_case(case)
    group = test_basis.case_live_states(doc, [spec])[case["case_id"]]
    token, bound = run_source(run)
    extra = {}
    if bound:
        if group["live"] is None:
            raise _unavailable(group["state"], group["reasons"])
        try:
            root = graph_source_hooks.source_root(token)
            live = test_basis.case_live(doc, [spec], source=root)[case["case_id"]]
        except test_basis.BasisUnverifiable as exc:
            raise _unavailable(test_basis.UNVERIFIABLE, [str(exc)]) from exc
        except Exception as exc:  # noqa: BLE001 -- a lost attempt tree fails closed
            raise _unavailable(test_basis.UNVERIFIABLE, [
                test_basis.REASON_UNMEASURABLE + ":execution_source_unavailable"]) from exc
        extra = {"execution_token_id": token["token_id"], "group_case_basis_id": group["live"]["basis_id"]}
    elif group["live"] is None:
        if not group["no_worktree"]:
            raise _unavailable(group["state"], group["reasons"])
        return {}
    else:
        live = group["live"]
    probe = live.get("probe") or {}
    detail = {key: value for key, value in live.items() if key != "probe"}
    detail["binding"] = {"git_revision": probe.get("source_revision"), "source_dirty": probe.get("source_dirty"),
                         "measured_at": now_iso(), "submission": "manual", "project_id": doc.get("project_id"),
                         "group_id": doc.get("group_id"), **extra}
    return {"basis_id": live["basis_id"], "basis_detail": detail, "source_commit": probe.get("source_revision"),
            "source_dirty": probe.get("source_dirty")}


def cancel_run(run: dict) -> dict:
    """Cancel a running run. The last running run of an engine job cancels the job too."""
    if run["state"] != "running":
        return {**run, "replayed": True}
    finished = store.finish_run(run["exec_id"], state="cancelled")
    if finished is None:
        return store.get_run(run["exec_id"])
    store.bump_change_seq(run["scenario_id"])
    job_id = run.get("engine_job_id")
    if job_id and not any(row["state"] == "running" for row in store.list_engine_job_runs(job_id)):
        from flowgate.delivery.verify.runs import service as runner
        try:
            runner.request_cancel(job_id)
        except HTTPException:
            pass
    return finished


def judge_code_run(exec_id: str, *, exit_code: Optional[int], failed_tests: bool = False) -> tuple:
    """``(state, outcome, broken_reason)`` of a code case run that executed (3.2): exit 0 with the server's
    output file on this very run passes; exit 0 without it is broken; any other exit fails."""
    if exit_code is None:
        return "broken", None, "no_exit_code"
    if exit_code != 0:
        return "done", "fail", None
    output = [row for row in store.list_run_evidence(exec_id)
              if row["kind"] == "output" and row["created_by_kind"] == "server" and row["state"] == "active"]
    if not output:
        return "broken", None, OUTPUT_EVIDENCE_MISSING
    return "done", ("fail" if failed_tests else "pass"), None


# ── evidence (3.5) ─────────────────────────────────────────────────────────────────────────────────────────────────

def _attachment_id(key: str) -> int:
    from flowgate.workspace.document.attachments.registry import registry_get
    raw = base64.urlsafe_b64decode(key + "=" * (-len(key) % 4)).decode("utf-8")
    doc_id, _, filename = raw.partition("\n")
    row = registry_get(doc_id, filename)
    if row is None:
        raise refuse(409, "evidence_file_missing")
    return int(row["id"])


def store_evidence(run: dict, *, filename: str, data: bytes, kind: str, created_by_kind: str,
                   user: dict) -> dict:
    """One evidence file of a run, kept in the Flow attachment store. The same bytes of the same kind from the same
    kind of author on the same run are the evidence already there; the same bytes as another kind's file or another
    author's (the server's output after an AI's reference file) are their own evidence."""
    if kind not in store.EVIDENCE_KINDS:
        raise refuse(422, "invalid_evidence_kind", allowed=list(store.EVIDENCE_KINDS))
    sha = hashlib.sha256(data).hexdigest()
    found = store.find_run_evidence(run["exec_id"], sha, kind=kind, created_by_kind=created_by_kind)
    if found is not None:
        return {**found, "reused": True}
    from starlette.datastructures import UploadFile
    from flowgate.workspace.document.attachments import flow
    scenario = scenario_or_404(run["scenario_id"])
    part = UploadFile(filename=filename, file=io.BytesIO(data))
    try:
        saved = flow.upload(scenario["flow_id"], part, user, "keep_both", test_evidence={
            "scenario_id": run["scenario_id"], "case_id": run["case_id"], "exec_id": run["exec_id"], "kind": kind})
    finally:
        part.file.close()
    with get_store().transaction():
        row = store.insert_evidence(run["case_id"], attachment_id=_attachment_id(saved["key"]), kind=kind,
                                    created_by_kind=created_by_kind, exec_id=run["exec_id"], content_sha256=sha,
                                    created_by=user.get("user_id"))
        store.bump_change_seq(run["scenario_id"])
    return {**row, "key": saved["key"]}


def upload_evidence(run: dict, *, filename: str, data: bytes, kind: str, actor: dict,
                    idempotency_key: Optional[str] = None, token: Optional[dict] = None) -> dict:
    """An evidence file an AI, a person or an external tool sends for a run it may add to (``owns``). A code case
    run takes reference files only: its output (the pass evidence) is the server's. Sent again with its idempotency
    key the evidence it stored is given back; the key on another file is refused."""
    case = case_or_404(run["case_id"])
    if case["check_method"] == "code" and kind == "output":
        raise refuse(409, CODE_CASE_SERVER_ONLY, exec_id=run["exec_id"])
    if actor["kind"] == "external" and case["check_method"] == "code":
        raise refuse(403, CODE_CASE_SERVER_ONLY, exec_id=run["exec_id"])
    if not owns(run, case, actor, attempt_id=_attempt_id(token, anchor_of(scenario_or_404(run["scenario_id"])))):
        raise refuse(403, RUN_NOT_YOURS, exec_id=run["exec_id"])
    sha = request_sha({"exec_id": run["exec_id"], "kind": kind, "filename": filename,
                       "content_sha256": hashlib.sha256(data).hexdigest()})
    kept = _kept(run["scenario_id"], "evidence", idempotency_key, sha)
    if kept is not None:
        return {**store.get_evidence(kept["evidence_id"]), "replayed": True}
    row = store_evidence(run, filename=filename, data=data, kind=kind, created_by_kind=actor["kind"],
                         user={"user_id": actor.get("user_id"), "is_admin": actor.get("is_admin", False)})
    try:
        with get_store().transaction():
            _keep(run["scenario_id"], "evidence", idempotency_key, sha, {"evidence_id": row["evidence_id"]})
    except _Replay as replay:
        return {**store.get_evidence(replay.result["evidence_id"]), "replayed": True}
    return row


def _attachment(evidence: dict) -> dict:
    row = get_store()._fetch_one("SELECT * FROM attachments WHERE id = ?", [evidence["attachment_id"]])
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


def request_evidence_delete(evidence: dict, user: dict) -> dict:
    """A person asks to delete an evidence file through the evidence delete request flow (``delete_requests``, the
    same pending request and decisions as a TS evidence file, keyed by the scenario's anchor document and the file's
    attachment key). The evidence waits as ``delete_requested``: an approved delete removes the file and the row
    becomes ``deleted``; a rejected or expired request makes it ``active`` again (``delete_requests._settle``)."""
    if evidence["state"] != "active":
        raise refuse(409, "evidence_not_active", state=evidence["state"])
    scenario = scenario_or_404(evidence["scenario_id"])
    doc = anchor_of(scenario)
    attachment = _attachment(evidence)
    case = store.get_case(evidence["case_id"]) or {}
    from flowgate.delivery.verify.runs import delete_requests
    from flowgate.workspace.document.attachments import flow
    from flowgate.workspace.document.attachments.requests import settings as request_settings
    try:
        request = delete_requests.ask_for_scenario_evidence(
            doc, flow.key(attachment), attachment, requested_by=user.get("user_id"), card_name=scenario.get("title"),
            case_label=case.get("case_label"), kind=evidence["kind"],
            retention_days=int(request_settings.effective(doc["project_id"])["request_retention_days"]))
    except delete_requests.DeleteRequestError as exc:
        raise refuse(exc.status, exc.code, **exc.details) from exc
    row = store.set_evidence_state(evidence["evidence_id"], ("active",), "delete_requested")
    if row is None:
        raise refuse(409, "evidence_not_active", state=(store.get_evidence(evidence["evidence_id"]) or {}).get("state"))
    store.bump_change_seq(evidence["scenario_id"])
    return {"evidence": row, "request": request}


# ── reviews (3.3) ──────────────────────────────────────────────────────────────────────────────────────────────────

def record_reviews(scenario: dict, items: list, *, reviewer_kind: str, reviewer_name: Optional[str],
                   review_round_ref: Optional[str] = None) -> list[dict]:
    """The reviewer's verdicts on cases, all or none. A verdict on a run names the case's latest run of its
    current definition (``stale_run`` otherwise); a case with no such run takes a 「no run」 fail with no run
    (``exec_required`` when it has one). A verdict keeps no note (one sent is dropped): a fail's reason is a remark
    on the case. Nothing is judged while a case runs, and a run is judged only while it stands for the source
    measured now (``case_run_stale``: the source changed or cannot be measured)."""
    if not isinstance(items, list) or not items:
        raise refuse(422, "results_required")
    plan = []
    for item in items:
        if not isinstance(item, dict):
            raise refuse(422, "invalid_review")
        case = case_or_404(str(item.get("case_id") or ""))
        if case["scenario_id"] != scenario["scenario_id"] or case["state"] != "active":
            raise refuse(404, "case_not_found", case_id=case["case_id"])
        verdict, exec_id = item.get("verdict"), item.get("exec_id")
        if verdict not in store.VERDICTS:
            raise refuse(422, "invalid_review", case_id=case["case_id"], field="verdict")
        _reconcile(case)
        if _running(case):
            raise refuse(409, RUN_IN_PROGRESS, case_id=case["case_id"])
        latest = latest_run(case)
        if exec_id:
            if latest is None or latest["exec_id"] != exec_id:
                raise refuse(409, STALE_RUN, case_id=case["case_id"], exec_id=exec_id,
                             latest_exec_id=latest["exec_id"] if latest else None)
            if latest["state"] == "broken" and verdict == "pass":
                raise refuse(422, "broken_run_not_passable", case_id=case["case_id"], exec_id=exec_id)
        else:
            if latest is not None:
                raise refuse(409, EXEC_REQUIRED, case_id=case["case_id"], latest_exec_id=latest["exec_id"])
            if verdict != "fail":
                raise refuse(422, "no_run_verdict_fail_only", case_id=case["case_id"])
        plan.append((case, verdict, exec_id or None, latest if exec_id else None))
    _judge_sources(scenario, [(case, run) for case, _, _, run in plan if run is not None])
    plan = [item[:3] for item in plan]
    out = []
    with get_store().transaction():
        for case, verdict, exec_id in plan:
            out.append(store.insert_review(case["case_id"], definition_version=case["definition_version"],
                                           verdict=verdict, reviewer_kind=reviewer_kind, exec_id=exec_id,
                                           note=None, reviewer_name=reviewer_name,
                                           review_round_ref=review_round_ref))
    return out


def _judge_sources(scenario: dict, pairs: list[tuple[dict, dict]]) -> None:
    """A verdict is a decision: the source is measured now (3.1) and a run that no longer stands for it (the source
    changed or cannot be measured) is not judged (``case_run_stale``); it is run again first."""
    if not pairs:
        return
    doc = anchor_of(scenario)
    specs = [spec_case(case) for case, _ in pairs]
    lives = test_basis.case_live_states(doc, specs)
    shared = {"cases": specs, "lives": {}}
    ended = card_ended(scenario)
    for case, run in pairs:
        judged = run_basis_verdict(doc, run, case, lives[case["case_id"]], measure=True, card_ended=ended,
                                   shared=shared)
        if judged["state"] != test_basis.VALID:
            raise refuse(409, CASE_RUN_STALE, case_id=case["case_id"], exec_id=run["exec_id"],
                         basis_state=judged["state"], reasons=judged["reasons"])


# ── remarks (the remark table under the scenario keys) ────────────────────────────────────────────────────────────

def add_remark(scenario: dict, case: dict, payload: dict, *, author_kind: str, author_name: str) -> dict:
    from flowgate.delivery.verify.repository import ts_case_remarks as db_remarks
    if not db_remarks.available():
        raise refuse(503, "remarks_unavailable")
    try:
        remark = test_spec.normalize_remark(payload, author_kind=author_kind, author_name=author_name)
    except test_spec.SpecResultError as exc:
        raise refuse(422, exc.code, message=exc.detail) from exc
    with get_store().transaction():
        row = db_remarks.insert(doc_id=scenario["anchor_doc_id"], case_id=case["case_label"],
                                author_kind=remark["author_kind"], author_name=remark["author_name"],
                                phase=remark["phase"], body=remark["text"])
        row = db_remarks.set_scenario_keys(row["remark_id"], scenario_id=scenario["scenario_id"],
                                           scenario_case_id=case["case_id"]) or row
    return test_spec.shape_remark(row)


def list_remarks(scenario: dict, case: dict) -> list[dict]:
    from flowgate.delivery.verify.repository import ts_case_remarks as db_remarks
    return [test_spec.shape_remark(row) for row in db_remarks.list_by_scenario(scenario["scenario_id"],
                                                                              case["case_id"])]


def update_remark(remark_id: str, payload: dict, *, resolved_by: str = "") -> dict:
    from flowgate.delivery.verify.repository import ts_case_remarks as db_remarks
    current = db_remarks.get(remark_id)
    if current is None or not current.get("scenario_id"):
        raise refuse(404, "remark_not_found", remark_id=remark_id)
    state, reply = payload.get("state"), payload.get("ai_reply")
    if state is None and reply is None:
        raise refuse(422, "invalid_remark", message="state or ai_reply is required.")
    try:
        if state is not None:
            state = test_spec.normalize_remark_state(state)
    except test_spec.SpecResultError as exc:
        raise refuse(422, exc.code, message=exc.detail) from exc
    if reply is not None:
        reply = test_spec.normalize_remark_reply(reply)
    if state == "resolved" and resolved_by:
        reply = test_spec.normalize_remark_reply(resolved_by)
    return test_spec.shape_remark(db_remarks.update(remark_id, state=state, ai_reply=reply) or current)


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
