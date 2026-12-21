"""Stage assignment records: the store reads, the codes, the attempt plan and the stage moves.

``assignment`` imports these names and exports them again, so ``assignment.<name>`` keeps working; this module never
imports ``assignment``.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Optional

from flowgate.ai.roles import assignment_store as _store
from flowgate.ai.roles import availability, resolve
from flowgate.flow.card.documents import lines as card_lines
from flowgate.flow.card.documents import slots as card_slots
from flowgate.flow.card.settings import fields, repository
from flowgate.flow.card.settings.runtime import flow_access, run_reads, run_steps

# The logger of ``assignment``: the log lines of the functions moved here keep their logger name.
_log = logging.getLogger("flowgate.flow.card.settings.stages.assignment")


class AssignmentUnreadable(RuntimeError):
    """L-2 §2.14 / T §4.6: an assignment record could not be read — never "no assignment", never a pre-feature attempt.
    Inside a guard it rolls the step back as any error does; a post-commit judgement records B-1
    ``assignment_unreadable`` for its submission once; the reconciliation skips the node; a run read shows the node in
    the error family (``stage_view.waits_on_person``)."""


class _Reads:
    """``assignment_store`` with its reads raising ``AssignmentUnreadable`` (its writes and constants as they are)."""
    _READS = frozenset({"available", "read", "latest", "has_any", "for_node", "ledger_exec_for", "current_attempts",
                        "asked_for_revision"})

    def __getattr__(self, name):
        attr = getattr(_store, name)
        if name not in self._READS or not callable(attr):
            return attr

        def read(*args, **kwargs):
            try:
                return attr(*args, **kwargs)
            except AssignmentUnreadable:
                raise
            except Exception as exc:  # noqa: BLE001 — a failed read is told apart from an empty one
                raise AssignmentUnreadable(f"assignment {name} failed: {type(exc).__name__}") from exc
        return read


store = _Reads()

LEGACY = "legacy"                                  # the attempt / store is pre-feature: the caller's current function
INSTRUCTION, RESULT, RESULT_REVIEW, INSTRUCTION_REVIEW = store.STAGES
REVIEW_STAGES = store.REVIEW_STAGES
AI, PERSON, NO_REVIEW, WAIT_SETUP, WAIT_UNAVAILABLE = store.ACTORS
ACTIVE, WAITING, DONE, FAILED = store.STAGE_STATES
ROLE_OF = {INSTRUCTION: "instruction", RESULT: "execution", RESULT_REVIEW: "review", INSTRUCTION_REVIEW: "review"}
# actor_reason (C-2)
NOT_USED, NO_AI, LEGACY_PERSON, LEGACY_NO_REVIEW = "not_used", "no_ai", "legacy_person", "legacy_no_review"
NO_REVIEW_SETTING, SETTING_UNREADABLE = "no_review_setting", "setting_unreadable"
# assignment source additions (C-2)
STORE_ERROR, SRC_NO_AI = "store_error", "no_ai"
SRC_INSTRUCTION_REVIEW_FIELD, SRC_INSTRUCTION_REVIEW_SETTING = "instruction_review_field", "instruction_review_setting"
# fail_cause (C-2)
TOKEN_ISSUE_FAILED, REVIEW_NOT_STARTED = "token_issue_failed", "review_not_started"
START_FAILED, INVOKE_FAILED, NO_PROVIDER, START_REFUSED = "start_failed", "invoke_failed", "no_provider", "start_refused:"
# verdict (C-2)
PASSED, ISSUES, AUTO_APPROVED, NOT_PASSED = "passed", "issues", "auto_approved", "not_passed:"
# ai_purpose (C-3 purpose) and the record role it takes (C-3 role)
INSTRUCTION_WRITE, INSTRUCTION_WRITE_RETRY = "instruction_write", "instruction_write_retry"
RESULT_WRITE, RESULT_WRITE_RETRY = "result_write", "result_write_retry"
RESULT_REVIEW_ROUND, RESULT_REWORK = "result_review_round", "result_rework"
INSTRUCTION_REVIEW_ROUND, INSTRUCTION_REWORK = "instruction_review_round", "instruction_rework"
_PURPOSE_ROLE = {INSTRUCTION_WRITE: "instruction", INSTRUCTION_WRITE_RETRY: "instruction",
                 RESULT_WRITE: "execution", RESULT_WRITE_RETRY: "execution",
                 RESULT_REVIEW_ROUND: "review", INSTRUCTION_REVIEW_ROUND: "instruction_review",
                 RESULT_REWORK: "rework", INSTRUCTION_REWORK: "rework"}
# run event causes and token kinds (P-1 §7.1)
EV_ASSIGNED, EV_FAILED, EV_TOKEN_FAILED = "stage_assigned", "stage_failed", "stage_token_issue_failed"
TOKEN_NODE, TOKEN_INSTRUCTION, TOKEN_RESULT = "node", "instruction_stage", "result_supplement"
# needs_dispatch answers (L-2; the earlier implementation the earlier implementation B-6: ``REINTERPRET`` is a new attempt for a waiting write stage whose
# role changed — the old attempt's documents stay the card's, ``execution.reopen_attempt``)
DISPATCH, RETRY_SAME_ATTEMPT, REOPEN_NEW_ATTEMPT, NONE = "dispatch", "retry_same_attempt", "reopen_new_attempt", "none"
REINTERPRET = "reinterpret_wait"
REPORT_RERUN = "report_rerun"          # A TEST card in review on a rejected server report — its test runs again
# An open card whose instruction review ended without passing over an approved instruction — a new attempt that
# keeps the card's documents and takes the approved instruction as it is (``approved_instruction_stopped``)
REOPEN_KEPT = "reopen_kept_instruction"
_ZERO, _SOME, _UNKNOWN = "zero", "some", "unknown"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def kind_of(node: dict) -> Optional[str]:
    return fields.card_kind(node.get("node_type"), node.get("doc_type"))


def role_card(node: Optional[dict]) -> bool:
    return bool(node) and bool(resolve.applicable_roles(kind_of(node)))


def stage_plan_of(kind: Optional[str], node: dict, stored) -> dict:
    """L-2 §2.5.1: the attempt's plan, once, at the node's opening. Unreadable settings plan with the defaults."""
    stored = stored if isinstance(stored, dict) else {}
    if kind == fields.TEST:
        # the execution AI writes the scenario and runs its cases; the scenario is the result (``test_cycle``)
        return {"instruction_type": None, "result_type": "TS"}
    nt, dt = node.get("node_type"), node.get("doc_type")
    return {"instruction_type": fields.instruction_stage(nt, dt, stored),
            "result_type": fields.result_doc_type(nt, dt, stored, one_stage=False) or run_reads.run_doc_type(nt, dt)}


def first_assignment(attempt_id: Optional[str]) -> Optional[dict]:
    """The attempt's first (seq 0) assignment, the one carrying its plan."""
    if not attempt_id:
        return None
    for stage in (INSTRUCTION, RESULT):
        found = store.read(attempt_id, stage, 0)
        if found is not None and found.get("plan_result_type"):
            return found
    return None


