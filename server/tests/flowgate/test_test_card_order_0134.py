"""F134 (테스트카드+플로우 오류): a TEST card runs in order and a rejected document is reworked by the card's AI.

* A TS holds one or more cases a run can take, or it is not a scenario: a description with no case block is refused
  at save (it used to pass as a "legacy" TS and leave a scenario of zero cases), with each problem and the TS help.
* A TEST card's scenario counts as written only with a case: a description put in from outside has the card's AI
  write the cases instead of going straight to review.
* An explicit command on a scenario review over a scenario with no case opens a new attempt (the writing stage),
  never the same review again.
* A rejected document is reworked by the card's AI whoever wrote it — today's write AI, else the reviewer itself —
  so the review never stops on ``review_loop_rework_without_reworker``.
"""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from flowgate.delivery.verify.runs import service as test_run_service
from flowgate.delivery.verify.runs import spec
from flowgate.flow.card.settings.stages import assignment as sa

DESCRIPTION = (
    "---\nproject: flowgate\ntype: TS\n---\n# TS-3: F57 화면 확인\n\n"
    "폴리시 레이어 화면에서 버튼과 문구가 바뀌었는지 확인한다.\n"
)
LEGACY_TS = "## 테스트 케이스\n\n### TC-1: smoke\n- cmd: python --version\n- 기대: exits 0\n"
SPEC = (
    "---\nproject: flowgate\ntype: TS\ntest_contract_version: 2\n---\n# 시험사양\n\n## 시험 사양\n\n"
    "### TC-001: 화면에 잠금 배지가 보인다\n- category: normal\n- requirement: AC-1\n- execution_mode: manual\n"
    "- required: true\n- procedure: 문서를 연다\n- expected: 잠금 배지 표시\n- check_points: UI\n"
)
EMPTY_SPEC = "---\ntest_contract_version: 2\n---\n# 시험사양\n\n## 시험 사양\n\n"


# ── a TS needs a case ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("text, ok", [(SPEC, True), (LEGACY_TS, True), (DESCRIPTION, False), (EMPTY_SPEC, False),
                                      ("", False)])
def test_a_ts_holds_a_case_or_it_is_no_scenario(text, ok):
    assert spec.has_cases(text) is ok
    errors = spec.case_errors(text)
    assert (errors == []) is ok
    if not ok:
        assert errors[0]["code"] in ("no_cases", "missing_spec_section")


def test_a_description_with_no_case_is_refused_at_save_with_the_ts_help():
    from flowgate.workspace.document.inbox import routes as inbox

    assert inbox._spec_ts_submission_failure(SPEC) is None
    assert inbox._spec_ts_submission_failure(LEGACY_TS) is None
    resp = inbox._spec_ts_submission_failure(DESCRIPTION)
    assert resp is not None and resp.status_code == 400
    body = json.loads(resp.body)
    assert body["error"]["code"] == "invalid_spec"
    assert body["error"]["details"]["errors"][0]["code"] == "no_cases"
    assert "TC-001" in body["error_message"] and "test_contract_version: 2" in body["error_message"]
    assert body.get("help_url") == "/flowgate/api/v1/help/items/authoring_guide/TS"


# ── a TEST card's scenario is written only with a case ───────────────────────

TEST_NODE = {"node_key": "gn_t", "node_type": "document", "doc_type": "TS"}


def _line(monkeypatch, body, *, status=None):
    doc = {"doc_id": "d_ts", "doc_review_status": status, "_body": body}
    monkeypatch.setattr(sa.card_slots, "preparation_slot", lambda *a: "scenario")
    monkeypatch.setattr(sa.card_lines, "line_document", lambda *a: {"document": doc})
    monkeypatch.setattr(sa.card_lines, "has_body", lambda d: bool(d and d["_body"].strip()))
    monkeypatch.setattr(sa.run_reads, "invalidated_documents", lambda *a: set())
    monkeypatch.setattr(test_run_service, "_read_doc_content_or_empty", lambda d: d["_body"])
    return doc


# F134 (2): a card's approval and test run take a specification only, so a legacy TS is no written scenario either.
@pytest.mark.parametrize("body, written", [(SPEC, True), (LEGACY_TS, False), (DESCRIPTION, False), (EMPTY_SPEC, False)])
def test_a_test_card_scenario_is_written_only_with_a_case(monkeypatch, body, written):
    _line(monkeypatch, body)
    found = sa.instruction_line_document("f", TEST_NODE, {"instruction_type": "TS"})
    assert found == {"doc_id": "d_ts", "written": written}


