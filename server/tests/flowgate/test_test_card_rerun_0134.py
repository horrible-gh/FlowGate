"""F134 (테스트카드+플로우 오류): what was left after the test server check of 930a45f.

* A TEST card's scenario is saved as a specification only: a legacy body is refused whatever it replaces (a legacy
  scenario with cases passed its review and was then refused by the card's approval on every run).
* A rejected server report (TSR) of a TEST card is never reviewed again as it is: the explicit command runs the test
  again as a new attempt that keeps the card's documents (the review could not start and the wait became an error).
* The report projects its run's own record: no case is "kept from an earlier record" of the run itself, and a record
  with no source to measure does not claim to match the current source.
* The writer of a scenario that already has a body is told to rewrite it as a specification (never "no body yet, keep
  the header as it is").

The same path on the real DB (rejected report -> command -> the test run again -> completed) is
``test_test_card_rerun_flow_0134``.
"""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from flowgate.delivery.verify.runs import card_changes
from flowgate.delivery.verify.runs import service as test_run_service
from flowgate.delivery.verify.runs import spec
from flowgate.flow.card.settings.stages import assignment as sa

LEGACY_TS = "## 테스트 케이스\n\n### TC-1: smoke\n- cmd: python --version\n- 기대: exits 0\n"
SPEC = (
    "---\nproject: flowgate\ntype: TS\ntest_contract_version: 2\n---\n# 시험사양\n\n## 시험 사양\n\n"
    "### TC-001: 화면에 잠금 배지가 보인다\n- category: normal\n- requirement: AC-1\n- execution_mode: manual\n"
    "- required: true\n- procedure: 문서를 연다\n- expected: 잠금 배지 표시\n- check_points: UI\n"
)
TEST_NODE = {"node_key": "gn_t", "node_type": "document", "doc_type": "TS"}
RUN_NODE = {"node_key": "gn_r", "node_type": "document", "doc_type": "D"}


# ── a TEST card's scenario is a specification only ───────────────────────────

@pytest.mark.parametrize("existing", [LEGACY_TS, SPEC, "", None])
def test_a_test_card_scenario_is_never_saved_in_the_legacy_grammar(existing):
    from flowgate.workspace.document.inbox import routes as inbox

    resp = inbox._spec_ts_submission_failure(LEGACY_TS, existing, card_scenario=True)
    assert resp is not None and resp.status_code == 400
    body = json.loads(resp.body)
    assert body["error"]["code"] == "invalid_spec"
    assert body["error"]["details"]["errors"][0]["code"] == "legacy_not_revisable"
    assert "test_contract_version: 2" in body["error_message"] and "TC-001" in body["error_message"]
    assert body.get("help_url") == "/flowgate/api/v1/help/items/authoring_guide/TS"
    assert inbox._spec_ts_submission_failure(SPEC, existing, card_scenario=True) is None


def test_a_legacy_ts_outside_a_card_is_still_revised_as_legacy():
    from flowgate.workspace.document.inbox import routes as inbox

    assert inbox._spec_ts_submission_failure(LEGACY_TS, LEGACY_TS) is None
    assert inbox._spec_ts_submission_failure(LEGACY_TS, LEGACY_TS, card_scenario=False) is None


def test_the_scenario_line_of_a_test_card_is_told_from_any_other_ts(monkeypatch):
    from flowgate.flow.card.document_edit.rules import type_rules
    from flowgate.flow.card.documents import repository

    rows = [{"node_key": "gn_t", "slot": "scenario", "doc_type": "TS", "doc_id": "f.0002-TS"},
            {"node_key": "gn_t", "slot": "report", "doc_type": "TSR", "doc_id": "f.0003-TSR"}]
    monkeypatch.setattr(repository, "rows", lambda flow_id, *a: rows)

    def doc(doc_id, type_code="TS"):
        return {"doc_id": doc_id, "group_id": "f", "type_code": type_code}

    assert type_rules.card_scenario(doc("f.0002-TS")) is True
    assert type_rules.card_scenario(doc("f.0009-TS")) is False            # a TS outside a card
    assert type_rules.card_scenario(doc("f.0003-TSR", "TSR")) is False
    assert type_rules.card_scenario(None) is False

    def broken(flow_id, *a):
        raise RuntimeError("card lines not read")

    monkeypatch.setattr(repository, "rows", broken)
    assert type_rules.card_scenario(doc("f.0002-TS")) is False            # judged as a document outside a card