def _prewritten_scenario(scenario_doc_id: Optional[str]) -> bool:
    """A one-stage TEST card's scenario was written before its run and never run (``ts_code_first.prewritten``): no
    writer is asked to write or confirm it. Unreadable: False (the writer is asked, as before)."""
    if not scenario_doc_id:
        return False
    try:
        from flowgate.flow.card.settings import ts_code_first                         # noqa: PLC0415
        from flowgate.workspace.document.repository import documents                  # noqa: PLC0415
        return ts_code_first.prewritten(documents.get_by_id(scenario_doc_id))
    except Exception:  # noqa: BLE001 -- an unreadable scenario goes to its writer
        _log.warning("scenario %s not judged as written beforehand", scenario_doc_id, exc_info=True)
        return False


def mark(doc: Optional[dict]) -> Optional[dict]:
    """L-2 §2.1 ``submission_mark``."""
    if not doc:
        return None
    return {"doc_id": doc["doc_id"], "revision_no": int(doc.get("revision_no") or 0),
            "rejection_count": int(run_steps.rejection_count(doc) or 0)}


def basis_of(a: dict) -> Optional[dict]:
    if not a or not a.get("basis_doc_id"):
        return None
    return {"doc_id": a["basis_doc_id"], "revision_no": int(a["basis_revision_no"]),
            "rejection_count": int(a["basis_rejection_count"])}


