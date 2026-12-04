"""TS test specification / TSR test report / gate / resume.

The contract under test:

* TS → TSR stays a two-document set; no TSC type.
* A TS that declares ``test_contract_version: 2`` is a human-approved structured test
  specification. It is never executed by the server runner; a TS without the marker is a
  legacy executable TS and keeps its parser/runner unchanged.
* Automated (JUnit XML / explicit payload), manual and external results share one result
  model keyed by explicit TS Case ID; missing cases, results outside the TS and duplicate
  mappings are told apart; evidence and source identity are kept.
* The TSR is written for every submission (PASS or not). Its overall verdict is computed by
  the server from the REQUIRED cases; "TSR exists" is not "gate passed"; an overall claimed
  by the submitter or written into a body never opens the gate.
* FAIL on an unmanned chain goes to the existing failure-origin review; BLOCKED/NOT_RUN
  hold. PASS resumes the chain through the ordinary durable paused row + resume_chain when
  the target lies beyond the TSR, and ends it when the TSR is the target.

The result store runs against a real SQLite database built from every migration (121
included), so the new columns and SQL are exercised, not mocked.
"""
from __future__ import annotations

import json
import sqlite3
import time
from contextlib import contextmanager

import pytest
from fastapi import HTTPException

from flowgate.delivery.verify.runs import spec
from flowgate.flow.workflow.pipeline import service as _pipeline_at_import

# The env fixture replaces pipeline_service.transition_document_review with a recorder (the
# TSR submit/approve it drives). The 0684 approval tests need the real one for the TS.
_REAL_TRANSITION = _pipeline_at_import.transition_document_review

GROUP = "flowgate.default.0549"
TS_ID = f"{GROUP}.0010-TS"
TSR_ID = f"{GROUP}.0011-TSR"


def _spec_doc(cases_md: str, *, extra_frontmatter: str = "") -> str:
    return (
        "---\n"
        "project: flowgate\n"
        "type: TS\n"
        f"{extra_frontmatter}"
        "test_contract_version: 2\n"
        "---\n"
        "# 권한 시험사양\n\n"
        "범위: 문서 수정 권한.\n\n"
        "## 시험 사양\n\n"
        f"{cases_md}"
    )


CASE_TC1 = (
    "### TC-001: 권한 없는 사용자의 수정 거부\n"
    "- category: negative\n"
    "- requirement: R0001 §4.2 / AC-03\n"
    "- execution_mode: automated\n"
    "- required: true\n"
    "- precondition: 일반 사용자로 로그인\n"
    "- input: PATCH /documents/x\n"
    "- procedure: 1. 수정 요청을 보낸다\n"
    "  2. 응답을 확인한다\n"
    "- expected: HTTP 403, error.code=forbidden\n"
    "- check_points: 권한 검사 / 응답 코드\n\n"
)
CASE_TC2 = (
    "### TC-002: 화면에 잠금 배지가 보인다\n"
    "- 분류: normal\n"
    "- 대상: AC-1\n"
    "- 실행 방식: manual\n"
    "- 필수: true\n"
    "- 절차: 문서를 연다\n"
    "- 기대 결과: 잠금 배지 표시\n"
    "- 확인 관점: UI\n\n"
)
CASE_TC3 = (
    "### TC-003: 외부 장비 로그 (선택)\n"
    "- category: boundary\n"
    "- requirement: AC-9\n"
    "- execution_mode: external\n"
    "- required: false\n"
    "- procedure: 장비 로그 확인\n"
    "- expected: 오류 없음\n"
    "- check_points: 로그\n\n"
)
SPEC = _spec_doc(CASE_TC1 + CASE_TC2 + CASE_TC3)

LEGACY_TS = (
    "## 테스트 케이스\n\n"
    "### TC-1: smoke\n"
    "- cmd: python --version\n"
    "- 기대: exits 0\n"
)


# ── 1. Contract marker and specification grammar ─────────────────────────────


def test_contract_marker_is_explicit():
    assert spec.detect_contract_version(LEGACY_TS) == spec.CONTRACT_LEGACY
    assert spec.detect_contract_version("---\ntitle: x\n---\n## 테스트 케이스\n") == 1
    assert spec.detect_contract_version(SPEC) == spec.CONTRACT_SPEC
    assert spec.detect_contract_version("---\ntest_contract_version: two\n---\n") is None
    # A body that merely looks like a specification is still legacy without the marker —
    # nothing is inferred from the body or the creation time.
    assert spec.detect_contract_version(SPEC.replace("test_contract_version: 2\n", "")) == 1


def test_spec_parses_every_structured_field_with_aliases_and_multiline_procedure():
    parsed = spec.parse_spec(SPEC)
    assert parsed["errors"] == []
    assert parsed["title"] == "권한 시험사양"
    by_id = {c["case_id"]: c for c in parsed["cases"]}
    assert list(by_id) == ["TC-001", "TC-002", "TC-003"]
    tc1 = by_id["TC-001"]
    assert tc1["category"] == "negative"
    assert tc1["requirement"] == "R0001 §4.2 / AC-03"
    assert tc1["execution_mode"] == "automated"
    assert tc1["required"] is True
    assert tc1["precondition"] == "일반 사용자로 로그인"
    assert tc1["input"] == "PATCH /documents/x"
    assert tc1["procedure"] == "1. 수정 요청을 보낸다\n2. 응답을 확인한다"
    assert tc1["expected"] == "HTTP 403, error.code=forbidden"
    assert tc1["check_points"] == "권한 검사 / 응답 코드"
    tc2 = by_id["TC-002"]  # Korean field aliases
    assert (tc2["category"], tc2["execution_mode"], tc2["required"]) == ("normal", "manual", True)
    assert by_id["TC-003"]["required"] is False


@pytest.mark.parametrize(
    "mutation, code",
    [
        (lambda s: s.replace("### TC-002", "### TC-1"), "duplicate_case_id"),  # TC-1 == TC-001
        (lambda s: s.replace("- expected: HTTP 403, error.code=forbidden\n", ""), "missing_field"),
        (lambda s: s.replace("- category: negative", "- category: happy"), "invalid_category"),
        (lambda s: s.replace("- execution_mode: automated", "- execution_mode: robot"), "invalid_execution_mode"),
        (lambda s: s.replace("- required: true\n- precondition", "- required: maybe\n- precondition"), "invalid_required"),
        (lambda s: s.replace("- check_points: 권한 검사 / 응답 코드", "- cmd: curl http://x"), "legacy_field_in_spec"),
        (lambda s: s.replace("### TC-001: 권한", "### 권한"), "invalid_case_heading"),
        (lambda s: s.replace("## 시험 사양", "## 사양"), "missing_spec_section"),
        (lambda s: s.replace("- check_points: 로그", "- color: red"), "unknown_field"),
    ],
)
def test_spec_validation_reports_each_boundary(mutation, code):
    parsed = spec.parse_spec(mutation(SPEC))
    assert code in {err["code"] for err in parsed["errors"]}, parsed["errors"]


def _saved(cases):
    """What a save stores (F81): the cases written in the new words and read back."""
    return spec.parse_spec(spec.render_spec_document(cases, title="t"))["cases"]


def test_structured_editor_payload_round_trips_through_the_canonical_markdown():
    parsed = spec.parse_spec(SPEC)
    body = spec.render_spec_body(parsed["cases"], title="권한 시험사양", intro="범위: 문서 수정 권한.")
    doc = spec.render_spec_document(
        parsed["cases"], title="권한 시험사양", frontmatter_block="---\nproject: flowgate\n---",
        intro="범위: 문서 수정 권한.",
    )
    assert doc.startswith("---\nproject: flowgate\ntest_contract_version: 2\n---\n")
    assert doc.endswith(body)
    again = spec.parse_spec(doc)
    assert again["errors"] == []
    # F81: an earlier case is read as it was written, and saved in the new words -- content
    # (its requirement and precondition as one), check and checker -- with nothing else lost.
    assert "- execution_mode:" not in doc and "- requirement:" not in doc and "- precondition:" not in doc
    for before, after in zip(parsed["cases"], again["cases"], strict=True):
        assert (before["requirement"] or before["precondition"]) and (after["requirement"], after["precondition"]) == ("", "")
        assert after["content"] == before["content"] == "\n".join(
            part for part in (before["requirement"], before["precondition"]) if part)
        for key in ("case_id", "title", "check", "checker", "execution_mode", "required", "category",
                    "input", "procedure", "expected", "check_points", "run_command"):
            assert after[key] == before[key], key
    assert [(c["check"], c["checker"]) for c in again["cases"]] == [
        ("code", None), ("manual", "human"), ("manual", "external")]
    # saving what was saved changes nothing.
    assert _saved(again["cases"]) == again["cases"]
    assert spec.spec_intro(doc) == "범위: 문서 수정 권한."
    cases, errors = spec.validate_cases_payload([{**parsed["cases"][0], "case_id": "tc-9"}])
    assert errors == [] and cases[0]["case_id"] == "TC-9"
    _cases, errors = spec.validate_cases_payload([{"case_id": "TC-1", "title": "x"}])
    assert {e["field"] for e in errors} == {"procedure", "expected", "check"}


def test_f81_case_shape_checks_results_remarks_and_evidence_tags():
    # a case written in the new words: content / check / checker, no earlier field needed.
    cases, errors = spec.validate_cases_payload([
        {"case_id": "TC-1", "title": "코드", "content": "무엇을\n어떤 상태에서", "procedure": "1. 실행",
         "expected": "exit 0", "check": "code", "run_command": "npm test"},
        {"case_id": "TC-2", "title": "수동", "procedure": "화면 확인", "expected": "보임",
         "check": "manual", "run_command": "left over"},
    ])
    assert errors == []
    assert [(c["check"], c["checker"], c["execution_mode"], c["required"]) for c in cases] == [
        ("code", None, "automated", True), ("manual", None, "ai", True)]
    assert cases[0]["content"] == "무엇을\n어떤 상태에서" and cases[1]["run_command"] == ""
    _cases, errors = spec.validate_cases_payload([
        {"case_id": "TC-1", "title": "x", "procedure": "p", "expected": "e", "check": "robot"},
        {"case_id": "TC-2", "title": "x", "procedure": "p", "expected": "e", "check": "manual", "checker": "cat"}])
    assert [e["code"] for e in errors] == ["invalid_check", "invalid_checker"]
    # earlier words map onto the two checks; blocked reads as skip.
    assert [spec.check_of_mode(mode) for mode in spec.EXECUTION_MODES] == [
        ("code", None), ("manual", "ai"), ("manual", "human"), ("manual", "external")]
    assert [spec.case_result_of(status) for status in spec.STATUSES] == ["pass", "fail", "skip", "not_run"]
    # the case window's result: the new words, who recorded it, and a skip's reason.
    rows = spec.normalize_results(
        [{"case_id": "TC-1", "result": "pass"}, {"case_id": "TC-2", "result": "skip", "skip_reason": "장비 없음"},
         {"case_id": "TC-3", "status": "BLOCKED"}],
        submitted_by="kim", now="t", actor_kind="human")
    assert [(r["status"], r["skip_reason"], r["result_by"]) for r in rows] == [
        ("PASS", "", {"kind": "human", "name": "kim"}), ("BLOCKED", "장비 없음", {"kind": "human", "name": "kim"}),
        ("BLOCKED", "", {"kind": "human", "name": "kim"})]
    with pytest.raises(spec.SpecResultError) as exc:
        spec.normalize_results([{"case_id": "TC-1", "result": "skip"}, {"case_id": "TC-2", "result": "green"}],
                               submitted_by="u", now="t")
    assert {e["code"] for e in exc.value.errors} == {"skip_reason_required", "invalid_status"}
    mapped = spec.map_results(cases, rows)["cases"]
    assert [(m["check"], m["skip_reason"], (m["result_by"] or {}).get("kind")) for m in mapped] == [
        ("code", "", "human"), ("manual", "장비 없음", "human")]
    assert spec.case_result_counts(mapped) == {"total": 2, "not_run": 0, "pass": 1, "fail": 0, "skip": 1}
    stored = spec.stored_case_to_row({"case_no": "TC-9", "case_status": "BLOCKED",
                                      "case_meta": '{"execution_mode": "external", "requirement": "R", "precondition": "P"}'})
    assert (stored["result"], stored["check"], stored["checker"], stored["content"]) == ("skip", "manual", "external", "R\nP")
    # remarks and evidence tags: the shapes the other F81 work builds on.
    remark = spec.normalize_remark({"text": " 기대 결과가 모호함 ", "phase": "test_run"}, author_kind="human", author_name="kim")
    assert remark == {"text": "기대 결과가 모호함", "phase": "test_run", "author_kind": "human", "author_name": "kim"}
    assert spec.normalize_remark({"text": "x"}, author_kind="ai", author_name="reviewer")["phase"] == "case_write"
    for bad in ({"text": ""}, {"text": "x", "phase": "later"}):
        with pytest.raises(spec.SpecResultError):
            spec.normalize_remark(bad, author_kind="human", author_name="kim")
    assert spec.normalize_remark_state("Resolved") == "resolved" and spec.normalize_remark_reply("a\nb") == "a b"
    shaped = spec.shape_remark({"remark_id": "tcr_1", "case_id": "TC-001", "body": "x", "phase": "case_write",
                                "state": "open", "author_kind": "ai", "author_name": "reviewer"})
    assert shaped["author"] == {"kind": "ai", "name": "reviewer"} and shaped["ai_reply"] is None
    assert spec.remark_counts([shaped, {**shaped, "case_id": "tc-1", "state": "resolved"}]) == {"TC-1": {"open": 1, "resolved": 1}}
    assert spec.normalize_evidence_tag({"case_id": "tc-1", "kind": "LOG", "attempt": 2}) == {"case_id": "TC-1", "kind": "log", "attempt": 2}
    with pytest.raises(spec.SpecResultError):
        spec.normalize_evidence_tag({"case_id": "TC-1", "kind": "video"})
    tags = [{"case_id": "TC-1", "kind": "output", "attempt": 1}, {"case_id": "TC-1", "kind": "output", "attempt": 2},
            {"case_id": "TC-1", "kind": "log", "attempt": 2}]
    assert spec.evidence_counts(tags) == {"TC-1": {"input": 0, "log": 1, "output": 1, "total": 2}}


# ── 2. Result model: payload, JUnit XML, mapping, overall ───────────────────────


JUNIT = """<?xml version="1.0" encoding="utf-8"?>
<testsuites><testsuite name="pytest">
  <testcase classname="tests.test_perm" name="test_forbidden_update" time="0.12">
    <properties><property name="flowgate.case_id" value="TC-001"/></properties>
  </testcase>
  <testcase classname="tests.test_badge" name="test_TC_2_badge" time="0.3">
    <failure message="badge missing">AssertionError: no badge</failure>
    <system-out>rendered html</system-out>
  </testcase>
  <testcase classname="tests.test_misc" name="test_unrelated"><skipped/></testcase>
</testsuite></testsuites>"""


def test_junit_adapter_links_case_ids_and_keeps_evidence_and_source_identity():
    results = spec.parse_junit_xml(
        JUNIT, submitted_by="usr_ai", now="2026-09-27T13:00:00+09:00",
        default_source_identity={"git_revision": "abc123", "runner": "pytest", "junk": "x"},
    )
    by_name = {r["source_name"]: r for r in results}
    tc1 = by_name["tests.test_perm::test_forbidden_update"]
    assert (tc1["case_id"], tc1["status"]) == ("TC-001", "PASS")
    tc2 = by_name["tests.test_badge::test_TC_2_badge"]
    assert (tc2["case_id"], tc2["status"]) == ("TC-2", "FAIL")
    assert "badge missing" in tc2["actual"]
    assert {e["kind"] for e in tc2["evidence"]} == {"structured", "log"}
    assert tc2["source_identity"] == {"git_revision": "abc123", "runner": "pytest"}
    other = by_name["tests.test_misc::test_unrelated"]
    assert (other["case_id"], other["status"]) == (None, "NOT_RUN")