@pytest.mark.parametrize("body, written", [(SPEC, True), (LEGACY_TS, False), (DESCRIPTION, False)])
def test_the_writing_stage_judges_a_test_card_scenario_the_same_way(monkeypatch, body, written):
    """F134 (1): the instruction stage's own start (``settings.instruction_document`` -> ``_instruction_job``) used to
    count any body as written, so a description went straight to the scenario review as a person's document."""
    from flowgate.flow.card.settings import settings

    _line(monkeypatch, body)
    monkeypatch.setattr(settings, "_assigned", lambda *a: ("att_1", {"instruction_type": "TS"}))
    monkeypatch.setattr(settings.card_slots, "preparation_slot", lambda *a: "scenario")
    found = settings.instruction_document("f", TEST_NODE)
    assert found == {"doc_type": "TS", "doc_id": "d_ts", "written": written}


def test_the_writing_stage_keeps_the_body_rule_for_a_run_card(monkeypatch):
    from flowgate.flow.card.settings import settings

    _line(monkeypatch, DESCRIPTION)
    monkeypatch.setattr(settings, "_assigned", lambda *a: ("att_1", {"instruction_type": "T"}))
    monkeypatch.setattr(settings.card_slots, "preparation_slot", lambda *a: "instruction")
    node = {"node_key": "gn_r", "node_type": "document", "doc_type": "D"}
    assert settings.instruction_document("f", node)["written"] is True


# ── a legacy body replaces only a legacy TS ──────────────────────────────────

@pytest.mark.parametrize("existing, refused", [(DESCRIPTION, True), ("", True), (SPEC, True), (LEGACY_TS, False),
                                               (None, False)])
def test_a_legacy_body_replaces_only_a_legacy_ts_with_cases(existing, refused):
    """F134 (2): a description has no contract marker either, and the TS help keeps the legacy grammar for "an existing
    legacy TS" -- so the card's AI wrote legacy cases over it, which the approval refused (``scenario_no_cases``)."""
    from flowgate.workspace.document.inbox import routes as inbox

    resp = inbox._spec_ts_submission_failure(LEGACY_TS, existing)
    assert (resp is not None) is refused
    if refused:
        body = json.loads(resp.body)
        assert body["error"]["details"]["errors"][0]["code"] == "legacy_not_revisable"
        assert "test_contract_version: 2" in body["error_message"]
    assert inbox._spec_ts_submission_failure(SPEC, existing) is None       # a specification is taken over anything


def test_a_run_card_instruction_keeps_its_body_rule(monkeypatch):
    _line(monkeypatch, DESCRIPTION)
    node = {"node_key": "gn_r", "node_type": "document", "doc_type": "RUN"}
    monkeypatch.setattr(sa, "kind_of", lambda n: sa.fields.RUN)
    assert sa.instruction_line_document("f", node, {"instruction_type": "T"})["written"] is True


# ── an explicit command goes back to writing a scenario with no case ─────────

def _command(monkeypatch, a, body):
    monkeypatch.setattr(sa, "role_card", lambda n: True)
    monkeypatch.setattr(sa, "enabled", lambda: True)
    monkeypatch.setattr(sa.run_steps, "held_nodes", lambda f: set())
    monkeypatch.setattr(sa.run_reads, "active_attempt_id", lambda *a: "att_1")
    monkeypatch.setattr(sa, "current_stage_assignment", lambda *args: a)
    monkeypatch.setattr(sa.run_steps, "document_row", lambda d: {"doc_id": d, "_body": body})
    monkeypatch.setattr(test_run_service, "_read_doc_content_or_empty", lambda d: d["_body"])
    ctx = SimpleNamespace(node_rows={"gn_t": TEST_NODE}, flow_id="f", run_id="r")
    row = {"node_key": "gn_t", "status": "open", "stage": sa.INSTRUCTION, "instruction_doc_id": "d_ts",
           "result_doc_id": None}
    return sa.needs_dispatch(ctx, row)


@pytest.mark.parametrize("state", [sa.FAILED, sa.WAITING, sa.DONE])
def test_a_scenario_review_over_no_case_is_reopened_at_the_writing_stage(monkeypatch, state):
    a = {"stage": sa.INSTRUCTION_REVIEW, "stage_state": state, "actor": sa.AI, "attempt_id": "att_1", "seq": 0}
    assert _command(monkeypatch, a, DESCRIPTION) == sa.REOPEN_NEW_ATTEMPT