def basis_rejected(basis: Optional[dict]) -> bool:
    """The document a review assignment judges (its ``basis``) is rejected now — its review starts with a rework."""
    doc_id = (basis or {}).get("doc_id")
    if not doc_id:
        return False
    try:
        doc = run_steps.document_row(doc_id)
    except Exception:  # noqa: BLE001 — unreadable: the assignment keeps its own rework AI
        _log.warning("review basis not read doc=%s", doc_id, exc_info=True)
        return False
    return bool(doc) and doc.get("doc_review_status") == "rejected"


def needs_new_submission(a: Optional[dict], doc: Optional[dict]) -> bool:
    """L-2 §2.1: the document is a new submission for the stage's latest review assignment ``a``.

    A revision the assignment's own review loop reworked (``reworked_by_own_loop``) is no new submission of
    it — as for an AI author, a reworked revision no review answered ends the assignment on its spent review count;
    the rejections that loop made and answered are its own too. A revision saved after it (a person's) is new."""
    if a is None:
        return True
    if a.get("author") == AI:
        return False
    b = basis_of(a) or {}
    if not doc:
        return False
    if doc["doc_id"] != b.get("doc_id"):
        return True
    if int(doc.get("revision_no") or 0) > int(b.get("revision_no") or 0):
        return not reworked_by_own_loop(a, doc)
    return int(run_steps.rejection_count(doc) or 0) > int(b.get("rejection_count") or 0) \
        and doc.get("doc_review_status") != "rejected"


def reworked_by_own_loop(a: dict, doc: dict) -> bool:
    """The document's current revision is a rework of ``a``'s own review loop — its write record proves one AI
    run wrote it (``run_steps.revision_ai_run``, the evidence ``written_by`` reads) and that run ran a ledger request
    made for ``a`` (``run_steps.assignment_ai_runs``: its stage and seq, the loop's rework hop). Anything not proven so
    (a person's later save, an unknown or mixed write, another assignment's or run's write, a failed read) is not."""
    if not a.get("attempt_id") or doc.get("doc_id") != a.get("basis_doc_id"):
        return False
    ai_run = run_steps.revision_ai_run(doc["doc_id"])
    if not ai_run:
        return False
    try:
        return ai_run in run_steps.assignment_ai_runs(a["attempt_id"], a["stage"], a["seq"])
    except Exception:  # noqa: BLE001 — not proven: a new submission, as before
        _log.warning("assignment runs not read attempt=%s stage=%s seq=%s", a.get("attempt_id"), a.get("stage"),
                     a.get("seq"), exc_info=True)
        return False


# ── state writes (W-8 / W-9) and the run events ──────────────────────────────

def move(a: dict, to_state: str, *, fail_cause: Optional[str] = None, verdict: Optional[str] = None) -> dict:
    """``a``'s state moved from its current one (CAS); returns the row read back (the winner's on a lost race)."""
    store.update_state(a["attempt_id"], a["stage"], a["seq"], a["stage_state"], to_state,
                       fail_cause=fail_cause, verdict=verdict if verdict is not None else a.get("verdict"))
    return store.read(a["attempt_id"], a["stage"], a["seq"]) or a