@pytest.mark.parametrize("xml", ["", "<not-closed>", '<!DOCTYPE x [<!ENTITY a "b">]><testsuite/>', "<testsuite/>"])
def test_junit_adapter_refuses_bad_reports(xml):
    with pytest.raises(spec.SpecResultError):
        spec.parse_junit_xml(xml, submitted_by="u", now="t")


def test_result_payload_is_validated_as_a_whole():
    with pytest.raises(spec.SpecResultError) as exc:
        spec.normalize_results(
            [{"case_id": "TC-1", "status": "GREEN"},
             {"case_id": "TC-2", "status": "PASS", "evidence": [{"kind": "video", "value": "x"}]}],
            submitted_by="u", now="t",
        )
    codes = {e["code"] for e in exc.value.errors}
    assert codes == {"invalid_status", "invalid_evidence"}


def test_mapping_distinguishes_missing_unmapped_and_duplicate():
    cases = spec.parse_spec(SPEC)["cases"]
    results = spec.normalize_results(
        [
            {"case_id": "TC-001", "status": "PASS", "source_name": "a"},
            {"case_id": "TC-001", "status": "PASS", "source_name": "b"},   # duplicate mapping
            {"case_id": "TC-777", "status": "FAIL", "source_name": "c"},   # not in the TS
            {"status": "PASS", "source_name": "d"},                        # no case id at all
        ],
        submitted_by="u", now="t",
    )
    mapped = spec.map_results(cases, results)
    rows = {r["case_id"]: r for r in mapped["cases"]}
    assert rows["TC-001"]["status"] == "BLOCKED" and rows["TC-001"]["mapping_conflict"] is True
    assert rows["TC-002"]["status"] == "NOT_RUN" and rows["TC-002"]["result_origin"] == "missing"
    assert [c["case_id"] for c in mapped["conflicts"]] == ["TC-001"]
    assert {(u["case_id"], u["reason"]) for u in mapped["unmapped"]} == {
        ("TC-777", "unknown_case_id"), (None, "missing_case_id"),
    }
    # a duplicate that contains a FAIL is a FAIL, never a softer verdict
    failing = spec.normalize_results(
        [{"case_id": "TC-001", "status": "PASS"}, {"case_id": "TC-001", "status": "FAIL"}],
        submitted_by="u", now="t",
    )
    assert spec.map_results(cases, failing)["cases"][0]["status"] == "FAIL"


@pytest.mark.parametrize(
    "statuses, overall",
    [
        ({"TC-001": "PASS", "TC-002": "PASS", "TC-003": "FAIL"}, "PASS"),      # optional FAIL ≠ gate
        ({"TC-001": "PASS", "TC-002": "FAIL", "TC-003": "PASS"}, "FAIL"),
        ({"TC-001": "BLOCKED", "TC-002": "FAIL"}, "FAIL"),                      # FAIL outranks
        ({"TC-001": "BLOCKED", "TC-002": "PASS"}, "BLOCKED"),
        ({"TC-001": "PASS"}, "NOT_RUN"),                                        # required NOT_RUN
        ({}, "NOT_RUN"),
    ],
)
def test_overall_is_computed_from_required_cases(statuses, overall):
    cases = spec.parse_spec(SPEC)["cases"]
    results = spec.normalize_results(
        [{"case_id": cid, "status": st} for cid, st in statuses.items()], submitted_by="u", now="t"
    )
    summary = spec.compute_overall(spec.map_results(cases, results)["cases"])
    assert summary["overall"] == overall
    assert summary["gate_passed"] is (overall == "PASS")
    assert spec.compute_overall([])["overall"] == "NOT_RUN"


# ── 3. Service against a real migrated SQLite result store ─────────────────────


from flowgate.infra.db import connection as db_connection


class _Store(db_connection.FlowGateStore):
    def __init__(self, path: str) -> None:
        self._db = None
        self._sq = None
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = OFF")

    def table_exists(self, name):
        return self._fetch_one("SELECT name FROM sqlite_master WHERE type='table' AND name=?", [name]) is not None

    def _execute(self, sql, params=None):
        self._conn.execute(sql, params or [])
        if not db_connection.in_transaction():
            self._conn.commit()

    def _execute_affected(self, sql, params=None):
        cursor = self._conn.execute(sql, params or [])
        if not db_connection.in_transaction():
            self._conn.commit()
        return cursor.rowcount

    def _fetch_one(self, sql, params=None):
        row = self._conn.execute(sql, params or []).fetchone()
        return dict(row) if row else None

    def _fetch_all(self, sql, params=None):
        return [dict(r) for r in self._conn.execute(sql, params or []).fetchall()]

    @contextmanager
    def _transaction_frame(self):
        # Exercise the real commit/rollback callback queues and document guard.
        db_connection._tx_local.txn = self._conn
        try:
            with self._conn:
                yield self
        finally:
            db_connection._tx_local.txn = None


class _Env:
    def __init__(self) -> None:
        self.docs: dict[str, dict] = {}
        self.contents: dict[str, str] = {}
        self.transitions: list[dict] = []
        self.registered: list[dict] = []
        self.chain_token: dict | None = None
        self.paused_row: dict | None = None
        self.relabels: list[tuple] = []
        self.deleted_rows: list[tuple] = []
        self.resumes: list[dict] = []
        self.ended: list[dict] = []
        self.dispatched: list[str] = []
        self.notified: list[str] = []
        self.next_incomplete: int | None = None
        self.tsr_item: dict | None = None


@pytest.fixture
def env(monkeypatch, tmp_path, migrated_sqlite_db):
    monkeypatch.setenv("USERNAME", "flowgate-test")
    monkeypatch.setenv("ALLOWED_ORIGIN", "http://127.0.0.1")
    monkeypatch.setenv("CONTEXT", "test")
    monkeypatch.setenv("DB_TYPE", "sqlite")
    from flowgate.ai.invoke.repository import ai_invoke_paused_chains as db_paused
    from flowgate.delivery.verify.repository import ts_runs as db_test_runs
    from flowgate.flow.workflow.repository import events as db_events
    from flowgate.account.identity.repository import tokens as db_tokens
    from flowgate.flow.workflow.repository import workflow_sequences as db_wfseq
    from flowgate.ai.invoke import service as ai_invoke_service
    from flowgate.delivery.report.review import failure_origin_review as failure_origin_review_service
    from flowgate.delivery.verify.runs import service as svc
    from flowgate.ai.invoke.engine import chain as ai_chain
    from flowgate.flow.workflow.pipeline import event_logger, service as pipeline_service

    store = _Store(migrated_sqlite_db("spec_0549.db"))
    # Every imported get_store (document locks and file ownership included)
    # must use the isolated migrated database, never the unconnected host DB.
    monkeypatch.setattr(db_connection, "STORE", store)
    monkeypatch.setattr(db_test_runs, "get_store", lambda: store)
    # Generated TSR ownership checks must read this suite's migrated database too.
    from flowgate.flow.graph.store import definition_store
    monkeypatch.setattr(definition_store, "get_store", lambda: store)
    from flowgate.workspace.project.repository import groups as db_groups
    monkeypatch.setattr(db_groups, "get_store", lambda: store)
    monkeypatch.setattr(db_events, "insert_event", lambda *args, **kwargs: 1)
    e = _Env()
    e.docs[TS_ID] = {
        "doc_id": TS_ID, "project_id": "flowgate", "branch": "main", "module": "default",
        "group_id": GROUP, "type_code": "TS", "title": "권한 시험사양", "owner_id": "usr_admin",
        "doc_review_status": "approved", "revision_no": 2, "seq": 10, "file_path": "ts.md",
    }
    e.contents[TS_ID] = SPEC
    # this suite has no Group worktree, so results are recorded without a Basis
    # (the compat rule). Suites that judge a Basis stub ``test_basis_service.resolve``.
    from flowgate.ai.source import source_fingerprint
    from flowgate.delivery.report.self_check import service as tr_self_check_service
    # Admission has a managed directory; source measurement remains stubbed below.
    monkeypatch.setattr(tr_self_check_service.git_service, "effective_src_root_ex",
                        lambda *args: (str(tmp_path), "worktree"))

    def no_worktree(project_id, group_id):
        raise source_fingerprint.SourceFingerprintError("group_worktree_unavailable", "no worktree")
    monkeypatch.setattr(source_fingerprint, "resolve_worktree", no_worktree)

    monkeypatch.setattr(svc.db_docs, "get_by_id", lambda doc_id: e.docs.get(doc_id))
    monkeypatch.setattr(svc.process_service, "is_group_disposed", lambda _g: False)
    monkeypatch.setattr(svc, "_read_doc_content", lambda doc: e.contents.get(doc["doc_id"], ""))

    def document_path(*, project_id, group_code, doc_code, filename, module, branch):
        return tmp_path / f"{doc_code}_{filename}"

    monkeypatch.setattr(svc.storage_paths, "document_path", document_path)
    monkeypatch.setattr(svc.storage_paths, "to_storage_relative", lambda path, project_id=None: str(path))
    monkeypatch.setattr(svc.numbering_service, "reserve_document", lambda *a, **k: "0011-TSR")
    monkeypatch.setattr(svc.id_formatter, "parse_doc_code", lambda code: ("TSR", 11))

    def create(data):
        e.docs[data["doc_id"]] = {**data, "id": 911, "doc_review_status": "draft"}
        return e.docs[data["doc_id"]]

    def update(doc_id, updates):
        e.docs.setdefault(doc_id, {"doc_id": doc_id}).update(updates)
        return e.docs[doc_id]

    monkeypatch.setattr(svc.db_docs, "create", create)
    monkeypatch.setattr(svc.db_docs, "update", update)
    monkeypatch.setattr(
        svc.db_docs, "get_documents_by_target_id",
        lambda target, types=None: [d for d in e.docs.values()
                                    if d.get("target_id") == target and d.get("type_code") in (types or ("TSR",))],
    )

    def transition(**kwargs):
        e.transitions.append(kwargs)
        if kwargs["action"] == "approve":
            # The real approval guard, against the real result store.
            pipeline_service._require_test_gate_for_approval(e.docs[kwargs["doc_id"]])
            e.docs[kwargs["doc_id"]]["doc_review_status"] = "approved"
        elif kwargs["action"] == "submit":
            e.docs[kwargs["doc_id"]]["doc_review_status"] = "pending_review"
        return {}

    monkeypatch.setattr(pipeline_service, "transition_document_review", transition)
    monkeypatch.setattr(pipeline_service, "register_workflow_result",
                        lambda **kw: e.registered.append(kw))
    monkeypatch.setattr(db_wfseq, "get_sequence_for_member_doc", lambda _d: None)
    monkeypatch.setattr(db_wfseq, "get_sequence_items", lambda _s: [])
    monkeypatch.setattr(
        db_wfseq, "get_pending_head_by_group",
        lambda *_a: e.tsr_item if e.tsr_item and not e.tsr_item.get("result_doc_id") else None,
    )
    monkeypatch.setattr(db_wfseq, "get_item_by_result_doc_id", lambda _d: None)
    monkeypatch.setattr(svc, "_tsr_slot_item", lambda doc, _w: e.tsr_item)

    monkeypatch.setattr(db_tokens, "get_latest_consumed_by_scope_doc_ref",
                        lambda _s, _r: e.chain_token)
    import flowgate.flow.workflow.pipeline.routes as workflow_router
    monkeypatch.setattr(workflow_router, "_get_user_permissions", lambda _u: {"document.approve"})
    from flowgate.account.identity.repository import users as db_users
    monkeypatch.setattr(db_users, "get_by_id", lambda uid: {"user_id": uid, "is_admin": 1})

    monkeypatch.setattr(db_paused, "get_by_group", lambda _g: e.paused_row)
    monkeypatch.setattr(db_paused, "mark_stop_code",
                        lambda g, code, stop_run_id=None: e.relabels.append((g, code, stop_run_id)))
    monkeypatch.setattr(db_paused, "delete_system_stop",
                        lambda g, run_id: e.deleted_rows.append((g, run_id)))
    monkeypatch.setattr(ai_chain, "_next_incomplete_item_seq", lambda _d: e.next_incomplete)

    def resume_chain(**kwargs):
        e.resumes.append(kwargs)
        return {"run_id": "aiv_resumed", "chain_id": "chain-1"}

    monkeypatch.setattr(ai_invoke_service, "resume_chain", resume_chain)
    monkeypatch.setattr(event_logger, "log_continuous_work_ended", lambda **kw: e.ended.append(kw))
    monkeypatch.setattr(event_logger, "log_continuous_work_failed",
                        lambda **kw: e.notified.append(kw.get("run_id")))
    monkeypatch.setattr(failure_origin_review_service, "dispatch_failure_origin_review",
                        lambda **kw: e.dispatched.append(kw["run"]["run_id"]))
    monkeypatch.setattr(svc, "_broadcast", lambda *a, **k: None)
    e.svc = svc
    e.store = store
    e.db_test_runs = db_test_runs
    return e


def _submit(env, results=None, **kw):
    recorded = env.svc.record_spec_results(
        doc_id=TS_ID, runner_id=kw.pop("runner_id", "usr_admin"),
        triggered_via=kw.pop("triggered_via", "ui"), results=results, **kw,
    )
    outcome = env.svc.finalize_spec_results(recorded["doc"], recorded["run"])
    return recorded, outcome


@pytest.fixture(autouse=True)
def _automated_results_stand_for_server_records(request, monkeypatch):
    """In this suite, a submitted automated result stands for the record a server run leaves.

    (CH S6): no person or worker may record an automated Case's result --
    test_spec_entry_points_0684 holds that intake rule. The gate, report and chain contracts
    here predate the server run and feed TC-001 (automated) through ``_submit``/the inbox, so
    for this module only the intake filter lets them pass as the server run's record.
    """
    if "env" not in request.fixturenames:
        return
    env = request.getfixturevalue("env")
    monkeypatch.setattr(env.svc, "refuse_server_run_results",
                        lambda cases, normalized: (normalized, []))


def _seed_server_result(env, monkeypatch, results):
    """An earlier record that holds an automated Case's result, as a server run leaves it.

    an automated Case the server runs can no longer be entered, so a fixture that
    needs such a record seeds it past the intake rule instead of through it.
    """
    with monkeypatch.context() as patched:
        patched.setattr(env.svc, "refuse_server_run_results",
                        lambda cases, normalized: (normalized, []))
        return _submit(env, results)


def test_spec_run_is_stored_terminal_with_per_case_verdicts(env):
    recorded, outcome = _submit(
        env,
        [{"case_id": "TC-001", "status": "PASS", "actual": "HTTP 403",
          "evidence": [{"kind": "log", "value": "403 forbidden"}]},
         {"case_id": "TC-002", "status": "FAIL", "actual": "no badge", "defect_ref": "BUG-7"}],
        source_identity={"git_revision": "abc123", "runner": "pytest"},
    )
    run = env.db_test_runs.get_run(recorded["run"]["run_id"])
    assert run["contract_version"] == 2 and run["overall"] == "FAIL"
    assert run["status"] == "failed" and run["picked_at"] is not None  # never picked by the runner
    assert env.db_test_runs.pick_next_running() is None
    cases = {c["case_no"]: c for c in env.db_test_runs.list_cases(run["run_id"])}
    assert cases["TC-001"]["case_status"] == "PASS" and cases["TC-001"]["result"] == "pass"
    assert cases["TC-002"]["case_status"] == "FAIL" and cases["TC-002"]["result"] == "fail"
    assert cases["TC-003"]["case_status"] == "NOT_RUN" and cases["TC-003"]["result"] is None
    shaped = env.svc.shape_run(run, include_cases=True)
    tc1 = next(c for c in shaped["cases"] if c["case_no"] == "TC-001")
    assert tc1["evidence"] == [{"kind": "log", "value": "403 forbidden"}]
    assert tc1["source_identity"] == {"git_revision": "abc123", "runner": "pytest"}
    assert shaped["summary"]["required_counts"] == {"total": 2, "pass": 1, "fail": 1, "blocked": 0, "not_run": 0}
    # The TSR exists although the gate is not passed.
    assert outcome["tsr_doc_id"] == TSR_ID and outcome["gate_passed"] is False
    assert run["tsr_doc_id"] is None or env.db_test_runs.get_run(run["run_id"])["tsr_doc_id"] == TSR_ID