# ── the report says what its run recorded ────────────────────────────────────

def _stored(**meta):
    return [{"kind": "case", "case_no": "TC-001", "case_title": "t", "expect": "잠금 배지 표시", "case_status": "PASS",
             "actual": "ok", "case_meta": spec.case_row_to_meta({"evidence": [], **meta})}]


def _projected(monkeypatch, stored):
    from flowgate.delivery.verify.runs import evidence

    monkeypatch.setattr(test_run_service, "_read_doc_content_or_empty", lambda d: SPEC)
    monkeypatch.setattr(evidence, "tagged", lambda d: [])
    [row] = card_changes.current_rows({"doc_id": "d_ts", "group_id": "f"}, {"run_id": "run_9"}, stored)
    return row


def test_the_report_carries_nothing_from_its_own_run(monkeypatch):
    """Every evidence line read "kept from an earlier record: <this run>" and a review rejected the report for it."""
    row = _projected(monkeypatch, _stored(result_origin="automated", carried_from_run_id=None))
    assert (row["status"], row["actual"]) == ("PASS", "ok")
    assert (row["result_origin"], row["carried_from_run_id"]) == ("automated", None)


def test_a_result_really_carried_from_an_earlier_run_keeps_that_run(monkeypatch):
    row = _projected(monkeypatch, _stored(result_origin="carried", carried_from_run_id="run_3"))
    assert (row["result_origin"], row["carried_from_run_id"]) == ("carried", "run_3")


def test_a_report_with_no_source_does_not_claim_to_match_the_source():
    no_source = test_run_service._tsr_basis_section({"live_verdict": {"state": "valid", "reasons": []}}, "ko")
    assert "현재 소스와 같음" not in no_source and "비교할 소스 없음" in no_source
    measured = test_run_service._tsr_basis_section(
        {"test_basis": {"basis_id": "b1"}, "live_verdict": {"state": "valid", "reasons": []}}, "ko")
    assert "현재 소스와 같음" in measured and "비교할 소스 없음" not in measured


# ── a rejected server report: the command runs the test again ────────────────

RR = {"stage": sa.RESULT_REVIEW, "stage_state": sa.DONE, "actor": sa.AI, "author": sa.AI, "attempt_id": "att_1",
      "seq": 0, "verdict": sa.NOT_PASSED + "review_count_exhausted", "basis_doc_id": "d_tsr"}
TSR = {"doc_id": "d_tsr", "type_code": "TSR", "doc_review_status": "rejected"}


def _review_row(**over):
    return {"node_key": "gn_t", "status": "review", "stage": sa.RESULT, "instruction_doc_id": "d_ts",
            "result_doc_id": "d_tsr", **over}


def _due(monkeypatch, rr, doc, node=TEST_NODE, row=None):
    monkeypatch.setattr(sa, "current_review_assignment", lambda attempt, stage: rr)
    monkeypatch.setattr(sa.run_steps, "document_row", lambda d: doc)
    return sa.report_rerun_due(node, row or _review_row(), "att_1")


@pytest.mark.parametrize("rr, doc, due", [
    (RR, TSR, True),                                                        # reviewed once, not passed
    ({**RR, "stage_state": sa.FAILED, "verdict": None}, TSR, True),         # its review could not start again
    ({**RR, "stage_state": sa.ACTIVE, "verdict": None}, TSR, False),        # a review is working
    ({**RR, "verdict": sa.PASSED}, TSR, False),
    ({**RR, "verdict": sa.AUTO_APPROVED}, TSR, False),
    (RR, {**TSR, "doc_review_status": "revised"}, False),                   # a new report waits for its review
    (RR, {**TSR, "doc_review_status": "approved"}, False),
    (RR, {**TSR, "type_code": "TR"}, False),
    (RR, None, False),
    (None, TSR, False),
])
def test_a_rejected_server_report_is_due_for_a_rerun(monkeypatch, rr, doc, due):
    assert _due(monkeypatch, rr, doc) is due