def fail(a: dict, cause: str, ctx=None, *, detail: Optional[dict] = None) -> dict:
    """``a`` failed with ``cause`` (``stage_failed`` once, P-1 §7.1). DONE / FAILED rows stay as they are.
    ``detail`` — the safe detail of a refused start (``node_dispatch._start_failure_info``) —
    is kept on the ``stage_failed`` event as ``fail_detail``."""
    if a["stage_state"] in (DONE, FAILED):
        return a
    moved = move(a, FAILED, fail_cause=cause)
    if moved.get("stage_state") == FAILED and moved.get("fail_cause") == cause:
        extra = {**_assigned_keys(moved), "fail_cause": cause}
        if isinstance(detail, dict) and detail:
            extra["fail_detail"] = dict(detail)
        _event(moved, EV_FAILED, cause, extra, ctx)
    return moved


def _assigned_keys(a: dict) -> dict:
    return {"node_key": a["node_key"], "attempt_id": a["attempt_id"], "stage": a["stage"], "seq": a["seq"],
            "role": a["role"], "actor": a["actor"], "actor_reason": a.get("actor_reason"), "source": a["source"],
            "cause_code": a.get("cause"), "provider_id": a.get("provider_id"),
            "provider_name": a.get("provider_name"), "author": a.get("author"), "decided_at": a["decided_at"]}


def _event(a: dict, cause: str, reason: Optional[str], extra: dict, ctx=None) -> None:
    run_steps.append_run_event(a["run_id"], cause, reason, extra, ctx)


def token_failed(run_id: str, node_key: str, attempt_id: str, stage: str, seq: int, kind: str, recipient: str,
                 ctx=None) -> None:
    run_steps.append_run_event(run_id, EV_TOKEN_FAILED, kind,
                            {"node_key": node_key, "attempt_id": attempt_id, "stage": stage, "seq": seq,
                             "token_kind": kind, "recipient": recipient or None}, ctx)


# ── resolution → assignment (L-2 §2.3) ────────────────────────────────────────

def no_ai(run_starter: Optional[str]) -> str:
    """The run starter's selectable AIs: none (``zero``), some, or not to be told (``unknown``: safe, a wait)."""
    if not run_starter:
        return _UNKNOWN
    try:
        options = availability.selectable_ais(run_starter)
    except Exception:  # noqa: BLE001 — E-07: a registry that cannot be read is no "no AI"
        _log.warning("selectable AIs not read user=%s", run_starter, exc_info=True)
        return _UNKNOWN
    return _ZERO if not options else _SOME


def _a(actor: str, reason: Optional[str] = None, *, source: str, provider_id: Optional[str] = None,
       provider_name: Optional[str] = None, cause: Optional[str] = None) -> dict:
    return {"actor": actor, "actor_reason": reason, "source": source, "provider_id": provider_id,
            "provider_name": provider_name, "cause": cause}


def _review_count(value) -> Optional[int]:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _rounds(count: Optional[int]) -> Optional[int]:
    """The review rounds of a stored count the card takes today, else None (no rounds of its own).

    A non-zero value of the card's own choices (``flow_access.repeat_choices``: -1, 1..the configured max) — the same set
    the card PATCH and the creation copy of the group's default count accept, never a
    frozen (1, 2, 3, -1): a count the policy allows is run as stored. 0 and a value outside today's choices are None."""
    if count is None or count == 0:
        return None
    return count if count in flow_access.repeat_choices() else None


def with_result_review_plan(a: dict, attempt_id: str, author: str, r, stored: dict) -> dict:
    """L-2 §2.8.1: rounds and rework AI of a result review assignment."""
    count = stored.get("review_count")
    # A disabled result review overrides a slot's AI too. Do not turn an unreadable
    # settings store into an automatic approval, or alter explicit not_used reasons.
    if (a["actor"] != NO_REVIEW and getattr(r, "source", None) != STORE_ERROR
            and (count is None or (type(count) is int and count == 0))):
        return _a(NO_REVIEW, NO_REVIEW_SETTING, source=a["source"])
    if a["actor"] != AI:
        return a
    if author != AI:
        return {**a, "review_rounds": 1, "rework_provider_id": None}
    count = _review_count(stored.get("review_count"))
    if getattr(r, "source", None) == "legacy_fields" and count is not None and (count >= 1 or count == -1):
        rounds = count
    else:
        rounds = _rounds(count) or 1
    ra = store.read(attempt_id, RESULT, 0)
    return {**a, "review_rounds": rounds,
            "rework_provider_id": ra["provider_id"] if ra is not None and ra["actor"] == AI else None}