def test_submitted_overall_pass_never_opens_the_gate(env):
    recorded = env.svc.record_spec_results(
        doc_id=TS_ID, runner_id="usr_ai", triggered_via="token",
        results=[{"case_id": "TC-001", "status": "PASS"}, {"case_id": "TC-002", "status": "FAIL"}],
        submitted_overall="PASS",
    )
    run = env.db_test_runs.get_run(recorded["run"]["run_id"])
    assert run["overall"] == "FAIL"
    assert json.loads(run["result_meta"])["ignored_submitted_overall"] == "PASS"


def test_manual_results_carry_forward_onto_automated_ones(env):
    _submit(env, [{"case_id": "TC-001", "status": "PASS", "actual": "403"}])
    recorded, _ = _submit(env, [{"case_id": "TC-002", "status": "PASS", "actual": "badge shown"}])
    cases = {c["case_no"]: c for c in env.db_test_runs.list_cases(recorded["run"]["run_id"])}
    assert cases["TC-001"]["case_status"] == "PASS"
    meta = json.loads(cases["TC-001"]["case_meta"])
    assert meta["result_origin"] == "carried" and meta["carried_from_run_id"]
    assert recorded["run"]["overall"] == "PASS"
    # replace=True judges on this submission alone
    replaced, _ = _submit(env, [{"case_id": "TC-002", "status": "PASS"}], replace=True)
    assert replaced["run"]["overall"] == "NOT_RUN"
    # a new TS revision never inherits the previous revision's verdicts
    env.docs[TS_ID]["revision_no"] = 3
    fresh, _ = _submit(env, [{"case_id": "TC-002", "status": "PASS"}])
    assert fresh["run"]["overall"] == "NOT_RUN"


def test_junit_and_payload_share_one_submission(env):
    recorded, _ = _submit(env, [{"case_id": "TC-002", "status": "PASS", "actual": "badge"}],
                          junit_xml=JUNIT.replace("TC_2", "TC_9"))
    run = env.db_test_runs.get_run(recorded["run"]["run_id"])
    meta = json.loads(run["result_meta"])
    assert meta["result_sources"] == ["results", "junit_xml"]
    assert {u["source_name"] for u in meta["unmapped"]} == {
        "tests.test_badge::test_TC_9_badge", "tests.test_misc::test_unrelated",
    }
    assert run["overall"] == "BLOCKED"  # unmapped JUnit rows cannot open the gate


@pytest.mark.parametrize(
    "mutate, status, code",
    [
        (lambda e: e.contents.__setitem__(TS_ID, LEGACY_TS), 422, "legacy_ts_requires_execution"),
        (lambda e: e.contents.__setitem__(TS_ID, SPEC.replace("- expected: HTTP 403, error.code=forbidden\n", "")), 422, "invalid_spec"),
        (lambda e: e.docs[TS_ID].__setitem__("type_code", "T"), 422, "no_test_cases"),
    ],
)
def test_result_intake_admission_boundaries(env, mutate, status, code):
    mutate(env)
    with pytest.raises(HTTPException) as exc:
        env.svc.record_spec_results(doc_id=TS_ID, runner_id="u", triggered_via="ui",
                                    results=[{"case_id": "TC-001", "status": "PASS"}])
    assert exc.value.status_code == status and exc.value.detail["error"] == code


def test_an_approved_test_report_is_not_rewritten_by_new_results(env):
    _submit(env, [{"case_id": "TC-001", "status": "PASS"}, {"case_id": "TC-002", "status": "PASS"}])
    env.docs[TSR_ID]["doc_review_status"] = "approved"
    view = env.svc.describe_test_document(env.docs[TS_ID])
    assert (view["tsr_doc_id"], view["tsr_review_status"]) == (TSR_ID, "approved")
    runs_before = len(env.db_test_runs.list_by_doc(TS_ID))
    with pytest.raises(HTTPException) as exc:
        env.svc.record_spec_results(doc_id=TS_ID, runner_id="u", triggered_via="ui",
                                    results=[{"case_id": "TC-002", "status": "FAIL"}])
    assert exc.value.status_code == 409 and exc.value.detail["error"] == "tsr_already_approved"
    assert len(env.db_test_runs.list_by_doc(TS_ID)) == runs_before


def test_invalid_results_and_empty_submission_are_refused(env):
    with pytest.raises(HTTPException) as exc:
        env.svc.record_spec_results(doc_id=TS_ID, runner_id="u", triggered_via="ui",
                                    results=[{"case_id": "TC-001", "status": "OK?"}])
    assert exc.value.detail["error"] == "invalid_results"
    with pytest.raises(HTTPException) as exc:
        env.svc.record_spec_results(doc_id=TS_ID, runner_id="u", triggered_via="ui", results=[])
    assert exc.value.detail["error"] == "spec_results_required"
    assert env.db_test_runs.list_by_doc(TS_ID) == []


def test_executable_runner_refuses_a_specification_ts(env, monkeypatch):
    with pytest.raises(HTTPException) as exc:
        env.svc.validate_and_create_run(doc_id=TS_ID, runner_id="u", triggered_via="ui")
    assert exc.value.status_code == 422 and exc.value.detail["error"] == "spec_ts_not_executable"
    assert env.db_test_runs.list_by_doc(TS_ID) == []


def test_legacy_executable_ts_keeps_its_runner_path(env, tmp_path, monkeypatch):
    env.contents[TS_ID] = LEGACY_TS
    monkeypatch.setattr(env.svc.storage_paths, "resolve_project_src_root", lambda *a, **k: tmp_path)
    monkeypatch.setattr(env.svc, "_emit_started", lambda *a, **k: None)
    result = env.svc.validate_and_create_run(doc_id=TS_ID, runner_id="u", triggered_via="ui")
    run = env.db_test_runs.get_run(result["run_id"])
    assert run["status"] == "running" and run["contract_version"] is None
    assert [c["cmd"] for c in env.db_test_runs.list_cases(run["run_id"])] == ["python --version"]
    # and the specification intake refuses the same document
    with pytest.raises(HTTPException) as exc:
        env.svc.record_spec_results(doc_id=TS_ID, runner_id="u", triggered_via="ui",
                                    results=[{"case_id": "TC-1", "status": "PASS"}])
    assert exc.value.detail["error"] == "legacy_ts_requires_execution"


def test_tsr_report_lists_every_case_even_when_failing(env, tmp_path):
    _submit(env, [{"case_id": "TC-001", "status": "PASS", "actual": "HTTP 403",
                   "evidence": [{"kind": "url", "value": "https://ci/1"}]},
                  {"case_id": "TC-002", "status": "FAIL", "actual": "no badge", "defect_ref": "BUG-7"}],
            source_identity={"git_revision": "abc123"})
    body = (tmp_path / "0011-TSR_document.md").read_text(encoding="utf-8")
    assert "**FAIL**" in body and "시험 gate 미통과" in body
    for needle in ("TC-001", "TC-002", "TC-003", "HTTP 403", "no badge", "BUG-7",
                   "https://ci/1", "git_revision=abc123", "NOT_RUN"):
        assert needle in body
    assert env.docs[TSR_ID]["target_id"] == TS_ID


# ── 4. Gate: TSR approval and the chain ─────────────────────────────────────────


def test_approval_guard_blocks_a_non_pass_tsr_and_allows_pass(env):
    from flowgate.flow.workflow.pipeline import service as pipeline_service
    from flowgate.flow.workflow.pipeline.service import TransitionError

    _submit(env, [{"case_id": "TC-001", "status": "PASS"}, {"case_id": "TC-002", "status": "BLOCKED"}])
    tsr = env.docs[TSR_ID]
    with pytest.raises(TransitionError) as exc:
        pipeline_service._require_test_gate_for_approval(tsr, "en")
    assert "BLOCKED" in str(exc.value)
    # Someone writes "Overall: PASS" into the report body: the gate reads the record, not text.
    tsr["meta"] = json.dumps({"overall": "PASS"})
    with pytest.raises(TransitionError):
        pipeline_service._require_test_gate_for_approval(tsr, "ko")

    _submit(env, [{"case_id": "TC-002", "status": "PASS"}])
    pipeline_service._require_test_gate_for_approval(tsr, "ko")  # no raise

    # A legacy TS keeps its approval semantics; a legacy run cannot exempt a spec TS.
    env.contents[TS_ID] = LEGACY_TS
    env.store._execute("DELETE FROM test_runs")
    env.store._execute(
        "INSERT INTO test_runs (run_id, doc_id, revision_no, status, triggered_via, runner_id, created_at) "
        "VALUES ('trun_legacy', ?, 2, 'passed', 'ui', 'u', '2026-09-27T00:00:00+09:00')", [TS_ID])
    assert env.svc.tsr_gate_state(tsr) == {"applies": False, "passed": True}


def test_report_only_spec_has_no_gate_bypass(env):
    from flowgate.flow.workflow.pipeline import service as pipeline_service
    from flowgate.flow.workflow.pipeline.service import TransitionError

    tsr = {"doc_id": TSR_ID, "target_id": TS_ID, "type_code": "TSR"}
    tsr["meta"] = json.dumps({"overall": "PASS"})
    gate = env.svc.tsr_gate_state(tsr)
    assert gate["applies"] is True and gate["passed"] is False
    assert gate["reason"] == "case_results_missing"
    with pytest.raises(TransitionError):
        pipeline_service._require_test_gate_for_approval(tsr, "ko")


def test_legacy_run_does_not_exempt_current_spec(env):
    env.store._execute(
        "INSERT INTO test_runs (run_id, doc_id, revision_no, status, triggered_via, runner_id, created_at) "
        "VALUES ('legacy_for_spec', ?, 2, 'passed', 'ui', 'u', '2026-09-27T00:00:00+09:00')", [TS_ID])
    assert env.svc.tsr_gate_state({"target_id": TS_ID})["passed"] is False


def test_ts_approval_requires_a_valid_specification(env):
    from flowgate.flow.workflow.pipeline import service as pipeline_service
    from flowgate.flow.workflow.pipeline.service import TransitionError

    ts = env.docs[TS_ID]
    pipeline_service._require_test_gate_for_approval(ts)  # valid spec
    env.contents[TS_ID] = SPEC.replace("### TC-002", "### TC-001")
    with pytest.raises(TransitionError):
        pipeline_service._require_test_gate_for_approval(ts)
    env.contents[TS_ID] = LEGACY_TS  # legacy TS: no new rule
    pipeline_service._require_test_gate_for_approval(ts)


def test_tr_approval_does_not_require_test_pass_or_snapshot(monkeypatch):
    from flowgate.flow.workflow.pipeline import service as pipeline
    from flowgate.delivery.verify.runs import service as runner
    from flowgate.flow.workflow.decision import rework as workflow_rework_service

    doc = {"doc_id": "flowgate.default.0632.0012-TR", "type_code": "TR",
           "group_id": GROUP, "project_id": "flowgate", "id": 52,
           "doc_review_status": "pending_review", "revision_no": 1, "meta": "{}"}
    monkeypatch.setattr(pipeline.db_docs, "get_by_id", lambda _id: doc)
    monkeypatch.setattr(pipeline.db_docs, "update", lambda _id, values: {**doc, **values})
    monkeypatch.setattr(pipeline, "_require_document_body_for_approval", lambda *a: None)
    # This test isolates the TR test-gate contract; workflow-head ordering has its own tests.
    monkeypatch.setattr(pipeline, "_require_workflow_head_for_approval", lambda *a, **_kw: None)
    monkeypatch.setattr(pipeline, "log_state_changed", lambda **kw: None)
    monkeypatch.setattr(workflow_rework_service, "clear_return_point_if_complete", lambda *a: None)
    monkeypatch.setattr(runner, "tsr_gate_state", lambda *a: pytest.fail("TR read TSR gate"))

    result = pipeline.transition_document_review(
        doc_id=doc["doc_id"], action="approve", actor_user_id="u",
        user_permissions={"document.approve"},
    )
    assert result["doc_review_status"] == "approved"
    assert "test_basis" not in result and "spec_initialization" not in result


def _chain(env, *, target_seq, tsr_seq=11, next_incomplete=None, row=True, row_target="same"):
    env.chain_token = {"issued_to": "usr_admin", "continuation_target_seq": target_seq,
                       "continuation_locale": "ko"}
    env.tsr_item = {"id": 5, "item_seq": tsr_seq, "type": "TSR", "result_doc_id": None}
    env.next_incomplete = next_incomplete
    env.paused_row = (
        {"group_id": GROUP, "stop_kind": "system", "stop_code": "test_run_pending",
         "stop_run_id": "aiv_hop", "paused_by": "usr_admin",
         "continuation_target_seq": target_seq if row_target == "same" else row_target}
        if row else None
    )


def _bind_tsr_slot(env):
    env.tsr_item["result_doc_id"] = TSR_ID


def test_chain_pass_with_target_beyond_tsr_resumes_the_next_head(env):
    _chain(env, target_seq=14, next_incomplete=12)
    recorded, outcome = _submit(
        env, [{"case_id": "TC-001", "status": "PASS"}, {"case_id": "TC-002", "status": "PASS"}],
        triggered_via="token", chain_context={"api_base_url": "http://h:8089/flowgate/api/v1", "locale": "ko"},
    )
    # _submit's TSR registration binds the slot in production; emulate the slot read-back.
    _bind_tsr_slot(env)
    again = env.svc.continue_chain_after_test_gate(env.docs[TS_ID], recorded["run"])
    assert env.docs[TSR_ID]["doc_review_status"] == "approved"   # chain auto-approve, gate PASS
    assert again["action"] == "resumed"
    call = env.resumes[-1]
    assert call["group_id"] == GROUP and call["user_id"] == "usr_admin"
    assert call["api_base_url"] == "http://h:8089/flowgate/api/v1"
    assert env.ended == []


def test_chain_pass_with_tsr_target_ends_the_chain_and_clears_the_row(env):
    _chain(env, target_seq=11, next_incomplete=12)
    _submit(env, [{"case_id": "TC-001", "status": "PASS"}, {"case_id": "TC-002", "status": "PASS"}],
            triggered_via="token")
    _bind_tsr_slot(env)
    out = env.svc.continue_chain_after_test_gate(env.docs[TS_ID])
    assert out["action"] == "ended"
    assert env.deleted_rows == [(GROUP, "aiv_hop")]
    assert env.ended and env.ended[-1]["doc_id"] == TSR_ID
    assert env.resumes == []


def test_chain_pass_before_the_hop_finalizes_defers_to_the_finalize_hook(env):
    _chain(env, target_seq=14, next_incomplete=12, row=False)
    _submit(env, [{"case_id": "TC-001", "status": "PASS"}, {"case_id": "TC-002", "status": "PASS"}],
            triggered_via="token")
    _bind_tsr_slot(env)
    assert env.svc.continue_chain_after_test_gate(env.docs[TS_ID])["action"] == "deferred"
    assert env.resumes == []
    # the hop finalizes → the durable row is parked → the finalize hook resumes
    _chain(env, target_seq=14, next_incomplete=12)
    _bind_tsr_slot(env)
    out = env.svc.resume_test_gate_chain_for_hop(TS_ID, api_base_url="http://w/api/v1", locale="ko")
    assert out["action"] == "resumed" and env.resumes[-1]["api_base_url"] == "http://w/api/v1"