def test_a_scenario_review_with_cases_is_requested_again_as_before(monkeypatch):
    a = {"stage": sa.INSTRUCTION_REVIEW, "stage_state": sa.FAILED, "actor": sa.AI, "attempt_id": "att_1", "seq": 0}
    assert _command(monkeypatch, a, SPEC) == sa.NONE


# ── a rejected document is reworked by the card's AI ─────────────────────────

class _Store:
    def __init__(self):
        self.rows = []

    def read(self, *a):
        return None

    def has_any(self, *a):
        return True

    def insert_if_absent(self, row):
        self.rows.append(row)
        return row, True


def _start_review(monkeypatch, *, author, rejected, write_ai, explicit=True):
    store = _Store()
    monkeypatch.setattr(sa, "store", store)
    monkeypatch.setattr(sa.run_steps, "require_guard", lambda f: None)
    monkeypatch.setattr(sa, "enabled", lambda: True)
    monkeypatch.setattr(sa, "_initialize_pending", lambda *a: None)
    monkeypatch.setattr(sa.run_reads, "project_of", lambda f: "p")
    monkeypatch.setattr(sa.resolve, "read_card_role_inputs", lambda *a: SimpleNamespace(stored={}))
    monkeypatch.setattr(sa, "instruction_reviewer_assignment", lambda *a: {
        "actor": sa.AI, "source": "slot", "provider_id": "ai_reviewer", "provider_name": "Reviewer",
        "review_rounds": 1, "rework_provider_id": None})
    worker = SimpleNamespace(outcome="ai", provider_id="ai_writer") if write_ai else \
        SimpleNamespace(outcome="person", provider_id=None)
    monkeypatch.setattr(sa.resolve, "resolve_role", lambda *a, **k: worker)
    monkeypatch.setattr(sa, "_slot_value", lambda *a: (None, None))
    monkeypatch.setattr(sa.repository, "settings_version", lambda *a: 1)
    monkeypatch.setattr(sa, "_event", lambda *a, **k: None)
    monkeypatch.setattr(sa, "_assigned_keys", lambda s: {})
    monkeypatch.setattr(sa, "_rounds", lambda c: None)
    monkeypatch.setattr(sa.run_steps, "document_row",
                        lambda d: {"doc_id": d, "doc_review_status": "rejected" if rejected else "submitted"})
    basis = {"doc_id": "d_ts", "revision_no": 2, "rejection_count": 1}
    row = sa.start_stage("f", {"run_id": "r", "started_by": "u"}, TEST_NODE, "att_1", sa.INSTRUCTION_REVIEW, 1,
                         author=author, basis=basis, explicit_retry=explicit)
    return row


@pytest.mark.parametrize("author", ["person", "unknown"])
def test_a_rejected_scenario_anyone_wrote_is_reworked_by_the_write_ai(monkeypatch, author):
    row = _start_review(monkeypatch, author=author, rejected=True, write_ai=True)
    assert (row["actor"], row["provider_id"], row["rework_provider_id"]) == (sa.AI, "ai_reviewer", "ai_writer")


def test_with_no_write_ai_the_reviewer_reworks_the_rejected_document(monkeypatch):
    row = _start_review(monkeypatch, author="person", rejected=True, write_ai=False)
    assert row["rework_provider_id"] == "ai_reviewer"


def test_a_rejected_document_is_reworked_on_an_automatic_retry_too(monkeypatch):
    row = _start_review(monkeypatch, author="person", rejected=True, write_ai=True, explicit=False)
    assert row["rework_provider_id"] == "ai_writer"


def test_a_person_s_scenario_is_reworked_by_the_card_ai_from_its_first_review(monkeypatch):
    """F134 (3): a rejection of a person's scenario goes on to the card AI's rework, never ``manual_write_wait``."""
    row = _start_review(monkeypatch, author="person", rejected=False, write_ai=True)
    assert row["rework_provider_id"] == "ai_writer"


def test_a_person_s_run_card_instruction_that_is_not_rejected_keeps_no_ai_rework(monkeypatch):
    monkeypatch.setattr(sa, "kind_of", lambda n: sa.fields.RUN)
    row = _start_review(monkeypatch, author="person", rejected=False, write_ai=True)
    assert row["rework_provider_id"] is None


# ── a second start of a running attempt is no failure ────────────────────────

class _Refused(Exception):
    def __init__(self, code):
        super().__init__(f"409 {code}")
        self.detail = {"code": code, "run_id": "aiv2_20261203_000014"}


@pytest.mark.parametrize("code, running, recorded", [("run_in_progress", True, False),
                                                     ("run_in_progress", False, True),
                                                     ("no_enabled_provider", True, True)])