def _preparation_review_count(kind: Optional[str], stored: dict):
    if kind == fields.TEST:
        return stored.get(fields.CASE_REVIEW_COUNT.name, stored.get("review_count"))
    return stored.get("instruction_review_count")


def instruction_review_setting(kind: Optional[str], flow_id: str, node_key: str) -> str:
    """L-2 §2.8.2 ``instruction_review_setting``: no_review / needs_review / unknown."""
    if kind == fields.TEST:
        value = _preparation_review_count(kind, repository.values(flow_id, node_key))
    elif kind == fields.RUN:
        value = repository.stored(flow_id, node_key, "instruction_review_count")
    else:
        return NO_REVIEW_SETTING
    if value is repository.ABSENT or value is None:
        return NO_REVIEW_SETTING
    count = _review_count(value)
    if count == 0:
        return NO_REVIEW_SETTING
    return "needs_review" if _rounds(count) is not None else _UNKNOWN


def review_role_for_instruction(flow_id: str, node: dict, inputs, project_id: Optional[str]):
    r = resolve.resolve_role(flow_id, node, "review", project_id=project_id, inputs=inputs)
    if r.outcome == "no_review" and r.source == "legacy_fields":
        value = (inputs.stored or {}).get("review_ai")
        if isinstance(value, str) and value.strip():
            return resolve.with_availability("review", value, None, "legacy_fields", project_id, True)
        if value not in (None, ""):
            return resolve.Resolution("review", "needs_setup", "store_error", legacy_flag=True)
        return resolve.Resolution("review", "needs_setup", "legacy_fields", legacy_flag=True)
    return r


# (NR): what the ``stage_assigned`` event of a re-requested review carries — the
# ``seq`` it follows and the cause. ``rerequest_cause`` and not ``cause``: ``append_run_event`` spreads its extra keys over
# the event's own payload, whose ``cause`` is ``stage_assigned``.
REREQUEST_OF_SEQ, REREQUEST_CAUSE, USER_COMMAND = "rerequest_of_seq", "rerequest_cause", "user_command"
# What the ``stage_assigned`` event of a review the server chained by itself carries (``start_stage(chained)``).
CHAIN_CAUSE, SERVER_CHAINED = "chain_cause", "server_chained"


def assigned_settings_version(a: dict) -> Optional[int]:
    """Version of the immutable resolution event; older assignments have no such evidence."""
    from flowgate.infra.db.connection import get_store
    rows = get_store()._fetch_all(
        "SELECT payload_json FROM graph_run_events WHERE run_id = ? AND cause = ? ORDER BY event_seq DESC",
        [a["run_id"], EV_ASSIGNED]) or []
    for row in rows:
        data = json.loads(row["payload_json"])
        if (data.get("attempt_id"), data.get("stage"), data.get("seq")) == (a["attempt_id"], a["stage"], a["seq"]):
            return data.get("settings_version")
    return None


def target_provider(a: dict, purpose: str):
    """The provider a purpose calls, ``NONE`` (no rework: no call) or None (no provider: the stage fails)."""
    if a.get("actor") != AI:
        return None
    if purpose in (RESULT_REWORK, INSTRUCTION_REWORK):
        return a.get("rework_provider_id") or NONE
    pid = a.get("provider_id")
    return pid if isinstance(pid, str) and pid.strip() else None


def origin(a: dict, purpose: str, flow_id: str, *, doc: Optional[dict] = None, round_no: Optional[int] = None) -> dict:
    """P-1 §7.2 ``invocation_origin`` of an assigned call (C-3)."""
    target = target_provider(a, purpose)
    return {"origin_kind": "card_assigned", "purpose": purpose, "role": _PURPOSE_ROLE.get(purpose),
            "role_source": a.get("source"), "requested_ai_id": target if isinstance(target, str) and target != NONE
            else None,
            "target": {"flow_id": flow_id, "graph_run_id": a["run_id"], "node_key": a["node_key"],
                       "attempt_id": a["attempt_id"], "stage": a["stage"], "seq": a["seq"],
                       "doc_id": (doc or {}).get("doc_id"),
                       "doc_revision_no": int(doc.get("revision_no") or 0) if doc else None},
            "round_no": round_no}