def test_run_to_end_chain_resumes_while_steps_remain(env):
    _chain(env, target_seq=14, next_incomplete=12, row_target=None)
    _submit(env, [{"case_id": "TC-001", "status": "PASS"}, {"case_id": "TC-002", "status": "PASS"}],
            triggered_via="token")
    _bind_tsr_slot(env)
    assert env.svc.continue_chain_after_test_gate(env.docs[TS_ID])["action"] == "resumed"
    env.next_incomplete = None
    assert env.svc.continue_chain_after_test_gate(env.docs[TS_ID])["action"] == "ended"


@pytest.mark.parametrize("second, overall", [("FAIL", "FAIL"), ("BLOCKED", "BLOCKED"), (None, "NOT_RUN")])
def test_chain_never_resumes_past_a_non_pass_gate(env, second, overall):
    _chain(env, target_seq=14, next_incomplete=11)
    results = [{"case_id": "TC-001", "status": "PASS"}]
    if second:
        results.append({"case_id": "TC-002", "status": second})
    recorded, outcome = _submit(env, results, triggered_via="token")
    assert outcome["overall"] == overall and outcome["gate_passed"] is False
    assert env.docs[TSR_ID]["doc_review_status"] != "approved"
    assert env.resumes == []
    if overall == "FAIL":
        # failure-origin review (product_defect / test_defect / hold) is dispatched
        assert env.dispatched == [recorded["run"]["run_id"]]
        assert env.db_test_runs.get_run(recorded["run"]["run_id"])["error"] == "failure_origin_pending"
    else:
        assert env.dispatched == []
        assert env.relabels == [(GROUP, "test_gate_blocked", "aiv_hop")]
        assert env.notified == [recorded["run"]["run_id"]]


def test_manual_fail_is_left_to_the_human(env):
    recorded, outcome = _submit(env, [{"case_id": "TC-001", "status": "FAIL"}])
    assert outcome["failure_origin"] == {"routed": "human", "run_id": recorded["run"]["run_id"]}
    assert env.dispatched == []
    assert all(t["action"] != "approve" for t in env.transitions)
    assert env.docs[TSR_ID]["doc_review_status"] != "approved"


def test_failure_origin_evidence_and_rework_wording_for_a_spec_run(env):
    from flowgate.delivery.report.review import failure_origin_review as fo

    _chain(env, target_seq=14)
    recorded, _ = _submit(env, [{"case_id": "TC-001", "status": "PASS"},
                                {"case_id": "TC-002", "status": "FAIL", "actual": "no badge",
                                 "evidence": [{"kind": "screenshot", "value": "shot.png"}]}],
                          triggered_via="token")
    run = env.db_test_runs.get_run(recorded["run"]["run_id"])
    items = env.db_test_runs.list_cases(run["run_id"])
    text = fo.build_rework_instruction(classification="test_defect", doc=env.docs[TS_ID], run=run, items=items)
    assert "test automation, the Case ID mapping or the evidence" in text
    assert "Do not weaken the TS expected result" in text
    assert "TC-002" in text and "no badge" in text and "shot.png" in text
    product = fo.build_rework_instruction(classification="product_defect", doc=env.docs[TS_ID], run=run, items=items)
    assert "must not be weakened" in product


def test_legacy_async_pass_resumes_through_the_same_helper(env):
    """The executable path: finish_run first, then the gate outcome drives the chain."""
    _chain(env, target_seq=14, next_incomplete=12)
    env.store._execute(
        "INSERT INTO test_runs (run_id, doc_id, revision_no, status, triggered_via, runner_id, "
        "created_at, tsr_doc_id, result_meta) VALUES ('trun_leg', ?, 2, 'passed', 'token', 'u', "
        "'2026-09-27T00:00:00+09:00', ?, ?)",
        [TS_ID, TSR_ID, json.dumps({"chain": {"api_base_url": "http://legacy/api/v1"}})],
    )
    env.docs[TSR_ID] = {"doc_id": TSR_ID, "id": 911, "type_code": "TSR", "target_id": TS_ID,
                        "doc_review_status": "approved"}
    _bind_tsr_slot(env)
    out = env.svc.continue_chain_after_test_gate(env.docs[TS_ID], env.db_test_runs.get_run("trun_leg"))
    assert out["action"] == "resumed" and env.resumes[-1]["api_base_url"] == "http://legacy/api/v1"
    # a failed legacy rerun afterwards relabels the parked row and never resumes
    env.store._execute(
        "INSERT INTO test_runs (run_id, doc_id, revision_no, status, triggered_via, runner_id, created_at) "
        "VALUES ('trun_leg2', ?, 2, 'failed', 'token', 'u', '2026-09-27T01:00:00+09:00')", [TS_ID])
    before = len(env.resumes)
    assert env.svc.continue_chain_after_test_gate(env.docs[TS_ID])["action"] == "gate_blocked"
    assert len(env.resumes) == before and env.relabels[-1][1] == "test_gate_blocked"


def test_manned_run_is_not_a_chain(env):
    env.chain_token = {"issued_to": "u", "continuation_target_seq": None}
    _submit(env, [{"case_id": "TC-001", "status": "PASS"}, {"case_id": "TC-002", "status": "PASS"}])
    assert env.docs[TSR_ID]["doc_review_status"] != "approved"   # a human keeps the TSR gate
    assert env.svc.continue_chain_after_test_gate(env.docs[TS_ID])["action"] == "not_chain"


# ── 5. Structured view model, mentions, stop codes, inbox ───────────────────────


def test_describe_test_document_for_ts_and_tsr(env):
    view = env.svc.describe_test_document(env.docs[TS_ID])
    assert view["contract_version"] == 2 and [c["case_id"] for c in view["cases"]] == ["TC-001", "TC-002", "TC-003"]
    assert view["latest_result"] is None and view["errors"] == []
    _submit(env, [{"case_id": "TC-001", "status": "PASS"}])
    tsr_view = env.svc.describe_test_document(env.docs[TSR_ID])
    assert tsr_view["contract_version"] == 2
    assert tsr_view["report"]["overall"] == "NOT_RUN" and tsr_view["gate"]["passed"] is False
    env.contents[TS_ID] = LEGACY_TS
    assert env.svc.describe_test_document(env.docs[TS_ID])["contract_version"] == 1


def test_test_run_mention_follows_the_contract(env):
    doc = env.docs[TS_ID]
    spec_mention = env.svc._build_test_run_mention(
        doc=doc, api_base_url="http://h/api/v1", raw_token="RAW", continuous=True, locale="en",
        specification=True,
    )
    assert '"action": "test_run"' in spec_mention and '"results"' in spec_mention
    assert "junit_xml" in spec_mention and "Never report PASS for a case you did not verify" in spec_mention
    legacy_mention = env.svc._build_test_run_mention(
        doc=doc, api_base_url="http://h/api/v1", raw_token="RAW", continuous=True, locale="en",
    )
    assert '"results"' not in legacy_mention and "executes the TS server-side" in legacy_mention


def test_ts_authoring_guide_defaults_to_the_specification_in_every_locale():
    from flowgate.ai.prompt.mention import service as mention_service

    for locale in ("ko", "en", "ja"):
        text = mention_service._ts_authoring_section(locale)
        assert "test_contract_version: 2" in text
        assert "- expected:" in text and "- required:" in text
        # the legacy executable grammar is still there, after the specification
        assert text.index("test_contract_version: 2") < text.index("cmd")


def test_test_gate_stop_codes_are_resumable_and_keep_the_chain(monkeypatch):
    from flowgate.ai.invoke.engine import finalize, runtime

    assert {"test_run_pending", "test_gate_blocked"} <= runtime.RESUMABLE_STOP_CODES
    assert "test_run_pending" not in runtime.NOTIFY_STOP_CODES
    assert "test_gate_blocked" not in runtime.NOTIFY_STOP_CODES
    assert "resumes on its own" in finalize._stop_reason_text("test_run_pending", {})
    assert "test_run_pending" in finalize._CHAIN_KEEPING_STOPS

    calls = []
    from flowgate.delivery.verify.runs import service as test_run_service

    monkeypatch.setattr(test_run_service, "resume_test_gate_chain_for_hop",
                        lambda doc_id, **kw: calls.append((doc_id, kw)) or {"action": "resumed"})
    finalize._auto_resume_test_gate_chain({"stop_code": "question_pending", "test_gate_doc_id": TS_ID})
    finalize._auto_resume_test_gate_chain({"stop_code": "test_run_pending"})
    assert calls == []
    finalize._auto_resume_test_gate_chain({
        "stop_code": "test_run_pending", "test_gate_doc_id": TS_ID,
        "api_base_url": "http://x/api/v1", "continuation_locale": "ja",
    })
    assert calls == [(TS_ID, {"api_base_url": "http://x/api/v1", "locale": "ja"})]


def test_the_handing_hop_parks_the_ordinary_durable_row_with_its_chain(monkeypatch):
    """The inbox tag → finalize → ai_invoke_paused_chains path the resume later consumes."""
    from flowgate.ai.invoke.repository import ai_invoke_paused_chains as db_paused
    from flowgate.ai.invoke.engine import finalize

    run = {
        "run_id": "aiv_hop", "group_id": GROUP, "doc_ref": f"{GROUP}.0001-R", "mode": "continuous",
        "issued_to": "usr_admin", "end_reason": "exited", "inbox_stop_code": "test_run_pending",
        "continuation_target_seq": 14, "docs_target": 1, "docs_reached": 1,
        "chain_id": "chain-7", "chain_docs_target": 9, "chain_docs_reached": 4,
        "outcome": "complete", "finished_at": "2026-09-27T14:00:00+09:00",
    }
    code = finalize._resolve_stop_code(run, False)
    assert code == "test_run_pending" and finalize.is_resumable(code)
    run.update(stop_code=code, resumable=True)
    upserts = []
    monkeypatch.setattr(db_paused, "get_by_group", lambda _g: None)
    monkeypatch.setattr(db_paused, "upsert", lambda **kw: upserts.append(kw))
    monkeypatch.setattr(db_paused, "delete_by_group", lambda _g: upserts.append("deleted"))
    finalize._apply_stop_row(run, False)
    assert len(upserts) == 1 and upserts[0] != "deleted"
    row = upserts[0]
    assert (row["stop_kind"], row["stop_code"], row["stop_run_id"]) == ("system", "test_run_pending", "aiv_hop")
    assert (row["continuation_target_seq"], row["paused_by"]) == (14, "usr_admin")
    assert (row["chain_id"], row["chain_docs_target"], row["chain_docs_reached"]) == ("chain-7", 9, 4)


def test_mark_chain_stop_carries_the_test_gate_document(monkeypatch):
    from flowgate.ai.invoke.engine import finalize

    live = {"run_id": "aiv_1"}

    class _Svc:
        def _active_run_for_group(self, _g):
            return live

    monkeypatch.setattr(finalize, "_svc", lambda: _Svc())
    assert finalize.mark_chain_stop(GROUP, "test_run_pending", None, extra={"test_gate_doc_id": TS_ID})
    assert live["inbox_stop_code"] == "test_run_pending" and live["test_gate_doc_id"] == TS_ID


def test_inbox_spec_submission_is_validated_before_numbering():
    from flowgate.workspace.document.inbox import routes as inbox_routes

    assert inbox_routes._spec_ts_submission_failure(LEGACY_TS) is None
    assert inbox_routes._spec_ts_submission_failure(SPEC) is None
    resp = inbox_routes._spec_ts_submission_failure(SPEC.replace("- category: negative", "- category: x"))
    assert resp is not None and resp.status_code == 400
    body = json.loads(resp.body)
    assert body["error"]["code"] == "invalid_spec"
    assert "category must be one of" in body["error_message"]


def _token(target_seq):
    return {
        "token_id": "tok-spec", "project": "flowgate", "issued_to": "usr_admin", "group_id": GROUP,
        "action_scope": "test_run", "doc_ref": TS_ID, "dry_run_count": 0,
        "continuation_target_seq": target_seq, "continuation_review_mode": 0,
        "continuation_locale": "ko",
    }


@pytest.mark.parametrize(
    "target, results, stop",
    [
        (14, [{"case_id": "TC-001", "status": "PASS"}, {"case_id": "TC-002", "status": "PASS"}], "test_run_pending"),
        (14, [{"case_id": "TC-001", "status": "FAIL"}], "test_gate_blocked"),
    ],
)
def test_inbox_test_run_records_spec_results_and_tags_the_chain(env, monkeypatch, target, results, stop):
    from unittest.mock import MagicMock

    from inbox_client import post_inbox
    from flowgate.workspace.document.inbox import routes as inbox_routes
    from flowgate.ai.invoke import service as ai_invoke_service

    _chain(env, target_seq=target, next_incomplete=12, row=False)
    monkeypatch.setattr(inbox_routes.token_service, "verify", lambda _raw: _token(target))
    monkeypatch.setattr(env.svc, "token_can_run_tests", lambda *_a, **_k: True)
    monkeypatch.setattr(inbox_routes.db_docs, "get_by_id", lambda doc_id: env.docs.get(doc_id))
    consume = MagicMock()
    monkeypatch.setattr(inbox_routes.token_service, "consume", consume)
    marks = []
    monkeypatch.setattr(ai_invoke_service, "mark_chain_stop",
                        lambda group, code, detail=None, **kw: marks.append((group, code, kw)) or True)

    resp = post_inbox({"action": "test_run", "project": "flowgate", "doc_id": TS_ID,
                       "results": results, "overall": "PASS"})
    data = resp.json()
    assert resp.status_code == 201, data
    assert data["contract_version"] == 2 and data["continuation_stop_code"] == stop
    assert data["overall"] == ("PASS" if stop == "test_run_pending" else "FAIL")
    consume.assert_called_once()
    assert marks[-1][0] == GROUP and marks[-1][1] == stop
    assert marks[-1][2]["extra"] == {"test_gate_doc_id": TS_ID}


def test_inbox_test_run_invalid_results_do_not_consume_the_token(env, monkeypatch):
    from unittest.mock import MagicMock

    from inbox_client import post_inbox
    from flowgate.workspace.document.inbox import routes as inbox_routes

    monkeypatch.setattr(inbox_routes.token_service, "verify", lambda _raw: _token(14))
    monkeypatch.setattr(env.svc, "token_can_run_tests", lambda *_a, **_k: True)
    monkeypatch.setattr(inbox_routes.db_docs, "get_by_id", lambda doc_id: env.docs.get(doc_id))
    consume = MagicMock()
    monkeypatch.setattr(inbox_routes.token_service, "consume", consume)
    resp = post_inbox({"action": "test_run", "project": "flowgate", "doc_id": TS_ID,
                       "results": [{"case_id": "TC-001", "status": "GREEN"}]})
    assert resp.status_code == 422 and resp.json()["error"] == "invalid_results"
    consume.assert_not_called()
    assert env.db_test_runs.list_by_doc(TS_ID) == []


def test_ui_results_route_records_and_reports(env, monkeypatch):
    from starlette.requests import Request

    from flowgate.delivery.verify.runs import routes as test_run_routes

    monkeypatch.setattr(test_run_routes, "verify_bearer",
                        lambda _r: {"_is_user_jwt": True, "issued_to": "usr_admin", "is_admin": 1})
    monkeypatch.setattr(test_run_routes.db_docs, "get_by_id", lambda doc_id: env.docs.get(doc_id))
    request = Request({"type": "http", "headers": [(b"x-locale", b"en")], "method": "POST", "path": "/"})
    body = test_run_routes.TestResultsBody(
        doc_id=TS_ID, results=[{"case_id": "TC-001", "status": "PASS"}, {"case_id": "TC-002", "status": "PASS"}],
        overall="FAIL",
    )
    resp = test_run_routes.post_test_results(body, request)
    data = json.loads(resp.body)
    assert resp.status_code == 201
    assert data["overall"] == "PASS" and data["gate_passed"] is True and data["tsr_doc_id"] == TSR_ID
    assert [c["case_status"] for c in data["cases"]] == ["PASS", "PASS", "NOT_RUN"]