def test_a_second_start_of_a_running_attempt_is_not_recorded_as_a_failure(monkeypatch, code, running, recorded):
    from flowgate.flow.graph.engine.nodes import dispatch

    def starter(job):
        raise _Refused(code)

    seen = []
    monkeypatch.setattr(dispatch, "_ai_starter", starter)
    monkeypatch.setattr(dispatch.graph_execution_hooks, "call", lambda action, *a, **k: False)
    monkeypatch.setattr(dispatch.run_store, "_one", lambda sql, params: {"present": 1} if running else None)
    monkeypatch.setattr(dispatch, "record_ai_failure", lambda job: seen.append(job))
    dispatch.start_ai({"run_id": "r", "node_key": "gn_t", "stage": "result", "graph_attempt_id": "att_1"})
    assert bool(seen) is recorded


# ── F134 (7): a new attempt rewrites the card's own scenario ─────────────────

def _invalidated_line(monkeypatch, body=SPEC, status="approved"):
    doc = _line(monkeypatch, body, status=status)
    monkeypatch.setattr(sa.run_reads, "invalidated_documents", lambda *a: {"d_ts"})
    return doc


@pytest.mark.parametrize("body", [SPEC, LEGACY_TS, DESCRIPTION])
def test_a_new_attempt_writes_into_the_test_card_s_scenario_line(monkeypatch, body):
    """F134 (7): the scenario an invalidated attempt wrote counted as none, so the writing job had no target and was
    handed the Flow's root (the requirement) -- the AI found it written and the card stopped red. The TEST card's
    scenario line keeps its document as the write target, never as a written scenario."""
    from flowgate.flow.card.settings import settings

    _invalidated_line(monkeypatch, body)
    monkeypatch.setattr(settings, "_assigned", lambda *a: ("att_2", {"instruction_type": "TS"}))
    monkeypatch.setattr(settings.card_slots, "preparation_slot", lambda *a: "scenario")
    assert settings.instruction_document("f", TEST_NODE) == {"doc_type": "TS", "doc_id": "d_ts", "written": False}
    assert sa.instruction_line_document("f", TEST_NODE, {"instruction_type": "TS"}) == {"doc_id": "d_ts",
                                                                                        "written": False}


def test_a_new_attempt_of_a_run_card_still_writes_a_new_instruction(monkeypatch):
    from flowgate.flow.card.settings import settings

    _invalidated_line(monkeypatch, DESCRIPTION)
    monkeypatch.setattr(settings, "_assigned", lambda *a: ("att_2", {"instruction_type": "T"}))
    monkeypatch.setattr(settings.card_slots, "preparation_slot", lambda *a: "instruction")
    monkeypatch.setattr(sa, "kind_of", lambda n: sa.fields.RUN)
    node = {"node_key": "gn_r", "node_type": "document", "doc_type": "D"}
    assert settings.instruction_document("f", node) == {"doc_type": "T", "doc_id": None, "written": False}
    assert sa.instruction_line_document("f", node, {"instruction_type": "T"}) == {"doc_id": None, "written": False}


def test_the_new_attempt_s_writing_job_edits_the_scenario_with_the_root_as_reference(monkeypatch):
    from flowgate.flow.graph.engine.nodes import dispatch

    monkeypatch.setattr(dispatch.card_settings_ports, "instruction_document",
                        lambda *a: {"doc_type": "TS", "doc_id": "d_ts", "written": False})
    recorded = []
    monkeypatch.setattr(dispatch, "_record_instruction", lambda job, doc_id: recorded.append(doc_id))
    job = {"flow_id": "f", "run_id": "r", "node_key": "gn_t", "node": TEST_NODE, "issued_to": "u",
           "provider_id": "ai_writer", "doc_ref": "f.0001-R", "graph_attempt_id": "att_2",
           "instruction": {"doc_type": "TS", "provider_id": "ai_writer"}}
    out = dispatch._instruction_job(job)
    assert (out["action_scope"], out["target_doc_id"], out["result_doc_type"]) == ("edit", "d_ts", "TS")
    assert out["ref_doc_ids"] == ["f.0001-R"] and recorded == ["d_ts"]


# ── a TEST card's server report is reviewed with no rework ───────────────────