def ref_of(a: dict) -> dict:
    return {"attempt_id": a["attempt_id"], "stage": a["stage"], "seq": a["seq"]}


def legacy_origin(flow_id: str, run_id: str, node_key: str, attempt_id: Optional[str], stage: Optional[str],
                  purpose: str) -> dict:
    """P-1 §7.2: a card call of a pre-feature attempt (no ``assignment_ref``)."""
    return {"origin_kind": "card_legacy_attempt", "purpose": purpose, "role": _PURPOSE_ROLE.get(purpose),
            "role_source": "legacy_attempt", "requested_ai_id": None,
            "target": {"flow_id": flow_id, "graph_run_id": run_id, "node_key": node_key, "attempt_id": attempt_id,
                       "stage": stage, "seq": 0, "doc_id": None, "doc_revision_no": None}, "round_no": None}


# ── the node's opening (L-2 §2.4) ─────────────────────────────────────────────

def instruction_line_document(flow_id: str, node: dict, plan: dict) -> dict:
    """``{doc_id, written}`` of the card's instruction line (TEST: its TS line) — an invalidated attempt's document
    counts as none."""
    if not plan.get("instruction_type"):
        return {"doc_id": None, "written": False}
    line = card_lines.line_document(flow_id, node["node_key"], card_slots.preparation_slot(node.get("node_type"), node.get("doc_type")), node.get("node_type"),
                                    node.get("doc_type")) or {}
    doc = line.get("document")
    if doc and doc["doc_id"] in run_reads.invalidated_documents(flow_id, node["node_key"]):
        # A TEST card's scenario line keeps its document as the new attempt's write target (never written),
        # as ``settings.instruction_document`` does; any other card's line counts as having none.
        return {"doc_id": doc["doc_id"] if kind_of(node) == fields.TEST else None, "written": False}
    written = bool(doc and doc.get('doc_review_status') != 'rejected' and card_lines.has_body(doc))
    if written and kind_of(node) == fields.TEST and not scenario_has_cases(doc):
        written = False          # A TEST card's scenario is written only with a case; a description is the AI's to write
    return {"doc_id": doc["doc_id"] if doc else None, "written": written}


def one_stage_scenario(flow_id: str, node: dict, plan: dict, stored: dict) -> Optional[str]:
    """The scenario line's document of a TEST card opened in one stage (no instruction stage, not the legacy
    ``scenario_omitted``), written or not. The result stage records it as the node run's ``instruction_doc_id`` and
    hands it to the writer: the writer writes or corrects it and runs it, ``ts_execution`` assembles the report from
    it, and its review and retry take it as their reference."""
    if plan.get("instruction_type") or card_slots.scenario_omitted(stored):
        return None
    line = card_lines.line_document(flow_id, node["node_key"], card_slots.SCENARIO, node.get("node_type"),
                                    node.get("doc_type")) or {}
    return (line.get("document") or {}).get("doc_id")


def _record_scenario_start(scenario: str, run_id: str, node_key: str, attempt_id: str) -> None:
    """The scenario's revision and cases as the one-stage write-and-run finds them at the opening, for the
    report's scenario change section (``scenario_history.scenario_changes_section``). Not recorded: the report has no such
    section; the opening goes on."""
    from flowgate.flow.card.documents import scenario_history  # noqa: PLC0415 — the report owns the record
    try:
        run_steps.isolated(lambda: scenario_history.record_scenario_stage_start(
            scenario, run_id=run_id, node_key=node_key, attempt_id=attempt_id), "fg_scenario_stage_start")
    except Exception:  # noqa: BLE001
        _log.warning("scenario stage start not recorded doc=%s node=%s", scenario, node_key, exc_info=True)