def test_structured_editor_route_saves_through_the_content_path(env, monkeypatch):
    from flowgate.workspace.document.core import routes as documents_router

    saved = {}
    monkeypatch.setattr(documents_router.document_service, "get_document", lambda doc_id: env.docs.get(doc_id))
    monkeypatch.setattr(documents_router, "update_document_content",
                        lambda doc_id, body, user, request=None: saved.update(doc_id=doc_id, content=body.content)
                        or {"data": {"doc_id": doc_id}, "content": body.content})
    env.contents[TS_ID] = "---\nproject: flowgate\ntype: TS\n---\n"
    unrunnable = spec.parse_spec(SPEC)["cases"]
    # an automated case the editor adds must be runnable; nothing is written otherwise.
    with pytest.raises(HTTPException) as exc:
        documents_router.save_test_spec(TS_ID, documents_router.TestSpecSaveBody(cases=unrunnable, title="t"),
                                        current_user={"user_id": "usr_admin"})
    assert exc.value.status_code == 422 and [(e["case_id"], e["field"], e["code"]) for e in exc.value.detail["errors"]] == [
        ("TC-001", "run_command", "command_missing")]
    assert saved == {}
    cases = [{**case, "run_command": "node --test tests/permission.test.mjs"} if case["execution_mode"] == "automated" else case
             for case in unrunnable]
    body = documents_router.TestSpecSaveBody(cases=cases, title="권한 시험사양", locale="ko")
    documents_router.save_test_spec(TS_ID, body, current_user={"user_id": "usr_admin"})
    assert saved["doc_id"] == TS_ID
    assert saved["content"].startswith("---\nproject: flowgate\ntype: TS\ntest_contract_version: 2\n---\n")
    assert spec.parse_spec(saved["content"])["cases"] == _saved(cases)

    bad = documents_router.TestSpecSaveBody(cases=[{**cases[0], "category": "happy"}], title="t")
    with pytest.raises(HTTPException) as exc:
        documents_router.save_test_spec(TS_ID, bad, current_user={"user_id": "usr_admin"})
    assert exc.value.status_code == 422 and exc.value.detail["error"] == "invalid_spec"

    env.contents[TS_ID] = LEGACY_TS  # an executable TS is never re-interpreted
    with pytest.raises(HTTPException) as exc:
        documents_router.save_test_spec(TS_ID, body, current_user={"user_id": "usr_admin"})
    assert exc.value.status_code == 409


def test_work_plan_keeps_ts_tsr_two_document_set_without_tsc():
    from flowgate.workspace.document.core import constants

    assert constants.WORK_PLAN_PAIR_MAP.get("TS") == "TSR"
    flat = json.dumps({k: sorted(v) if isinstance(v, (set, frozenset)) else v
                       for k, v in vars(constants).items() if k.isupper()}, default=str)
    assert "TSC" not in flat

# ── the earlier implementation: basis and contract-2 execution ──────────────────────────────────

def _basis_for_test(tag="a"):
    # Basis v3 shape (a run's copy fingerprint + binding); v1/v2 are outdated.
    return {"basis_id": tag * 64, "basis_version": 3, "ts_document_id": TS_ID,
            "ts_revision_no": 2,
            "source": {"kind": "run_source", "exclusion_policy_version": "source-fingerprint-v1",
                       "content_fingerprint": tag * 64},
            "test_assets": {"policy_version": "test-asset-v2", "manifest_hash": tag * 64,
                            "asset_count": 1},
            "execution_profile": {"runner_generation": 2}, "manifest": [],
            "binding": {"git_revision": tag * 40, "source_dirty": True,
                        "measured_at": "2026-10-08T00:00:00+00:00"}}


def test_0632_locator_is_a_restricted_pytest_locator():
    from flowgate.delivery.verify.runs import basis
    assert basis.locator({"execution_mode": "automated",
                          "automation_ref": "tests/test_x.py::test_tc_1"})["capability"] == "case_selectable"
    assert basis.locator({"execution_mode": "automated",
                          "automation_ref": "tests/test_x.py"})["capability"] == "suite_only"
    for raw in ("python -m pytest tests/test_x.py", "tests/test_x.py;rm -rf /",
                "tests/../test_x.py", "tests/test_x.py$(id)"):
        assert basis.locator({"execution_mode": "automated", "automation_ref": raw})[
            "capability"] == "unbound"
    assert basis.locator({"execution_mode": "automated", "automation_ref": ""})[
        "capability"] == "command_missing"
    assert basis.locator({"execution_mode": "manual", "automation_ref": "tests/test_x.py"})[
        "capability"] == "manual"


def test_0632_exact_basis_carry(env, monkeypatch):
    # there is no initialization run any more; carry-over is per exact Basis.
    from flowgate.delivery.verify.runs import basis
    current = _basis_for_test()
    monkeypatch.setattr(basis, "resolve", lambda doc, cases, **kw: current)
    assert not hasattr(basis, "initialize")
    _submit(env, [{"case_id": "TC-001", "status": "PASS"}])
    second, _ = _submit(env, [{"case_id": "TC-002", "status": "PASS"}])
    assert second["run"]["overall"] == "PASS"
    assert env.docs[TSR_ID]["revision_no"] >= 1
    next_basis = _basis_for_test("b")  # the live source changed: manual results measure it
    monkeypatch.setattr(basis, "resolve", lambda doc, cases, **kw: next_basis)
    third, _ = _submit(env, [{"case_id": "TC-002", "status": "PASS"}])
    rows = {c["case_no"]: c for c in env.db_test_runs.list_cases(third["run"]["run_id"])}
    assert rows["TC-001"]["case_status"] == "NOT_RUN"
    assert third["run"]["overall"] == "NOT_RUN"
    assert any(r["overall"] == "PASS" for r in env.db_test_runs.list_by_doc(TS_ID))


def test_0632_case_and_full_admission_preserve_modes_and_concurrency(env, monkeypatch):
    from flowgate.delivery.verify.runs import basis
    from flowgate.ai.invoke import spec_execution as execution
    env.contents[TS_ID] = SPEC.replace(
        "- check_points: 권한 검사 / 응답 코드\n",
        "- check_points: 권한 검사 / 응답 코드\n- automation_ref: tests/test_x.py::test_tc_1\n",
    )
    current = _basis_for_test()
    monkeypatch.setattr(basis, "resolve", lambda doc, cases, **kw: current)
    monkeypatch.setattr(env.svc, "_emit_started", lambda *a, **k: None)
    with pytest.raises(HTTPException) as exc:
        execution.admit(TS_ID, case_id="TC-002", runner_id="u", locale="ko")
    assert exc.value.detail["error"] == "case_not_selectable"
    run = execution.admit(TS_ID, case_id="TC-001", runner_id="u", locale="ko")
    assert run["selected_case_ids"] == ["TC-001"]
    assert env.db_test_runs.get_run(run["run_id"])["contract_version"] == 2
    with pytest.raises(HTTPException) as exc:
        execution.admit(TS_ID, case_id=None, runner_id="u", locale="ko")
    assert exc.value.detail["error"] == "run_in_progress"
    env.db_test_runs.finish_run(run_id=run["run_id"], status="cancelled")
    full = execution.admit(TS_ID, case_id=None, runner_id="u", locale="ko")
    assert full["selected_case_ids"] == ["TC-001"]


def test_0632_suite_only_and_unbound_admission(env, monkeypatch):
    from flowgate.delivery.verify.runs import basis
    from flowgate.ai.invoke import spec_execution as execution
    current = _basis_for_test()
    monkeypatch.setattr(basis, "resolve", lambda doc, cases, **kw: current)
    monkeypatch.setattr(env.svc, "_emit_started", lambda *a, **k: None)
    env.contents[TS_ID] = SPEC.replace(
        "- check_points: 권한 검사 / 응답 코드\n",
        "- check_points: 권한 검사 / 응답 코드\n- automation_ref: tests/test_x.py\n",
    )
    with pytest.raises(HTTPException) as exc:
        execution.admit(TS_ID, case_id="TC-001", runner_id="u", locale="ko")
    assert exc.value.detail["capability"] == "suite_only"
    assert execution.admit(TS_ID, case_id=None, runner_id="u", locale="ko")[
        "selected_case_ids"] == ["TC-001"]


def test_0632_existing_worker_executes_a_selected_case(env, monkeypatch, tmp_path):
    from flowgate.delivery.verify.runs import basis
    from flowgate.ai.invoke import spec_execution as execution
    current = _basis_for_test()
    env.contents[TS_ID] = SPEC.replace(
        "- check_points: 권한 검사 / 응답 코드\n",
        "- check_points: 권한 검사 / 응답 코드\n- automation_ref: tests/test_x.py::test_tc_1\n",
    )
    monkeypatch.setattr(basis, "resolve", lambda doc, cases, **kw: current)
    monkeypatch.setattr(env.svc, "_emit_started", lambda *a, **k: None)
    _measured(env, monkeypatch, current, tmp_path)
    monkeypatch.setattr(execution.ExistingRunnerAdapter, "run_pytest",
                        lambda nodeid, root, scratch, active: (
                            "pass", "<testsuite><testcase name='test_tc_1'/></testsuite>", 0, ""))
    admitted = execution.admit(TS_ID, case_id="TC-001", runner_id="u", locale="ko")
    env.svc.execute_run(env.db_test_runs.get_run(admitted["run_id"]))
    assert env.db_test_runs.get_run(admitted["run_id"])["status"] == "passed"
    result = env.db_test_runs.latest_spec_result(TS_ID, 2, current["basis_id"])
    assert result["overall"] == "NOT_RUN"  # manual required TC-002 stays NOT_RUN
    rows = {row["case_no"]: row for row in env.db_test_runs.list_cases(result["run_id"])}
    assert rows["TC-001"]["case_status"] == "PASS"
    assert rows["TC-002"]["case_status"] == "NOT_RUN"


def test_0684_source_change_during_the_run_records_a_stale_result(env, monkeypatch, tmp_path):
    # finalizing: the result is recorded under the Basis the run executed, even
    # when the source moved meanwhile; it is marked not valid for the current source, the
    # gate stays closed and nothing resumes.
    from flowgate.delivery.verify.runs import basis
    from flowgate.ai.invoke import spec_execution as execution
    first, second = _basis_for_test(), _basis_for_test("b")
    live = {"basis": first}
    env.contents[TS_ID] = SPEC.replace(
        "- check_points: 권한 검사 / 응답 코드\n",
        "- check_points: 권한 검사 / 응답 코드\n- automation_ref: tests/test_x.py::test_tc_1\n",
    )
    monkeypatch.setattr(basis, "resolve", lambda doc, cases, **kw: live["basis"])
    monkeypatch.setattr(env.svc, "_emit_started", lambda *a, **k: None)
    _measured(env, monkeypatch, first, tmp_path)

    def change_source(nodeid, root, scratch, active):
        live["basis"] = second
        return "pass", "<testsuite><testcase name='test_tc_1'/></testsuite>", 0, ""
    monkeypatch.setattr(execution.ExistingRunnerAdapter, "run_pytest", change_source)
    admitted = execution.admit(TS_ID, case_id="TC-001", runner_id="u", locale="ko")
    env.svc.execute_run(env.db_test_runs.get_run(admitted["run_id"]))
    assert env.db_test_runs.get_run(admitted["run_id"])["status"] == "passed"
    recorded = env.db_test_runs.latest_spec_result(TS_ID, 2, first["basis_id"])
    assert recorded is not None  # the true result for the source that ran is kept
    rows = {row["case_no"]: row for row in env.db_test_runs.list_cases(recorded["run_id"])}
    assert rows["TC-001"]["case_status"] == "PASS"
    verdict = json.loads(recorded["result_meta"])["live_verdict"]
    assert verdict["state"] == "stale" and "source_changed" in verdict["reasons"]
    assert env.db_test_runs.latest_spec_result(TS_ID, 2, second["basis_id"]) is None
    text = (tmp_path / "0011-TSR_document.md").read_text(encoding="utf-8")
    assert "실행 후 소스가 바뀌어" in text and "source_fingerprint" in text
    gate = env.svc.tsr_gate_state(env.docs[TSR_ID])
    assert gate["passed"] is False and gate["stale"] is True and gate["basis_state"] == "stale"
    assert env.dispatched == [] and env.resumes == []


def test_0684_approval_rolls_back_if_the_run_cannot_be_admitted(monkeypatch):
    from flowgate.flow.workflow.pipeline import service as pipeline
    from flowgate.ai.invoke import spec_execution as execution
    from flowgate.delivery.verify.runs import basis
    from flowgate.delivery.verify.runs import service as runner
    from flowgate.flow.workflow.decision import rework as workflow_rework_service
    from flowgate.flow.workflow.repository import events as db_events
    monkeypatch.setattr(db_events, "insert_event", lambda *a, **kw: None)
    doc = {"doc_id": TS_ID, "type_code": "TS", "group_id": GROUP,
           "project_id": "flowgate", "doc_review_status": "pending_review",
           "revision_no": 2, "id": 42, "meta": "{}"}
    monkeypatch.setattr(pipeline.db_docs, "get_by_id", lambda _id: doc)
    def update(_id, values):
        doc.update(values)
        return doc
    monkeypatch.setattr(pipeline.db_docs, "update", update)
    monkeypatch.setattr(pipeline, "_require_document_body_for_approval", lambda *a: None)
    monkeypatch.setattr(pipeline, "_require_test_gate_for_approval", lambda *a: None)
    monkeypatch.setattr(pipeline, "_require_workflow_head_for_approval", lambda *a, **k: None)
    monkeypatch.setattr(pipeline, "log_state_changed", lambda **kw: None)
    monkeypatch.setattr(workflow_rework_service, "clear_return_point_if_complete", lambda *a: None)
    automated = SPEC.replace(
        "- check_points: 권한 검사 / 응답 코드\n",
        "- check_points: 권한 검사 / 응답 코드\n- automation_ref: tests/test_x.py::test_tc_1\n",
    )
    content = {"spec": automated}
    monkeypatch.setattr(runner, "_read_doc_content_or_empty", lambda _doc: content["spec"])
    from flowgate.ai.source import source_fingerprint
    monkeypatch.setattr(source_fingerprint, "copy_measured",
                        lambda *a, **k: pytest.fail("approval never copies"))
    monkeypatch.setattr(source_fingerprint, "measure",
                        lambda *a, **k: pytest.fail("approval never measures"))
    monkeypatch.setattr(basis, "resolve", lambda *a, **k: pytest.fail("approval never measures"))
    monkeypatch.setattr(runner, "_active_tsr_for_ts", lambda _doc: None)
    monkeypatch.setattr(execution, "check_automation_assets", lambda _doc, _selected: None)
    monkeypatch.setattr(execution, "admission_blocker", lambda _doc_id: None)
    monkeypatch.setattr(runner, "_emit_started", lambda *a, **k: None)
    monkeypatch.setattr(runner, "_broadcast", lambda *a, **k: None)
    @contextmanager
    def transaction():
        before = doc.copy()
        try:
            yield
        except Exception:
            doc.clear()
            doc.update(before)
            raise
    monkeypatch.setattr(pipeline, "get_store", lambda: type("Store", (), {"transaction": staticmethod(transaction)})())
    monkeypatch.setattr(execution, "admit_on_approval",
                        lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("report failed")))
    with pytest.raises(RuntimeError, match="report failed"):
        pipeline.transition_document_review(
            doc_id=TS_ID, action="approve", actor_user_id="u",
            user_permissions={"document.approve"},
        )
    assert doc["doc_review_status"] == "pending_review" and doc["meta"] == "{}"
    monkeypatch.setattr(execution, "admit_on_approval", lambda *a, **kw: {
        "run": {"run_id": "r", "doc_id": TS_ID}, "tsr_doc_id": TSR_ID,
        "selected_case_ids": ["TC-001"]})
    result = pipeline.transition_document_review(
        doc_id=TS_ID, action="approve", actor_user_id="u",
        user_permissions={"document.approve"},
    )
    assert result["doc_review_status"] == "approved"
    assert "test_basis" not in json.loads(doc["meta"])
    assert result["spec_execution"] == {"run_id": "r", "tsr_doc_id": TSR_ID,
                                        "selected_case_ids": ["TC-001"], "status": "queued"}
    # A TS with no runnable automated Case is approved with no run at all.
    doc.update({"doc_review_status": "pending_review", "meta": "{}"})
    content["spec"] = SPEC
    monkeypatch.setattr(execution, "admit_on_approval",
                        lambda *a, **kw: pytest.fail("nothing to run, nothing admitted"))
    result = pipeline.transition_document_review(
        doc_id=TS_ID, action="approve", actor_user_id="u",
        user_permissions={"document.approve"},
    )
    assert result["doc_review_status"] == "approved" and result["spec_execution"] is None