def test_only_a_test_card_in_review_is_rerun(monkeypatch):
    assert _due(monkeypatch, RR, TSR, node=RUN_NODE) is False
    assert _due(monkeypatch, RR, TSR, row=_review_row(status="open")) is False
    assert _due(monkeypatch, RR, TSR, row=_review_row(result_doc_id=None)) is False


def _command(monkeypatch, doc):
    monkeypatch.setattr(sa, "role_card", lambda n: True)
    monkeypatch.setattr(sa, "enabled", lambda: True)
    monkeypatch.setattr(sa.run_steps, "held_nodes", lambda f: set())
    monkeypatch.setattr(sa.run_reads, "active_attempt_id", lambda *a: "att_1")
    monkeypatch.setattr(sa, "current_stage_assignment", lambda *a: RR)
    monkeypatch.setattr(sa, "current_review_assignment", lambda attempt, stage: RR)
    monkeypatch.setattr(sa.run_steps, "document_row", lambda d: doc)
    ctx = SimpleNamespace(node_rows={"gn_t": TEST_NODE}, flow_id="f", run_id="r")
    return sa.needs_dispatch(ctx, _review_row())


def test_the_command_runs_the_test_again_instead_of_reviewing_the_rejected_report(monkeypatch):
    assert _command(monkeypatch, TSR) == sa.REPORT_RERUN
    assert _command(monkeypatch, {**TSR, "doc_review_status": "revised"}) == sa.NONE


def test_a_held_card_is_not_rerun(monkeypatch):
    _command(monkeypatch, TSR)
    monkeypatch.setattr(sa.run_steps, "held_nodes", lambda f: {"gn_t"})
    ctx = SimpleNamespace(node_rows={"gn_t": TEST_NODE}, flow_id="f", run_id="r")
    assert sa.needs_dispatch(ctx, _review_row()) == sa.NONE


def test_only_a_node_in_review_is_replaced_for_a_rerun(monkeypatch):
    from flowgate.flow.graph.engine.nodes import dispatch

    assert dispatch.REPORT_RERUN_VERDICT == sa.REPORT_RERUN
    monkeypatch.setattr(dispatch.card_settings_ports, "stage_needs_dispatch", lambda ctx, row: sa.REPORT_RERUN)
    assert dispatch.report_rerun(None, {"status": "review"}) is True
    assert dispatch.report_rerun(None, {"status": "open"}) is False
    assert dispatch.redispatch_kind(None, {"status": "open"}) is None      # no open node is re-dispatched by it
    monkeypatch.setattr(dispatch.card_settings_ports, "stage_needs_dispatch", lambda ctx, row: sa.NONE)
    assert dispatch.report_rerun(None, {"status": "review"}) is False


def test_a_rerun_keeps_the_card_s_documents(monkeypatch):
    """The replaced attempt's scenario and report stay the card's, as a reinterpreted wait's do."""
    from flowgate.flow.graph.store import run_store

    seen = {}

    def read(sql, params):
        seen.update(sql=sql, params=list(params))
        return []

    monkeypatch.setattr(run_store, "_all", read)
    assert run_store.invalidated_token_ids("r", "gn_t") == []
    assert seen["params"] == ["r", "gn_t", *run_store.KEPT_DOCUMENT_REASONS]
    assert "NOT IN (?, ?, ?)" in seen["sql"]
    assert run_store.KEPT_DOCUMENT_REASONS == ("stage_reinterpret", "report_rerun", "approved_instruction")


def _refusal(monkeypatch, attempt, *, rerun_due=True, completion=None):
    from flowgate.flow.graph.engine.nodes import dispatch
    from flowgate.flow.graph.engine.run import apply as run_apply, result_binder
    from flowgate.flow.graph.ports import card_settings_ports
    from flowgate.flow.graph.run.execution import service as execution

    monkeypatch.setattr(execution.fencing, "exclusive_held", lambda f: True)
    monkeypatch.setattr(dispatch, "report_rerun", lambda ctx, row: rerun_due)
    monkeypatch.setattr(dispatch, "redispatch_kind", lambda ctx, row: None)
    monkeypatch.setattr(execution.hold, "held", lambda f: ())
    monkeypatch.setattr(execution, "_time_machine", lambda: SimpleNamespace(busy=lambda f: False))
    monkeypatch.setattr(execution.run_store, "_one",
                        lambda sql, params: attempt if "FROM graph_node_attempts" in sql else None)
    monkeypatch.setattr(card_settings_ports, "ai_working", lambda *a: False)
    monkeypatch.setattr(run_apply, "read_run_state", lambda ctx: None)
    monkeypatch.setattr(result_binder, "next_missing_event", lambda *a: completion)
    ctx = SimpleNamespace(flow_id="f", run_id="r")
    return lambda **kw: execution._reopen_refusal(ctx, _review_row(), "att_1", **kw)