def scenario_has_cases(doc: Optional[dict]) -> bool:
    """A TEST card's scenario (TS) is a specification (contract 2) holding one or more cases with no error; unreadable
    is none. The same standard as the TS approval (``_require_test_gate_for_approval``) and the card's test run
    (``load_spec_ts``), which take a specification only -- a legacy executable TS on a card is the AI's to write again
    as a specification, never a written scenario that the approval or the test run refuses later."""
    if not doc:
        return False
    from flowgate.delivery.verify.runs import service as test_run_service  # noqa: PLC0415 — the TS reader
    from flowgate.delivery.verify.runs import spec as test_spec_service  # noqa: PLC0415
    try:
        text = test_run_service._read_doc_content_or_empty(doc)
        return test_spec_service.is_spec_content(text) and test_spec_service.has_cases(text)
    except Exception:  # noqa: BLE001 — a body that cannot be judged is no case: the card writes its scenario
        _log.warning("scenario cases not read doc=%s", doc.get("doc_id"), exc_info=True)
        return False


_APPROVED_STATES = ("approved", "wf_done")


def approved_scenario(kind: Optional[str], doc_id: Optional[str]) -> bool:
    """A TEST card's written scenario that is already approved. A new attempt takes it as it is and goes on to
    its test run: its approval stands, so no review of it is opened again (a second review of an approved scenario can
    only repeat the approval or end without passing over a document nobody rewrites — the card then stopped with
    nothing to show and nothing a command could move). Unreadable: not approved (its review judges it)."""
    if kind != fields.TEST or not doc_id:
        return False
    try:
        doc = run_steps.document_row(doc_id)
    except Exception:  # noqa: BLE001 — a scenario that cannot be read is reviewed as before
        _log.warning("scenario approval not read doc=%s", doc_id, exc_info=True)
        return False
    return bool(doc) and doc.get("doc_review_status") in _APPROVED_STATES


def report_line(flow_id: str, node: dict, plan: dict) -> tuple[Optional[dict], Optional[dict]]:
    """(line, its live document) of the card's result line of the plan's result type (RUN / TEST: the report line);
    an invalidated attempt's document counts as none."""
    slot = {"TS": card_slots.SCENARIO}.get(plan.get("result_type"), card_slots.REPORT)
    line = card_lines.line_document(flow_id, node["node_key"], slot, node.get("node_type"), node.get("doc_type"))
    if not line:
        return None, None
    doc = line.get("document")
    if doc and doc["doc_id"] in run_reads.invalidated_documents(flow_id, node["node_key"]):
        doc = None
    return line, doc


def result_has_body(kind: Optional[str], doc: Optional[dict]) -> bool:
    if not doc:
        return False
    return card_lines.has_body(doc)


_NOT_WRITTEN_STATES = ("rejected",)                 # judged not to pass: its revision is a new report