def _start_result_review(monkeypatch, kind):
    store = _Store()
    monkeypatch.setattr(sa, "store", store)
    monkeypatch.setattr(sa.run_steps, "require_guard", lambda f: None)
    monkeypatch.setattr(sa, "enabled", lambda: True)
    monkeypatch.setattr(sa, "_initialize_pending", lambda *a: None)
    monkeypatch.setattr(sa.run_reads, "project_of", lambda f: "p")
    monkeypatch.setattr(sa.resolve, "read_card_role_inputs", lambda *a: SimpleNamespace(stored={"review_count": 2}))
    monkeypatch.setattr(sa.resolve, "resolve_role", lambda *a, **k: SimpleNamespace(outcome="ai", provider_id="ai_w"))
    monkeypatch.setattr(sa, "assignment_from", lambda *a: {"actor": sa.AI, "source": "slot",
                                                           "provider_id": "ai_reviewer", "provider_name": "R"})
    monkeypatch.setattr(sa, "with_result_review_plan",
                        lambda a, *rest: {**a, "review_rounds": 2, "rework_provider_id": "ai_writer"})
    monkeypatch.setattr(sa, "_slot_value", lambda *a: (None, None))
    monkeypatch.setattr(sa.repository, "settings_version", lambda *a: 1)
    monkeypatch.setattr(sa, "_event", lambda *a, **k: None)
    monkeypatch.setattr(sa, "_assigned_keys", lambda s: {})
    monkeypatch.setattr(sa, "kind_of", lambda n: kind)
    basis = {"doc_id": "d_tsr", "revision_no": 1, "rejection_count": 0}
    return sa.start_stage("f", {"run_id": "r", "started_by": "u"}, TEST_NODE, "att_1", sa.RESULT_REVIEW, 1,
                          author=sa.AI, basis=basis)


def test_a_test_card_s_report_review_has_no_rework(monkeypatch):
    """F134: a TSR is the server's (``report_server_generated``); its rework hop was refused every round."""
    row = _start_result_review(monkeypatch, sa.fields.TEST)
    assert (row["actor"], row["review_rounds"], row["rework_provider_id"]) == (sa.AI, 1, None)


def test_a_run_card_s_report_review_keeps_its_rework(monkeypatch):
    row = _start_result_review(monkeypatch, sa.fields.RUN)
    assert (row["review_rounds"], row["rework_provider_id"]) == (2, "ai_writer")


# ── a whole-document upload keeps the TS contract declaration ────────────────

LEGACY_HEADER_DOC = "---\nproject: flowgate\ntype: TS\ndoc_id: f.0002-TS\n---\n# TS\n\n설명\n"
UPLOAD_SPEC = SPEC.replace("project: flowgate\ntype: TS\n", "project: other\n")


def _kept(monkeypatch, current, content, type_code="TS"):
    from flowgate.flow.card.document_edit import user_documents as ud

    monkeypatch.setattr(ud.read, "_snapshot_parts",
                        lambda doc_id: (None, SimpleNamespace(state="readable", text=current)))
    return ud._kept_frontmatter({"doc_id": "f.0002-TS", "type_code": type_code}, content)


def test_an_uploaded_specification_keeps_its_contract_under_the_document_s_header(monkeypatch):
    """F134: the kept header (the document's) had no marker, so a specification upload was judged legacy and refused
    (``legacy_not_revisable``) although it held cases."""
    out = _kept(monkeypatch, LEGACY_HEADER_DOC, UPLOAD_SPEC)
    assert spec.is_spec_content(out) and spec.has_cases(out)
    header = out.split("---\n")[1]
    assert "doc_id: f.0002-TS" in header and "project: flowgate" in header and "project: other" not in header
    assert out.count("test_contract_version") == 1


def test_an_uploaded_specification_over_a_document_with_no_header_declares_the_contract(monkeypatch):
    out = _kept(monkeypatch, "# TS\n\n설명\n", UPLOAD_SPEC)
    assert out.startswith("---\ntest_contract_version: 2\n---\n") and spec.has_cases(out)


@pytest.mark.parametrize("current, content, contract", [
    (LEGACY_HEADER_DOC, "---\nproject: x\n---\n" + LEGACY_TS, False),   # a legacy upload is not made a specification
    (SPEC, "---\nproject: x\n---\n# body\n", True),                     # an upload never drops the document's own
])
def test_only_the_contract_declaration_is_carried_and_only_upward(monkeypatch, current, content, contract):
    assert spec.is_spec_content(_kept(monkeypatch, current, content)) is contract


def test_another_type_s_upload_keeps_the_document_s_header_as_before(monkeypatch):
    current = "---\nproject: flowgate\ntype: T\n---\n# T\n"
    out = _kept(monkeypatch, current, UPLOAD_SPEC, type_code="T")
    assert out.startswith(current.split("# T")[0]) and "test_contract_version" not in out