def test_0632_source_identity_change_invalidates_current_gate(env, monkeypatch):
    from flowgate.delivery.verify.runs import basis
    first, changed = _basis_for_test(), _basis_for_test("b")
    monkeypatch.setattr(basis, "resolve", lambda doc, cases, **kw: first)
    _submit(env, [{"case_id": "TC-001", "status": "PASS"},
                  {"case_id": "TC-002", "status": "PASS"}])
    assert env.svc.tsr_gate_state(env.docs[TSR_ID])["passed"] is True
    monkeypatch.setattr(basis, "resolve", lambda doc, cases, **kw: changed)
    gate = env.svc.tsr_gate_state(env.docs[TSR_ID])
    assert gate["passed"] is False and gate["overall"] == "NOT_RUN" and gate["stale"]
    assert gate["basis_state"] == "stale" and "source_changed" in gate["basis_reasons"]
    # a new manual result measures the changed source and is recorded
    # under it; nothing carries over from the other Basis.
    recorded = env.svc.record_spec_results(doc_id=TS_ID, runner_id="u", triggered_via="ui",
                                           results=[{"case_id": "TC-001", "status": "PASS"}])
    meta = json.loads(recorded["run"]["result_meta"])
    assert meta["basis_id"] == changed["basis_id"] and recorded["run"]["overall"] == "NOT_RUN"
    assert any(row["overall"] == "PASS" for row in env.db_test_runs.list_by_doc(TS_ID))


def test_0632_chain_token_starts_spec_execution_without_results(env, monkeypatch):
    from unittest.mock import MagicMock
    from inbox_client import post_inbox
    from flowgate.workspace.document.inbox import routes as inbox_routes
    from flowgate.ai.invoke import service as ai_invoke_service
    from flowgate.delivery.verify.runs import basis
    current = _basis_for_test()
    env.contents[TS_ID] = SPEC.replace(
        "- check_points: 권한 검사 / 응답 코드\n",
        "- check_points: 권한 검사 / 응답 코드\n- automation_ref: tests/test_x.py::test_tc_1\n",
    )
    monkeypatch.setattr(basis, "resolve", lambda doc, cases, **kw: current)
    monkeypatch.setattr(env.svc, "_emit_started", lambda *a, **k: None)
    monkeypatch.setattr(inbox_routes.token_service, "verify", lambda _raw: _token(14))
    monkeypatch.setattr(env.svc, "token_can_run_tests", lambda *_a, **_k: True)
    consume = MagicMock()
    monkeypatch.setattr(inbox_routes.token_service, "consume", consume)
    marks = []
    monkeypatch.setattr(ai_invoke_service, "mark_chain_stop",
                        lambda group, code, detail=None, **kw: marks.append((group, code)) or True)
    resp = post_inbox({"action": "test_run", "project": "flowgate", "doc_id": TS_ID})
    assert resp.status_code == 202, resp.json()
    assert resp.json()["selected_case_ids"] == ["TC-001"]
    assert resp.json()["continuation_async"] is True
    consume.assert_called_once()
    assert marks[-1] == (GROUP, "test_run_pending")


# ── the earlier implementation: one Basis Verdict for every caller ───────────────────────────────

def _changed_source_basis():
    changed = _basis_for_test()
    return {**changed, "basis_id": "f" * 64,
            "source": {**changed["source"], "content_fingerprint": "f" * 64}}


def _automated_spec(env):
    env.contents[TS_ID] = SPEC.replace(
        "- check_points: 권한 검사 / 응답 코드\n",
        "- check_points: 권한 검사 / 응답 코드\n- automation_ref: tests/test_x.py::test_tc_1\n",
    )


def _measured(env, monkeypatch, measured, root):
    """The run's preparing phase: its copy is ``root``, its Basis ``measured``."""
    from flowgate.ai.invoke import spec_execution as execution
    calls = []

    def prepare(doc, run, cases):
        calls.append(run["run_id"])
        return measured, root, root / "scratch"
    monkeypatch.setattr(execution.ExecutionRootResolver, "prepare", prepare)
    return calls


def test_0682_product_change_is_the_same_stale_for_every_caller(env, monkeypatch, tmp_path):
    from flowgate.delivery.verify.runs import basis
    from flowgate.ai.invoke import spec_execution as execution
    current = _basis_for_test()
    _automated_spec(env)
    live = {"basis": current}
    monkeypatch.setattr(basis, "resolve", lambda doc, cases, **kw: live["basis"])
    monkeypatch.setattr(env.svc, "_emit_started", lambda *a, **k: None)
    _measured(env, monkeypatch, current, tmp_path)  # the run copies before the product change
    monkeypatch.setattr(execution.ExistingRunnerAdapter, "run_pytest",
                        lambda nodeid, root, scratch, active: (
                            "pass", "<testsuite><testcase name='test_tc_1'/></testsuite>", 0, ""))
    _seed_server_result(env, monkeypatch, [{"case_id": "TC-001", "status": "PASS"},
                                           {"case_id": "TC-002", "status": "PASS"}])
    assert env.svc.tsr_gate_state(env.docs[TSR_ID])["passed"] is True
    admitted = execution.admit(TS_ID, case_id="TC-001", runner_id="u", locale="ko")

    live["basis"] = _changed_source_basis()  # a product file changed after the run copied
    reasons = [basis.REASON_SOURCE]
    with pytest.raises(HTTPException) as refused:
        execution.admit(TS_ID, case_id=None, runner_id="u", locale="ko")
    # admission does not measure; only the run in progress keeps it out.
    assert refused.value.detail["error"] == "run_in_progress"
    with pytest.raises(HTTPException) as refused:
        env.svc.record_spec_results(doc_id=TS_ID, runner_id="u", triggered_via="ui",
                                    results=[{"case_id": "TC-002", "status": "PASS"}])
    assert refused.value.detail["error"] == "run_in_progress"
    env.svc.execute_run(env.db_test_runs.get_run(admitted["run_id"]))
    recorded = env.db_test_runs.latest_by_doc(TS_ID)
    meta = json.loads(recorded["result_meta"])
    assert meta["basis_id"] == current["basis_id"]  # recorded under what ran
    assert meta["live_verdict"] == {"state": "stale", "reasons": reasons,
                                    "live_basis_id": "f" * 64}
    gate = env.svc.tsr_gate_state(env.docs[TSR_ID])
    assert gate["passed"] is False and gate["overall"] == "NOT_RUN"
    assert gate["basis_state"] == "stale" and gate["basis_reasons"] == reasons
    view = env.svc.describe_test_document(env.docs[TS_ID])
    assert view["basis_valid"] is False
    assert view["basis_verdict"]["state"] == "stale" and view["basis_verdict"]["reasons"] == reasons
    assert view["basis_source"]["kind"] == "run_source"
    assert view["effective_run_id"] is None
    assert view["stale_previous_result"]["run_id"] == recorded["run_id"]


def test_0682_unmeasurable_source_is_unavailable_and_ends_runs_unverifiable(env, monkeypatch, tmp_path):
    from flowgate.delivery.verify.runs import basis
    from flowgate.ai.invoke import spec_execution as execution
    current = _basis_for_test()
    _automated_spec(env)
    live = {"error": None}

    def resolve(doc, cases, **kw):
        if live["error"]:
            raise basis.BasisUnverifiable(live["error"])
        return current
    monkeypatch.setattr(basis, "resolve", resolve)
    monkeypatch.setattr(env.svc, "_emit_started", lambda *a, **k: None)
    _measured(env, monkeypatch, current, tmp_path)

    def measuring_fails(nodeid, root, scratch, active):
        live["error"] = "source_changed"  # the worktree moves while finalize measures it
        return "pass", "<testsuite><testcase name='test_tc_1'/></testsuite>", 0, ""
    monkeypatch.setattr(execution.ExistingRunnerAdapter, "run_pytest", measuring_fails)
    admitted = execution.admit(TS_ID, case_id="TC-001", runner_id="u", locale="ko")
    env.svc.execute_run(env.db_test_runs.get_run(admitted["run_id"]))
    recorded = env.db_test_runs.latest_by_doc(TS_ID)
    assert json.loads(recorded["result_meta"])["live_verdict"]["state"] == "unverifiable"
    text = (tmp_path / "0011-TSR_document.md").read_text(encoding="utf-8")
    assert "현재 소스를 측정할 수 없어" in text
    gate = env.svc.tsr_gate_state(env.docs[TSR_ID])
    assert gate["passed"] is False and gate["basis_state"] == "unverifiable"
    with pytest.raises(HTTPException) as refused:
        env.svc.record_spec_results(doc_id=TS_ID, runner_id="u", triggered_via="ui",
                                    results=[{"case_id": "TC-002", "status": "PASS"}])
    assert refused.value.detail["error"] == "basis_unavailable"
    # admission does not measure -- the next run measures (or refuses) itself.
    again = execution.admit(TS_ID, case_id="TC-001", runner_id="u", locale="ko")
    assert again["basis_id"] is None and again["selected_case_ids"] == ["TC-001"]
    view = env.svc.describe_test_document(env.docs[TS_ID])
    assert view["basis_valid"] is False and view["basis_verdict"]["state"] == "unverifiable"


def test_0682_prepare_refusal_ends_the_run_without_execution(env, monkeypatch, tmp_path):
    # the run's own measurement refuses (the capture saw the source change);
    # nothing runs, it is not a FAIL, and the report the run opened says why.
    from flowgate.ai.invoke import spec_execution as execution
    _automated_spec(env)
    monkeypatch.setattr(env.svc, "_emit_started", lambda *a, **k: None)
    admitted = execution.admit(TS_ID, case_id="TC-001", runner_id="u", locale="ko")
    report = tmp_path / "0011-TSR_document.md"
    assert "PENDING" in report.read_text(encoding="utf-8")

    def refuse(doc, run, cases):
        raise ValueError("basis_capture_failed:source_changed")
    monkeypatch.setattr(execution.ExecutionRootResolver, "prepare", refuse)
    monkeypatch.setattr(execution.ExistingRunnerAdapter, "run_pytest",
                        lambda *a: pytest.fail("an unmeasured source must not execute"))
    env.svc.execute_run(env.db_test_runs.get_run(admitted["run_id"]))
    run = env.db_test_runs.get_run(admitted["run_id"])
    assert run["status"] == "failed" and run["error"] == "basis_capture_failed"
    meta = json.loads(run["result_meta"])
    assert meta["prepare_refused"] == {"error": "basis_capture_failed", "reasons": "source_changed"}
    assert meta["phase"] == "finished" and run["tsr_doc_id"] == TSR_ID
    assert meta["basis_id"] is None and "test_basis" not in json.loads(env.docs[TS_ID].get("meta") or "{}")
    text = report.read_text(encoding="utf-8")
    assert "준비 실패" in text and "basis_capture_failed: source_changed" in text
    assert "PENDING" not in text
    assert env.dispatched == []  # not a FAIL: no failure-origin review
    assert env.svc.tsr_gate_state(env.docs[TSR_ID])["passed"] is False


def _git_worktree(root):
    import subprocess
    (root / "tests").mkdir(parents=True)
    (root / "server").mkdir()
    (root / "tests" / "test_x.py").write_text(
        "from pathlib import Path\n\n\ndef test_tc_1():\n"
        "    assert Path('server/app.py').read_text().strip() == 'VALUE = 1'\n")
    (root / "server" / "app.py").write_text("VALUE = 1\n")
    for args in (["init"], ["config", "user.email", "t@example.invalid"],
                 ["config", "user.name", "T"], ["add", "."], ["commit", "-m", "init"]):
        subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)
    (root / "server" / "untracked.py").write_text("U = 1\n")  # dirty, untracked work
    return root


def test_0684_t2_worker_copies_measures_and_executes_through_the_shared_layer(
        env, monkeypatch, tmp_path):
    # The real preparing phase (copy + fingerprint under the source lock), the real Case
    # process (tr_self_check_executor) and the real finalize measurement, end to end.
    from group_lock_stub import stub_group_lock
    from flowgate.ai.source import source_fingerprint
    from flowgate.delivery.verify.runs import basis
    from flowgate.ai.invoke import spec_execution as execution
    worktree = _git_worktree(tmp_path / "wt")
    monkeypatch.setattr(source_fingerprint, "resolve_worktree", lambda p, g: worktree.resolve())
    monkeypatch.setattr(source_fingerprint, "_MEMO", {})
    monkeypatch.setattr(basis, "source_root", lambda _doc: worktree)
    monkeypatch.setattr(env.svc, "_scratch_dir", lambda doc, run_id: tmp_path / "runs" / run_id)
    stub_group_lock(monkeypatch)
    _automated_spec(env)
    monkeypatch.setattr(env.svc, "_emit_started", lambda *a, **k: None)
    admitted = execution.admit(TS_ID, case_id="TC-001", runner_id="u", locale="ko")
    env.svc.execute_run(env.db_test_runs.get_run(admitted["run_id"]))
    execution_run = env.db_test_runs.get_run(admitted["run_id"])
    assert execution_run["status"] == "passed"
    meta = json.loads(execution_run["result_meta"])
    assert meta["test_basis"]["basis_version"] == 3
    assert meta["test_basis"]["binding"]["source_dirty"] is True
    assert meta["execution_root"]["kind"] == "disposable_copy"
    assert not (tmp_path / "runs" / admitted["run_id"]).exists()  # the copy is removed
    recorded = env.db_test_runs.latest_by_doc(TS_ID)
    rows = {row["case_no"]: row for row in env.db_test_runs.list_cases(recorded["run_id"])}
    assert rows["TC-001"]["case_status"] == "PASS"
    recorded_meta = json.loads(recorded["result_meta"])
    assert recorded_meta["basis_id"] == meta["basis_id"]
    assert recorded_meta["live_verdict"]["state"] == "valid"
    text = (tmp_path / "0011-TSR_document.md").read_text(encoding="utf-8")
    assert meta["test_basis"]["source"]["content_fingerprint"][:12] in text
    assert "현재 소스와 같음" in text
    # Display path: the memo the run left answers without hashing.
    view = env.svc.describe_test_document(env.docs[TS_ID])
    assert view["basis_valid"] is True and view["effective_run_id"] == recorded["run_id"]
    # A live change after the run: the display says "unchecked" (never measures), the
    # decision path measures and says stale.
    (worktree / "server" / "app.py").write_text("VALUE = 2\n")
    hashed = []
    real_hash = source_fingerprint._hash_file
    monkeypatch.setattr(source_fingerprint, "_hash_file",
                        lambda *a, **k: hashed.append(a[1]) or real_hash(*a, **k))
    view = env.svc.describe_test_document(env.docs[TS_ID])
    assert view["basis_valid"] is None and view["basis_verdict"]["state"] == "unchecked"
    assert view["effective_run_id"] == recorded["run_id"]  # shown provisionally, not judged
    shown = env.svc.tsr_gate_state(env.docs[TSR_ID], memo=True)  # the action bar's gate
    assert shown["basis_state"] == "unchecked" and shown["provisional"] is True
    assert shown["run_id"] == recorded["run_id"]
    assert hashed == []
    gate = env.svc.tsr_gate_state(env.docs[TSR_ID])
    assert gate["passed"] is False and gate["basis_state"] == "stale" and hashed
    view = env.svc.describe_test_document(env.docs[TS_ID])
    assert view["basis_valid"] is False and view["basis_verdict"]["state"] == "stale"