def take_written_result(ctx, node: dict, a: dict, issued_to: str, doc: dict, plan: dict,
                        *, author: Optional[dict] = None) -> Optional[str]:
    """A-4: the result stage's report is written already — no writer is asked (no AI, no manual write). The
    report is registered as the node's result with the node token (T-3 when the instruction spent it; a document that
    was submitted or judged already keeps its review state) and goes to this attempt's result review after the commit:
    a person's stage through the binder's ``person_result``, any other (an AI, a wait) through the review opening of a
    finished result (``after_result_work``, its author from the records).

    A report approved before (an earlier attempt's or run's judgement) is no judgement of this attempt: it is recorded
    as taken judged (``run_steps.record_taken_judged``) and reviewed as any other — an AI review, the automatic approval
    or the review's wait — and the binder completes the node only once this attempt's review passed or approved it
    automatically. Returns the dispatch error to record, or None."""
    from flowgate.flow.card.settings.review import assigned as assigned_review  # noqa: PLC0415 — the stages orchestrate on use

    key, flow_id, run_id = node["node_key"], ctx.flow_id, ctx.run_id
    token_id = run_steps.live_dispatch_token(run_id, key)
    if token_id is None:                                                  # T-3
        fresh = run_steps.issue_node_token(flow_id, ctx.project_id, run_steps.root_doc_id(ctx), issued_to, None,
                                            run_id=run_id, node=node, stage=RESULT)
        if fresh is None:
            fail(a, TOKEN_ISSUE_FAILED, ctx)
            token_failed(run_id, key, a["attempt_id"], RESULT, 0, TOKEN_RESULT, issued_to, ctx)
            return TOKEN_ISSUE_FAILED
        run_steps.map_token(fresh["token_id"], run_id, key)
        token_id = fresh["token_id"]
    person = a["actor"] == PERSON
    if not person and a["stage_state"] in (ACTIVE, WAITING):
        move(a, DONE)                                                     # nobody writes: the stage is over
    if not run_steps.register_result(doc["doc_id"], token_id, issued_to):
        return None
    doc_id, doc_type, attempt_id = doc["doc_id"], plan["result_type"], a["attempt_id"]
    if doc.get("doc_review_status") in assigned_review.APPROVED:
        run_steps.record_taken_judged(run_id, key, attempt_id, doc, mark(doc), ctx)

    def follow() -> None:
        run_steps.tell_graph(flow_id, doc_id, doc_type, token_id)
        if not person:
            assigned_review.after_result_work(flow_id, run_id, node, doc_id, attempt_id, author or run_steps.written_by(doc_id),
                                              assigned_review.HELD)

    ctx.jobs.append(follow)
    return None


WAIT_ACTORS = (PERSON, WAIT_SETUP, WAIT_UNAVAILABLE)                 # the waiting write stages (B-6)


def approved_instruction_stopped(row: dict, a: dict) -> bool:
    """The open card's current assignment is its instruction review, that review is over without passing (done
    with ``not_passed:*``) or could not start (failed), and the instruction it judged is approved. A review still
    working, a passed one, a person's rework wait (``issues``) and an instruction that is not approved are not: their
    own paths move them. Unreadable: no (the card keeps its wait)."""
    if row.get("status") != "open" or row.get("result_doc_id") or a.get("stage") != INSTRUCTION_REVIEW:
        return False
    if a.get("stage_state") == DONE:
        if not str(a.get("verdict") or "").startswith(NOT_PASSED):
            return False
    elif a.get("stage_state") != FAILED:
        return False
    doc_id = row.get("instruction_doc_id")
    if not doc_id:
        return False
    try:
        doc = run_steps.document_row(doc_id)
    except Exception:  # noqa: BLE001 — a state that cannot be read replaces nothing
        _log.warning("approved instruction not judged node=%s", row.get("node_key"), exc_info=True)
        return False
    return bool(doc) and doc.get("doc_review_status") in _APPROVED_STATES


def scenario_without_cases(node: dict, row: dict, a: dict) -> bool:
    """The open TEST card's current assignment is its scenario review and the scenario under review holds no
    case a run can take (``scenario_has_cases``) — the scenario was never written as cases."""
    if kind_of(node) != fields.TEST or a.get("stage") != INSTRUCTION_REVIEW:
        return False
    doc_id = row.get("instruction_doc_id")
    if not doc_id or row.get("result_doc_id") or row.get("status") != "open":
        return False
    return not scenario_has_cases(run_steps.document_row(doc_id))


def _same_assignment(a: dict, now: dict) -> bool:
    """The recorded write assignment and the one the role resolves to now are the same (actor and AI)."""
    if a["actor"] != now["actor"]:
        return False
    if a["actor"] in (AI, WAIT_UNAVAILABLE):
        return a.get("provider_id") == now.get("provider_id")
    return True


def _row_dispatch(row: Optional[dict]) -> dict:
    row = row or {}
    out = {"token_issued": bool(row.get("dispatch_token_issued")), "mention_id": row.get("dispatch_mention_id"),
           "issued_to": row.get("dispatch_issued_to")}
    if row.get("dispatch_error_code"):
        out["error_code"] = row["dispatch_error_code"]
    return out