def test_a_rerun_is_not_refused_for_the_report_it_replaces(monkeypatch):
    attempt = {"result_doc_id": "d_tsr", "result_commit": "abc", "integration_status": "none"}
    refusal = _refusal(monkeypatch, attempt)
    assert refusal(rerun=True) is None
    assert refusal() == "assignment"                    # any other node in review is never replaced
    attempt["integration_status"] = "integrating"
    assert refusal(rerun=True) == "integrating"


def test_a_rerun_is_judged_again_inside_the_guard(monkeypatch):
    attempt = {"result_doc_id": "d_tsr", "result_commit": None, "integration_status": None}
    assert _refusal(monkeypatch, attempt, rerun_due=False)(rerun=True) == "assignment"
    ready = SimpleNamespace(kind="review_approved")
    assert _refusal(monkeypatch, attempt, completion=ready)(rerun=True) == "result_exists"


# ── the writer is told what the scenario really is ───────────────────────────

def _mention(**over):
    from flowgate.ai.prompt.mention import service as mention_service

    params = {"project": "flowgate", "module": "v02test", "group": "0134", "parent_type": "TS",
              "parent_doc_number": "TS0002", "parent_title": "t", "parent_doc_id": "TS0002",
              "parent_canonical_doc_id": "flowgate.v02test.0134.0002-TS", "head_type": "TS", "head_status": "pending",
              "scratch_dir": "S", "raw_token": "RAW", "api_base_url": "http://h/flowgate/api/v1",
              "action_scope": "edit", **over}
    text = mention_service.build_mention(**params)
    _rest, task = mention_service.terminal_prompt.split(text)
    start = text.index("## Writing instructions") if "## Writing instructions" in text else 0
    end = text.find("\n\n## ", start + 1)
    return text, text[start:end if end != -1 else len(text)], (task or {}).get("kind")


def test_a_scenario_that_has_a_body_is_rewritten_as_a_specification_not_written_first():
    """The writer of a new attempt was told "no body yet / keep the header as it is" over a legacy scenario and kept the
    legacy form, leaving the contract declaration out."""
    _text, section, kind = _mention(first_write=True, spec_rewrite=True)
    assert "flowgate.v02test.0134.0002-TS" in section and "already has a body" in section
    assert "test_contract_version: 2" in section and "TC-001" in section and "legacy grammar" in section
    assert "no body yet" not in section and "first write" not in section
    assert "no review feedback" in section
    assert kind == "edit"                                # never "write the first body of the empty card / keep the header"


def test_an_empty_scenario_is_still_a_first_write():
    text, section, kind = _mention(first_write=True)
    assert "no body yet" in section and kind == "first_write"
    assert _mention(first_write=True, spec_rewrite=False)[0] == text
    assert _mention(spec_rewrite=True)[0] == _mention()[0]          # read only with a first write


@pytest.mark.parametrize("scope, stage, type_code, body, rewrite", [
    ("edit", "instruction", "TS", True, True),
    ("edit", "instruction", "TS", False, False),          # an empty scenario: the first write
    ("edit", "instruction", "T", True, False),            # a run card's instruction keeps its wording
    ("edit", "result", "TS", True, False),
    ("new", "instruction", "TS", True, False),
])
def test_the_start_tells_a_rewrite_from_a_first_write(monkeypatch, scope, stage, type_code, body, rewrite):
    from flowgate.flow.card.documents import lines as card_lines
    from flowgate.flow.graph.engine.nodes import ai_node_starter

    monkeypatch.setattr(card_lines, "has_body", lambda doc: body)
    parent = {"doc_id": "f.0002-TS", "type_code": type_code}
    assert ai_node_starter._scenario_rewrite(scope, {"stage": stage}, parent) is rewrite
    assert ai_node_starter._scenario_rewrite(scope, {"stage": stage}, None) is False