# ── the earlier implementation: approval queues the run, the run opens and fills the report ─────────

CASE_TC1_AUTOMATED = CASE_TC1.replace(
    "- check_points: 권한 검사 / 응답 코드\n",
    "- check_points: 권한 검사 / 응답 코드\n- automation_ref: tests/test_x.py::test_tc_1\n",
)


def _approve_ts(env, monkeypatch, tmp_path):
    """The real TS approval (pipeline) over the env store; capture/probe forbidden."""
    from flowgate.delivery.verify.runs import basis
    from flowgate.flow.workflow.decision import rework as workflow_rework_service
    from flowgate.flow.workflow.pipeline import service as pipeline
    root = tmp_path / "worktree"
    (root / "tests").mkdir(parents=True, exist_ok=True)
    (root / "tests" / "test_x.py").write_text("def test_tc_1():\n    assert True\n")
    monkeypatch.setattr(basis, "source_root", lambda _doc: root)
    from flowgate.ai.source import source_fingerprint
    monkeypatch.setattr(source_fingerprint, "copy_measured",
                        lambda *a, **k: pytest.fail("approval must not copy"))
    monkeypatch.setattr(source_fingerprint, "measure",
                        lambda *a, **k: pytest.fail("approval must not measure"))
    monkeypatch.setattr(pipeline, "_require_document_body_for_approval", lambda *a: None)
    monkeypatch.setattr(pipeline, "_require_workflow_head_for_approval", lambda *a, **k: None)
    monkeypatch.setattr(pipeline, "log_state_changed", lambda **kw: None)
    monkeypatch.setattr(pipeline, "get_store", lambda: env.store)
    monkeypatch.setattr(workflow_rework_service, "clear_return_point_if_complete", lambda *a: None)
    env.docs[TS_ID]["doc_review_status"] = "pending_review"
    started = time.monotonic()
    result = _REAL_TRANSITION(doc_id=TS_ID, action="approve", actor_user_id="usr_admin",
                              user_permissions={"document.approve"})
    return result, time.monotonic() - started


def _pass_worker(env, monkeypatch, tmp_path):
    from flowgate.ai.invoke import spec_execution as execution
    from flowgate.delivery.verify.runs import basis
    current = _basis_for_test()
    monkeypatch.setattr(basis, "resolve", lambda doc, cases, **kw: current)
    calls = _measured(env, monkeypatch, current, tmp_path)
    monkeypatch.setattr(execution.ExistingRunnerAdapter, "run_pytest",
                        lambda nodeid, root, scratch, active: (
                            "pass", "<testsuite><testcase name='test_tc_1'/></testsuite>", 0, ""))
    return calls


def test_0684_approval_queues_the_run_and_opens_a_running_report_without_measuring(
        env, monkeypatch, tmp_path):
    _automated_spec(env)
    stale = _basis_for_test("c")
    env.docs[TS_ID]["meta"] = json.dumps({"test_basis": stale})
    result, elapsed = _approve_ts(env, monkeypatch, tmp_path)
    assert result["doc_review_status"] == "approved"
    assert elapsed < 5.0  # nothing source-sized happens in the approval
    admitted = result["spec_execution"]
    assert admitted["tsr_doc_id"] == TSR_ID and admitted["selected_case_ids"] == ["TC-001"]
    run = env.db_test_runs.get_run(admitted["run_id"])
    assert run["status"] == "running" and run["picked_at"] is None  # queued for the worker
    meta = json.loads(run["result_meta"])
    assert (meta["run_kind"], meta["admission"], meta["phase"]) == (
        "spec_execution", "approval", "queued")
    assert meta["basis_id"] is None and run["tsr_doc_id"] == TSR_ID
    # No zero-result initialization run: the queued run is the only record.
    runs = env.db_test_runs.list_by_doc(TS_ID)
    assert [r["run_id"] for r in runs] == [run["run_id"]]
    # The earlier Basis is set aside, never judged again.
    stored_meta = json.loads(env.docs[TS_ID]["meta"])
    assert "test_basis" not in stored_meta
    assert stored_meta["superseded_test_basis"]["basis_id"] == stale["basis_id"]
    # The report exists at once, says "running", and has no verdict.
    assert env.docs[TSR_ID]["target_id"] == TS_ID
    assert env.docs[TSR_ID]["doc_review_status"] != "approved"
    text = (tmp_path / "0011-TSR_document.md").read_text(encoding="utf-8")
    assert "시험 대기/실행 중" in text and "대기 (PENDING)" in text
    assert "**NOT_RUN**" not in text and "종합 판정(서버 계산" not in text
    # A running report cannot pass the gate; the view shows the live run and its PENDING Cases.
    gate = env.svc.tsr_gate_state(env.docs[TSR_ID])
    assert gate["passed"] is False and gate.get("execution_active") is True
    view = env.svc.describe_test_document(env.docs[TS_ID])
    assert view["active_run"]["phase"] == "queued"
    assert view["active_run"]["admission"] == "approval"
    assert view["pending_case_ids"] == ["TC-001"]
    tsr_view = env.svc.describe_test_document(env.docs[TSR_ID])
    assert tsr_view["report"]["run_id"] == run["run_id"]
    assert tsr_view["pending_case_ids"] == ["TC-001"]


def test_0684_approval_refuses_while_a_run_is_in_progress(env, monkeypatch, tmp_path):
    from flowgate.flow.workflow.pipeline import service as pipeline
    _automated_spec(env)
    busy = env.db_test_runs.insert_run(doc_id=TS_ID, revision_no=2, triggered_via="ui",
                                       runner_id="u", cases=[], contract_version=2,
                                       result_meta="{}")
    with pytest.raises(pipeline.TransitionError, match=busy["run_id"]):
        _approve_ts(env, monkeypatch, tmp_path)
    assert env.docs[TS_ID]["doc_review_status"] == "pending_review"
    assert TSR_ID not in env.docs


def test_0684_approved_run_executes_fills_the_report_and_pass_resumes_the_chain(
        env, monkeypatch, tmp_path):
    from flowgate.ai.invoke import spec_execution as execution
    env.contents[TS_ID] = _spec_doc(CASE_TC1_AUTOMATED + CASE_TC3)
    phases = []
    finished_cases = []
    real_broadcast = env.svc._broadcast

    def broadcast(event_type, doc, payload):
        if event_type == "test_run_phase":
            phases.append(payload["phase"])
        if event_type == "test_case_finished":
            finished_cases.append((payload["case_no"], payload["result"]))
        return real_broadcast(event_type, doc, payload)
    monkeypatch.setattr(env.svc, "_broadcast", broadcast)
    result, _ = _approve_ts(env, monkeypatch, tmp_path)
    run_id = result["spec_execution"]["run_id"]
    # The unmanned chain reaches the TSR head and hands itself to the approval's run.
    _chain(env, target_seq=14, next_incomplete=12)
    _bind_tsr_slot(env)
    chain = {"api_base_url": "http://h:8089/flowgate/api/v1", "locale": "ko"}
    attached = execution.admit(TS_ID, case_id=None, runner_id="usr_admin", locale="ko",
                               triggered_via="token", chain_context=chain)
    assert attached["attached"] is True and attached["run_id"] == run_id
    assert len(env.db_test_runs.list_by_doc(TS_ID)) == 1  # no second run
    measured = _pass_worker(env, monkeypatch, tmp_path)
    env.svc.execute_run(env.db_test_runs.pick_next_running())
    assert measured == [run_id]  # the run measured its own source
    execution_run = env.db_test_runs.get_run(run_id)
    assert execution_run["status"] == "passed"
    assert json.loads(execution_run["result_meta"])["phase"] == "finished"
    assert phases == ["preparing", "executing", "finalizing"]
    assert finished_cases == [("TC-001", "PASS")]
    recorded = env.db_test_runs.latest_by_doc(TS_ID)
    assert recorded["overall"] == "PASS" and recorded["triggered_via"] == "token"
    assert json.loads(recorded["result_meta"])["chain"] == chain
    text = (tmp_path / "0011-TSR_document.md").read_text(encoding="utf-8")
    assert "**PASS**" in text and "PENDING" not in text
    assert env.docs[TSR_ID]["doc_review_status"] == "approved"  # chain auto-approve, gate PASS
    assert env.resumes and env.resumes[-1]["api_base_url"] == chain["api_base_url"]


def test_0684_chain_arriving_after_a_pass_continues_at_once(env, monkeypatch, tmp_path):
    from flowgate.ai.invoke import spec_execution as execution
    env.contents[TS_ID] = _spec_doc(CASE_TC1_AUTOMATED + CASE_TC3)
    result, _ = _approve_ts(env, monkeypatch, tmp_path)
    _pass_worker(env, monkeypatch, tmp_path)
    env.svc.execute_run(env.db_test_runs.pick_next_running())
    # No chain token existed when the run passed: the report waits for its approver.
    assert env.docs[TSR_ID]["doc_review_status"] != "approved"
    assert env.svc.tsr_gate_state(env.docs[TSR_ID])["passed"] is True
    _chain(env, target_seq=14, next_incomplete=12)
    _bind_tsr_slot(env)
    attached = execution.admit(TS_ID, case_id=None, runner_id="usr_admin", locale="ko",
                               triggered_via="token",
                               chain_context={"api_base_url": "http://h/api/v1", "locale": "ko"})
    assert attached["finished"] is True and attached["tsr_doc_id"] == TSR_ID
    out = env.svc.continue_attached_chain(env.docs[TS_ID], TSR_ID, api_base_url="http://h/api/v1")
    assert env.docs[TSR_ID]["doc_review_status"] == "approved"
    assert out["action"] == "resumed" and env.resumes[-1]["api_base_url"] == "http://h/api/v1"
    assert len([r for r in env.db_test_runs.list_by_doc(TS_ID)
                if json.loads(r["result_meta"] or "{}").get("run_kind") == "spec_execution"]) == 1


def test_0684_cancelled_queued_run_settles_its_report(env, monkeypatch, tmp_path):
    _automated_spec(env)
    result, _ = _approve_ts(env, monkeypatch, tmp_path)
    assert env.svc.request_cancel(result["spec_execution"]["run_id"])["status"] == "cancelled"
    text = (tmp_path / "0011-TSR_document.md").read_text(encoding="utf-8")
    assert "취소됨" in text and "PENDING" not in text
    assert env.svc.tsr_gate_state(env.docs[TSR_ID])["passed"] is False


def test_0684_ts_without_automated_cases_opens_its_report_on_the_first_result(
        env, monkeypatch, tmp_path):
    result, _ = _approve_ts(env, monkeypatch, tmp_path)
    assert result["spec_execution"] is None
    assert env.db_test_runs.list_by_doc(TS_ID) == []
    assert TSR_ID not in env.docs
    _submit(env, [{"case_id": "TC-002", "status": "PASS"}])
    assert env.docs[TSR_ID]["target_id"] == TS_ID


def test_0684_legacy_initialization_run_is_no_result_and_no_attempt(env, monkeypatch):
    from flowgate.delivery.verify.runs import basis
    current = _basis_for_test()
    monkeypatch.setattr(basis, "resolve", lambda doc, cases, **kw: current)
    rows = spec.map_results(spec.parse_spec(SPEC)["cases"], [])["cases"]
    legacy = env.db_test_runs.insert_spec_run(
        doc_id=TS_ID, revision_no=2, triggered_via="ui", runner_id="system", rows=rows,
        status="failed", overall="NOT_RUN",
        result_meta=json.dumps({"run_kind": "initialization", "basis_id": current["basis_id"]}),
        case_passed=0, case_failed=0, error="spec_required_not_run", locale="ko",
        case_meta=[spec.case_row_to_meta(row) for row in rows])
    assert env.db_test_runs.latest_spec_result(TS_ID, 2, current["basis_id"]) is None
    assert env.db_test_runs.latest_spec_run(TS_ID) is None
    env.docs[TSR_ID] = {"doc_id": TSR_ID, "type_code": "TSR", "target_id": TS_ID,
                        "doc_review_status": "pending_review"}
    gate = env.svc.tsr_gate_state(env.docs[TSR_ID])
    assert gate["passed"] is False and gate["overall"] == "NOT_RUN"
    _submit(env, [{"case_id": "TC-001", "status": "PASS"}, {"case_id": "TC-002", "status": "PASS"}])
    gate = env.svc.tsr_gate_state(env.docs[TSR_ID])
    assert gate["passed"] is True and gate["run_id"] != legacy["run_id"]


def test_0684_server_opened_tsr_head_is_not_a_worker_draft(monkeypatch):
    from flowgate.flow.workflow.decision import service as decision
    docs = {TS_ID: {"doc_id": TS_ID, "type_code": "TS", "doc_review_status": "approved"}}
    monkeypatch.setattr(decision.db_wfseq, "get_predecessor_result_doc_id", lambda s, h: TS_ID)
    monkeypatch.setattr(decision.db_documents, "get_by_id", lambda d: docs.get(d))
    from flowgate.delivery.verify.runs import service as runner
    contract = {"v": 2}
    monkeypatch.setattr(runner, "ts_contract_version", lambda d: contract["v"])
    head = {"id": 5, "type": "TSR"}
    assert decision._server_opened_tsr_head(1, head) is True
    contract["v"] = 1  # a legacy executable TS: its TSR is still a pending result
    assert decision._server_opened_tsr_head(1, head) is False
    contract["v"] = 2
    docs[TS_ID]["doc_review_status"] = "pending_review"
    assert decision._server_opened_tsr_head(1, head) is False
    docs[TS_ID]["doc_review_status"] = "approved"
    assert decision._server_opened_tsr_head(1, {"id": 5, "type": "TR"}) is False


CASE_TC4_AUTOMATED = (
    "### TC-004: 관리자의 수정 허용\n"
    "- category: normal\n"
    "- requirement: AC-04\n"
    "- execution_mode: automated\n"
    "- required: true\n"
    "- procedure: 관리자로 수정 요청을 보낸다\n"
    "- expected: HTTP 200\n"
    "- check_points: 권한 검사\n"
    "- automation_ref: tests/test_x.py::test_tc_4\n\n"
)


def _report_line(text, case_id):
    return next(line for line in text.splitlines() if line.startswith(f"| {case_id} |"))


def test_0684_a_finished_case_updates_the_report_before_the_next_case_runs(
        env, monkeypatch, tmp_path):
    from flowgate.ai.invoke import spec_execution as execution
    env.contents[TS_ID] = _spec_doc(CASE_TC1_AUTOMATED + CASE_TC4_AUTOMATED + CASE_TC3)
    result, _ = _approve_ts(env, monkeypatch, tmp_path)
    run_id = result["spec_execution"]["run_id"]
    assert result["spec_execution"]["selected_case_ids"] == ["TC-001", "TC-004"]
    _pass_worker(env, monkeypatch, tmp_path)
    paused = {}

    def run_pytest(nodeid, root, scratch, active):
        if nodeid.endswith("::test_tc_4"):
            # Paused between the two Cases: TC-001 has finished, TC-004 has not.
            paused["report"] = (tmp_path / "0011-TSR_document.md").read_text(encoding="utf-8")
            paused["ts_view"] = env.svc.describe_test_document(env.docs[TS_ID])
            paused["tsr_view"] = env.svc.describe_test_document(env.docs[TSR_ID])
            paused["gate"] = env.svc.tsr_gate_state(env.docs[TSR_ID])
            return "pass", "<testsuite><testcase name='test_tc_4'/></testsuite>", 0, ""
        return "pass", "<testsuite><testcase name='test_tc_1'/></testsuite>", 0, ""
    monkeypatch.setattr(execution.ExistingRunnerAdapter, "run_pytest", run_pytest)
    env.svc.execute_run(env.db_test_runs.pick_next_running())
    report = paused["report"]
    assert "시험 실행 중" in report and "1/2" in report
    assert "PASS (이번 run 결과)" in _report_line(report, "TC-001")
    assert "대기 (PENDING)" in _report_line(report, "TC-004")
    assert "종합 판정(서버 계산" not in report  # still no verdict while Cases run
    ts_view = paused["ts_view"]
    assert ts_view["active_run"]["run_id"] == run_id
    assert ts_view["pending_case_ids"] == ["TC-004"]
    live = {case["case_no"]: case.get("case_status") for case in ts_view["active_run"]["cases"]}
    assert live == {"TC-001": "PASS", "TC-004": None}
    tsr_view = paused["tsr_view"]
    assert tsr_view["report"]["run_id"] == run_id
    assert {case["case_no"]: case.get("case_status") for case in tsr_view["report"]["cases"]} == {
        "TC-001": "PASS", "TC-004": None}
    assert tsr_view["pending_case_ids"] == ["TC-004"]
    assert paused["gate"]["passed"] is False and paused["gate"]["execution_active"] is True
    # The finished run records its result record and the report becomes the result body.
    text = (tmp_path / "0011-TSR_document.md").read_text(encoding="utf-8")
    assert "**PASS**" in text and "PENDING" not in text and "이번 run 결과" not in text
    assert env.db_test_runs.latest_spec_run(TS_ID, 2)["overall"] == "PASS"


def test_0684_partial_rerun_report_keeps_the_earlier_record_of_unselected_cases(
        env, monkeypatch, tmp_path):
    from flowgate.ai.invoke import spec_execution as execution
    _automated_spec(env)
    monkeypatch.setattr(env.svc, "_emit_started", lambda *a, **k: None)
    _seed_server_result(env, monkeypatch, [{"case_id": "TC-001", "status": "PASS"},
                                           {"case_id": "TC-002", "status": "PASS"}])
    previous = env.db_test_runs.latest_spec_run(TS_ID, 2)

    assert previous["overall"] == "PASS"
    admitted = execution.admit(TS_ID, case_id="TC-001", runner_id="u", locale="ko")
    # The queued execution run is not a result record: the earlier record stays the latest.
    assert env.db_test_runs.latest_spec_run(TS_ID, 2)["run_id"] == previous["run_id"]
    assert env.db_test_runs.latest_spec_run(TS_ID)["run_id"] == previous["run_id"]
    assert env.db_test_runs.get_run(admitted["run_id"])["tsr_doc_id"] == TSR_ID
    text = (tmp_path / "0011-TSR_document.md").read_text(encoding="utf-8")
    assert "시험 대기/실행 중" in text
    assert "대기 (PENDING)" in _report_line(text, "TC-001")
    assert "PASS (이전 기록 유지)" in _report_line(text, "TC-002")
    assert "결과 없음" in _report_line(text, "TC-003")


def test_0684_t2_restart_removes_the_run_copy_and_settles_the_report(env, monkeypatch, tmp_path):
    # a run copy a server restart left behind is removed at startup.
    from flowgate.ai.invoke import spec_execution as execution
    _automated_spec(env)
    monkeypatch.setattr(env.svc, "_emit_started", lambda *a, **k: None)
    monkeypatch.setattr(env.svc, "_scratch_dir", lambda doc, run_id: tmp_path / "runs" / run_id)
    admitted = execution.admit(TS_ID, case_id="TC-001", runner_id="u", locale="ko")
    left = tmp_path / "runs" / admitted["run_id"] / "source" / "server"
    left.mkdir(parents=True)
    (left / "app.py").write_text("VALUE = 1\n")
    started = []
    monkeypatch.setattr(env.svc, "get_worker",
                        lambda: type("W", (), {"start": lambda self: started.append(1)})())
    env.svc.startup()
    assert not (tmp_path / "runs" / admitted["run_id"]).exists()
    run = env.db_test_runs.get_run(admitted["run_id"])
    assert run["status"] == "failed" and run["error"] == "orphaned_by_restart"
    assert "PENDING" not in (tmp_path / "0011-TSR_document.md").read_text(encoding="utf-8")
    assert started == [1]


# r2: structured edits preserve the current server document's suffix.
@pytest.mark.parametrize("source_locale", ["ko", "en", "ja"])
@pytest.mark.parametrize("save_locale", [None, "ko", "en", "ja"])
def test_structured_editor_preserves_trailing_sections(env, monkeypatch, source_locale, save_locale):
    from flowgate.workspace.document.core import routes as router
    cases = spec.parse_spec(SPEC)["cases"]
    suffix = "## Notes / 후속 절\n\nKeep  two spaces · 記録\n\n### Detail\n- custom: untouched\n\n## Evidence\n```text\n  exact indentation\n```"
    current = spec.render_spec_document(cases, title="Original", frontmatter_block="---\nproject: flowgate\ntype: TS\ncustom: kept\n---", locale=source_locale, intro="Original intro.")
    env.contents[TS_ID] = current + "\n" + suffix + "\n"
    saved = {}
    monkeypatch.setattr(router.document_service, "get_document", lambda doc_id: env.docs.get(doc_id))
    monkeypatch.setattr(router, "update_document_content", lambda doc_id, body, user, request=None:
                        saved.update(content=body.content) or {"ok": True})
    # A late prose change is read at save time. Deleting a case must not delete that prose.
    latest_suffix = suffix.replace("untouched", "changed after the editor opened")
    env.contents[TS_ID] = env.contents[TS_ID].replace(suffix, latest_suffix)
    body = router.TestSpecSaveBody(cases=cases[:2], title="Original", locale=save_locale)
    router.save_test_spec(TS_ID, body, current_user={"user_id": "usr_admin"})
    expected_locale = save_locale or source_locale
    expected_heading = dict(zip(("ko", "en", "ja"), spec.SPEC_SECTION_NAMES))[expected_locale]
    assert f"## {expected_heading}\n" in saved["content"]
    assert spec.spec_trailing_body(saved["content"]) == latest_suffix
    assert saved["content"].rstrip().endswith(latest_suffix)
    assert spec.spec_intro(saved["content"]) == "Original intro."
    assert "custom: kept" in saved["content"] and "# Original" in saved["content"]
    assert spec.parse_spec(saved["content"])["cases"] == _saved(cases[:2])
    assert spec.parse_spec(saved["content"])["errors"] == []
    before = dict(saved)
    with pytest.raises(HTTPException) as exc:
        router.save_test_spec(TS_ID, router.TestSpecSaveBody(cases=[{**cases[0], "category": "invalid"}]), current_user={"user_id": "usr_admin"})
    assert exc.value.status_code == 422 and saved == before
    assert env.contents[TS_ID].rstrip().endswith(latest_suffix)


def test_structured_editor_without_suffix_keeps_exact_legacy_output_and_intro_once():
    cases = spec.parse_spec(SPEC)["cases"]
    expected = spec.render_spec_document(cases, title="t", intro="intro")
    assert spec.render_spec_document(cases, title="t", intro="intro", trailing_body="") == expected
    assert spec.spec_trailing_body(SPEC) == ""
    brief_only = "---\ntest_contract_version: 2\n---\n# Brief\n\nIntroduction\n\n## Extra instructions\nKeep me.\n"
    assert spec.spec_trailing_body(brief_only) == ""
    result = spec.render_spec_document(cases, title="Brief", intro=spec.spec_intro(brief_only), trailing_body=spec.spec_trailing_body(brief_only))
    assert result.count("## Extra instructions") == 1 and result.count("Keep me.") == 1


def test_structured_editor_suffix_retains_meaningful_trailing_spaces():
    cases = spec.parse_spec(SPEC)["cases"]
    suffix = "## Notes\nA Markdown line break  "
    source = SPEC + "\n" + suffix + "\n"
    assert spec.spec_trailing_body(source) == suffix
    output = spec.render_spec_document(cases, title="t", trailing_body=spec.spec_trailing_body(source))
    assert output.endswith(suffix + "\n")


@pytest.mark.parametrize("review", ["draft", "pending_review", "revised", "rejected"])
def test_0094_results_do_not_require_instruction_approval(env, review):
    env.docs[TS_ID]["doc_review_status"] = review
    response = env.svc.record_spec_results(doc_id=TS_ID, runner_id="u", triggered_via="ui",
        results=[{"case_id": "TC-001", "status": "PASS"}])
    assert response
    assert not any(t.get("action") == "approve" and t.get("doc_id") == TS_ID for t in env.transitions)


@pytest.mark.parametrize("legacy_run", [False, True])
def test_approved_report_without_spec_results_keeps_historical_exemption(env, legacy_run):
    if legacy_run:
        env.db_test_runs.insert_run(doc_id=TS_ID, revision_no=2, cases=[], runner_id="u", triggered_via="ui", contract_version=1)
    report = {"target_id": TS_ID, "doc_review_status": "approved"}
    assert env.svc.tsr_gate_state(report) == {"applies": False, "passed": True}
    report["doc_review_status"] = "pending_review"
    state = env.svc.tsr_gate_state(report)
    assert state["applies"] and not state["passed"]
    assert state["reason"] == "case_results_missing"


@pytest.mark.parametrize("user, expected", [
    ({"display_name": "김검수", "username": "kim"}, "김검수"),
    ({"username": "kim"}, "kim"), (None, None),
])
def test_0081_human_result_name_saved_and_legacy_uuid_read(env, monkeypatch, user, expected):
    from flowgate.account.identity.repository import users
    uid = "4d96c7c2-c0be-4f4e-8594-bd65d2a8fa39"
    monkeypatch.setattr(users, "get_by_id", lambda value: user if value == uid else None)
    recorded = env.svc.record_spec_results(
        doc_id=TS_ID, runner_id=uid, triggered_via="ui",
        results=[{"case_id": "TC-002", "result": "pass",
                  "result_by": {"kind": "ai", "name": "forged"}}])
    stored = next(row for row in env.db_test_runs.list_cases(recorded["run"]["run_id"])
                  if row["case_no"] == "TC-002")
    actor = json.loads(stored["case_meta"])["result_by"]
    assert actor == {"kind": "human", "id": uid, "name": expected, "at": actor["at"]}
    assert actor["at"]
    legacy = spec.stored_case_to_row({"case_no": "TC-002", "case_status": "PASS",
        "case_meta": json.dumps({"result_by": {"kind": "human", "name": uid, "at": "old"}})})
    assert legacy["result_by"] == {"kind": "human", "id": uid, "name": expected, "at": "old"}


@pytest.mark.parametrize("exists,git", [(True, True), (False, True), (False, False)])
def test_0081_missing_worktree_is_prepared_unless_git_is_off(env, monkeypatch, tmp_path, exists, git):
    from flowgate.ai.invoke import spec_execution as execution
    from flowgate.delivery.report.self_check import service as self_check
    root = tmp_path / "worktree"
    if exists:
        root.mkdir()
    monkeypatch.setattr(self_check.git_service, "effective_src_root_ex",
                        lambda *args: (str(root), "worktree"))
    monkeypatch.setattr(execution, "_git_enabled", lambda project_id: git)
    warmed, prepared = [], []
    monkeypatch.setattr(execution, "_warm_worktree", lambda doc: warmed.append(doc["doc_id"]))
    monkeypatch.setattr(execution, "_prepare_worktree", lambda doc, run_id: prepared.append(run_id))
    env.contents[TS_ID] = SPEC.replace("- check_points: 권한 검사 / 응답 코드\n",
        "- check_points: 권한 검사 / 응답 코드\n- run_command: python -V\n")
    view = env.svc.describe_test_document(env.docs[TS_ID])
    assert view["run_available"] is git
    assert view["run_block_reason"] == (None if git else "git_integration_disabled")
    assert view["worktree_ready"] is exists
    assert warmed == ([] if exists or not git else [TS_ID])
    if not git:
        monkeypatch.setattr(execution, "_insert_run", lambda *a, **kw: pytest.fail("run inserted"))
        with pytest.raises(HTTPException) as error:
            execution.admit(TS_ID, case_id="TC-001", runner_id="u", locale="ko")
        assert error.value.status_code == 409
        assert error.value.detail["error"] == "git_integration_disabled"
        return
    result = execution.admit(TS_ID, case_id="TC-001", runner_id="u", locale="ko")
    assert result["selected_case_ids"] == ["TC-001"]
    assert result["phase"] == ("queued" if exists else "preparing_worktree")
    for _ in range(50):
        if exists or prepared:
            break
        time.sleep(0.01)
    assert prepared == ([] if exists else [result["run_id"]])


def test_0081_attempt_tree_does_not_fall_back_to_group(env, monkeypatch, tmp_path):
    from flowgate.ai.invoke import spec_execution as execution
    from flowgate.flow.graph.ports import graph_source_hooks
    from flowgate.delivery.report.self_check import service as self_check
    token = {"token_id": "worker"}
    def missing(*a, **kw):
        raise graph_source_hooks.GraphSourceError("graph_worktree_unavailable")
    monkeypatch.setattr(graph_source_hooks, "attempt_scope", missing)
    monkeypatch.setattr(self_check.git_service, "effective_src_root_ex",
                        lambda *a: pytest.fail("attempt fell back to group"))
    assert execution.run_availability(env.docs[TS_ID], token) == {
        "run_available": False, "run_block_reason": "managed_worktree_missing"}


def test_0094_optional_results_keep_failure_evidence_without_blocking():
    from flowgate.delivery.verify.runs import spec
    result = spec.compute_overall([{"case_id": "TC-1", "required": False, "status": "FAIL"}])
    assert result["overall"] == "PASS" and result["gate_passed"]
    assert result["counts"]["fail"] == 1
    assert spec.compute_overall([])["overall"] == "NOT_RUN"


@pytest.mark.parametrize("review", ["draft", "pending_review", "revised", "rejected"])
def test_0094_run_before_approval_and_later_approval_keeps_report(env, monkeypatch, tmp_path, review):
    from flowgate.ai.invoke import spec_execution as execution
    env.contents[TS_ID] = _spec_doc(CASE_TC1_AUTOMATED).replace("- required: true", "- required: false")
    env.docs[TS_ID]["doc_review_status"] = review
    _pass_worker(env, monkeypatch, tmp_path)
    admitted = execution.admit(TS_ID, case_id=None, runner_id="u", locale="ko")
    env.svc.execute_run(env.db_test_runs.get_run(admitted["run_id"]))
    result = env.db_test_runs.latest_by_doc(TS_ID)
    assert result["overall"] == "PASS"
    assert env.svc.describe_test_document(env.docs[TS_ID])["latest_result"]["run_id"] == result["run_id"]
    approval, _ = _approve_ts(env, monkeypatch, tmp_path)
    assert approval.get("spec_execution") is None
    assert env.db_test_runs.get_running_by_doc(TS_ID) is None
    assert env.db_test_runs.latest_by_doc(TS_ID)["run_id"] == result["run_id"]
