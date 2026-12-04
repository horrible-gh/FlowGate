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


# ── the report lists the evidence of the result it shows ─────────────────────

def _file(key, attempt=1, at=None):
    return {"key": key, "display_name": key + ".txt", "uploaded_at": at,
            "test_evidence": {"case_id": "TC-001", "kind": "output", "attempt": attempt}}


def _case(status="PASS", **meta):
    return {"kind": "case", "case_no": "TC-001", "case_status": status, "case_meta": json.dumps(meta)}


def _listed(monkeypatch, files, stored=None, runs=(), cases=None):
    from flowgate.delivery.verify.runs import evidence

    monkeypatch.setattr(test_run_service, "_read_doc_content_or_empty", lambda d: SPEC)
    monkeypatch.setattr(evidence, "tagged", lambda d: files)
    monkeypatch.setattr(card_changes.test_runs, "list_by_doc", lambda doc_id: list(runs))
    monkeypatch.setattr(card_changes.test_runs, "list_cases", lambda run_id: (cases or {}).get(run_id, []))
    [row] = card_changes.current_rows({"doc_id": "d_ts", "group_id": "f"}, {"run_id": "run_9"},
                                      stored or _stored(result_origin="payload", carried_from_run_id=None))
    return [item["value"] for item in row["evidence"]]


RUN_9 = {"run_id": "run_9", "created_at": "2026-12-03T22:17:00+09:00", "finished_at": "2026-12-03T22:17:00+09:00"}
RUN_4 = {"run_id": "run_4", "created_at": "2026-12-03T22:07:00+09:00", "finished_at": "2026-12-03T22:07:00+09:00"}
RUN_2 = {"run_id": "run_2", "created_at": "2026-12-03T21:40:00+09:00", "finished_at": "2026-12-03T21:40:00+09:00"}
OLD, NEW = _file("OLD", at="2026-12-03T13:05:00Z"), _file("NEW", at="2026-12-03T13:15:00Z")    # 22:05 / 22:15 JST


def test_a_file_the_record_already_holds_is_listed_once(monkeypatch):
    """The same file was listed twice: the record's own link, and the tagged attachment again."""
    held = [{"kind": "file", "value": "fg-attachment:K1", "label": "K1.txt"}, {"kind": "text", "value": "seen"}]
    stored = _stored(result_origin="payload", carried_from_run_id=None, evidence=held)
    assert _listed(monkeypatch, [_file("K1"), _file("K2")], stored) == ["fg-attachment:K1", "seen", "fg-attachment:K2"]


def test_only_the_latest_attempt_of_a_case_is_listed(monkeypatch):
    assert _listed(monkeypatch, [_file("A1", 1), _file("A2", 2), _file("B2", 2)]) == [
        "fg-attachment:A2", "fg-attachment:B2"]


def test_a_test_run_again_lists_its_own_files_not_those_of_the_run_before(monkeypatch):
    """A card that runs its test again records a new result in the same attempt: the report listed both runs' files
    and its reviewer could not tell which set was the run's."""
    runs, cases = [RUN_9, RUN_4], {"run_4": [_case(result_origin="payload")]}
    assert _listed(monkeypatch, [OLD, NEW], runs=runs, cases=cases) == ["fg-attachment:NEW"]


def test_a_carried_result_keeps_the_files_of_the_run_it_was_recorded_in(monkeypatch):
    runs = [RUN_9, RUN_4, RUN_2]
    cases = {"run_4": [_case(result_origin="payload")], "run_2": [_case(result_origin="payload")]}
    stored = _stored(result_origin="carried", carried_from_run_id="run_4")
    before = _file("FIRST", at="2026-12-03T12:30:00Z")                                        # 21:30 JST, before run_2
    assert _listed(monkeypatch, [before, OLD, NEW], stored, runs, cases) == ["fg-attachment:OLD", "fg-attachment:NEW"]


@pytest.mark.parametrize("runs, cases", [
    ([RUN_9], {}),                                                             # no earlier record
    ([RUN_9, RUN_4], {"run_4": [_case("NOT_RUN", result_origin="missing")]}),  # never recorded before
    ([RUN_9, RUN_4], {"run_4": [_case(result_origin="carried", carried_from_run_id="run_2")]}),
    ([RUN_9, {**RUN_4, "result_meta": json.dumps({"run_kind": "spec_execution"})}],
     {"run_4": [_case(result_origin="payload")]}),                             # an execution is no result record
])
def test_with_no_earlier_record_every_file_of_the_attempt_is_listed(monkeypatch, runs, cases):
    assert _listed(monkeypatch, [OLD, NEW], runs=runs, cases=cases) == ["fg-attachment:OLD", "fg-attachment:NEW"]


def test_a_boundary_that_cannot_be_judged_hides_nothing(monkeypatch):
    runs, cases = [RUN_9, RUN_4], {"run_4": [_case(result_origin="payload")]}
    assert _listed(monkeypatch, [OLD, _file("OLDER", at="2026-12-03T13:00:00Z")], runs=runs, cases=cases) == [
        "fg-attachment:OLD", "fg-attachment:OLDER"]                            # none is newer: all stay
    assert _listed(monkeypatch, [_file("X"), NEW], runs=runs, cases=cases) == [
        "fg-attachment:X", "fg-attachment:NEW"]                                # an unknown upload time stays

    def broken(doc_id):
        raise RuntimeError("runs not read")

    monkeypatch.setattr(card_changes.test_runs, "list_by_doc", broken)
    assert card_changes.current_files({"doc_id": "d_ts"}, {"run_id": "run_9"}, {"case_id": "TC-001"},
                                      [OLD, NEW]) == [OLD, NEW]


@pytest.mark.parametrize("locale", ["ko", "en", "ja"])
def test_the_report_tells_the_evidence_address_from_the_api_base(locale):
    """The reviewer called the path as written (no API base) and got 404."""
    rows = [{"case_id": "TC-001", "title": "t", "required": True, "execution_mode": "manual", "expected": "e",
             "actual": "a", "status": "PASS", "evidence": [{"kind": "file", "value": "fg-attachment:K1", "label": "K1"}]}]
    text = spec.render_report_markdown(doc={"doc_id": "f.0002-TS"}, run={"run_id": "run_9", "revision_no": 1},
                                       rows=rows, summary={"overall": "PASS"}, unmapped=[], conflicts=[], title="T",
                                       locale=locale)
    assert ">/documents/f.0002-TS/test-spec/evidence`" in text and "`.../api/v1`" in text and "404" in text
    assert "`GET <" in text and "/<key>/download" in text


# the records and uploads of the test server check of 8bb99c7 (qa0134order F3-2, TC-001), JST / UTC
def _run(run_id, at):
    return {"run_id": run_id, "created_at": f"2026-12-03T{at}+09:00", "finished_at": f"2026-12-03T{at}+09:00"}


def _set(mark, at):
    return [_file(f"{kind}{mark}", at=f"2026-12-03T{at}Z") for kind in ("input", "log", "output")]


def test_a_run_that_records_twice_lists_its_own_files(monkeypatch):
    """A card AI recorded its result twice (22:19:51 without file links, 22:19:59 with them) after uploading at
    22:19:44: the first of the two was taken as the boundary, no file was after it, and every earlier run's files
    were listed again -- the reviewer sent the report back for it."""
    first, again = _set("", "13:07:42"), _set("-2", "13:19:44")
    runs = [_run("run_9", "22:19:59"), _run("run_8", "22:19:51"), _run("run_7", "22:16:09"), _run("run_6", "22:07:48"),
            _run("run_5", "17:43:14")]
    cases = {run["run_id"]: [_case(result_origin="payload")] for run in runs}
    held = [{"kind": "file", "value": "fg-attachment:" + item["key"]} for item in reversed(again)]
    stored = _stored(result_origin="payload", carried_from_run_id=None, evidence=held)
    assert _listed(monkeypatch, [*first, *again], stored, runs, cases) == [
        "fg-attachment:output-2", "fg-attachment:log-2", "fg-attachment:input-2"]
    # the same run between its two records (no link yet): its own files, not those of the run before
    assert _listed(monkeypatch, [*first, *again], runs=[{**runs[1], "run_id": "run_9"}, *runs[2:]], cases=cases) == [
        "fg-attachment:input-2", "fg-attachment:log-2", "fg-attachment:output-2"]


def test_a_run_that_uploads_nothing_lists_the_newest_set_only(monkeypatch):
    """22:16:09: the test ran again and recorded without uploading. The record before it (22:07:48) has no file after
    it and is no boundary; the one before that (17:43:14) is."""
    oldest, first = _set("-0", "08:00:00"), _set("", "13:07:42")
    runs = [_run("run_9", "22:16:09"), _run("run_6", "22:07:48"), _run("run_5", "17:43:14")]
    cases = {run["run_id"]: [_case(result_origin="payload")] for run in runs}
    assert _listed(monkeypatch, [*oldest, *first], runs=runs, cases=cases) == [
        "fg-attachment:input", "fg-attachment:log", "fg-attachment:output"]


# the card's work executions (graph_attempt_runs.created_at, UTC) of the test server check of 404983f8
def _started(monkeypatch, *at):
    starts = sorted((card_changes._at(f"2026-12-0{value}Z") for value in at), reverse=True)
    monkeypatch.setattr(card_changes, "_work_starts", lambda doc: starts)


def test_a_new_run_that_uploads_nothing_lists_no_file_of_the_run_before(monkeypatch):
    """F3-2, 12-04 08:00:13: the report was rejected, the test ran again and recorded without uploading. Its own
    record had no file after it, nor had the two of the evening before (22:19:59, 22:19:51), so the walk reached
    22:16:09 and listed yesterday's "(2)" set as the run's newest -- the reviewer found yesterday's working directory
    in it and sent the report back."""
    first, again = _set("", "13:07:42"), _set("-2", "13:19:44")
    today = {"run_id": "run_9", "created_at": "2026-12-04T08:00:13+09:00", "finished_at": "2026-12-04T08:00:13+09:00"}
    runs = [today, _run("run_8", "22:19:59"), _run("run_7", "22:19:51"), _run("run_6", "22:16:09")]
    cases = {run["run_id"]: [_case(result_origin="payload")] for run in runs}
    _started(monkeypatch, "3T13:04:49", "3T13:17:30", "3T22:59:55")            # 22:04, 22:17 and 07:59:55 JST
    assert _listed(monkeypatch, [*first, *again], runs=runs, cases=cases) == []
    # one file alone is not the run's either, and a file whose upload time is not known stays
    assert _listed(monkeypatch, [again[0]], runs=runs, cases=cases) == []
    assert _listed(monkeypatch, [*again, _file("X")], runs=runs, cases=cases) == ["fg-attachment:X"]
    # what the record itself links is the record's, whenever it was uploaded
    held = [{"kind": "file", "value": "fg-attachment:" + again[2]["key"]}]
    stored = _stored(result_origin="payload", carried_from_run_id=None, evidence=held)
    assert _listed(monkeypatch, [*first, *again], stored, runs, cases) == ["fg-attachment:output-2"]


def test_a_new_run_lists_the_files_it_uploaded(monkeypatch):
    """F7-2: the run uploaded two files; the four of the run before are not listed beside them."""
    before = [_file(f"old{n}", at="2026-12-03T13:19:44Z") for n in range(4)]
    mine = [_file("in", at="2026-12-03T23:00:05Z"), _file("out", at="2026-12-03T23:00:06Z")]
    today = {"run_id": "run_9", "created_at": "2026-12-04T08:00:13+09:00", "finished_at": "2026-12-04T08:00:13+09:00"}
    runs = [today, _run("run_8", "22:19:59")]
    cases = {run["run_id"]: [_case(result_origin="payload")] for run in runs}
    _started(monkeypatch, "3T13:17:30", "3T22:59:55")
    assert _listed(monkeypatch, [*before, *mine], runs=runs, cases=cases) == ["fg-attachment:in", "fg-attachment:out"]


def test_the_run_start_is_the_one_of_the_record_shown(monkeypatch):
    """The report is rebuilt on an upload while the next run is already working: the record it still shows is the
    earlier run's, and that run's start tells its files -- not the start of the run now working."""
    first, again = _set("", "13:07:42"), _set("-2", "13:19:44")
    runs = [_run("run_9", "22:19:59"), _run("run_6", "22:16:09")]
    cases = {run["run_id"]: [_case(result_origin="payload")] for run in runs}
    _started(monkeypatch, "3T13:04:49", "3T13:17:30", "3T22:59:55")
    assert _listed(monkeypatch, [*first, *again], runs=runs, cases=cases) == [
        "fg-attachment:input-2", "fg-attachment:log-2", "fg-attachment:output-2"]
    # a carried result is told by the start of the run it was recorded in
    stored = _stored(result_origin="carried", carried_from_run_id="run_6")
    assert _listed(monkeypatch, [*first, *again], stored, [_run("run_9", "22:19:59"), _run("run_6", "22:16:09")],
                   cases) == ["fg-attachment:input", "fg-attachment:log", "fg-attachment:output",
                              "fg-attachment:input-2", "fg-attachment:log-2", "fg-attachment:output-2"]


def test_run_starts_that_cannot_be_read_hide_nothing(monkeypatch):
    def broken(doc_id, flow_id=None):
        raise RuntimeError("cards not read")

    from flowgate.flow.card.identity import document_cards
    monkeypatch.setattr(document_cards, "document_card", broken)
    assert card_changes._work_starts({"doc_id": "d_ts", "group_id": "f"}) == []
    monkeypatch.setattr(document_cards, "document_card", lambda doc_id, flow_id=None: None)    # a TS outside a card
    assert card_changes._work_starts({"doc_id": "d_ts", "group_id": "f"}) == []
    monkeypatch.setattr(card_changes, "_work_starts", lambda doc: [])
    runs, cases = [RUN_9, RUN_4], {"run_4": [_case(result_origin="payload")]}
    assert _listed(monkeypatch, [OLD, NEW], runs=runs, cases=cases) == ["fg-attachment:NEW"]


def test_a_file_the_record_links_under_another_kind_is_listed_once_by_its_name(monkeypatch):
    """F7-2: ``tc001_exit_code.txt`` was listed twice -- the record's ``[log]`` link by its key alone, and the tagged
    file again as ``[file]`` with its name."""
    from flowgate.delivery.verify.runs import evidence

    monkeypatch.setattr(test_run_service, "_read_doc_content_or_empty", lambda d: SPEC)
    monkeypatch.setattr(evidence, "tagged", lambda d: [_file("K1"), _file("K2")])
    monkeypatch.setattr(card_changes, "_work_starts", lambda doc: [])
    monkeypatch.setattr(card_changes.test_runs, "list_by_doc", lambda doc_id: [])
    held = [{"kind": "log", "value": "fg-attachment:K1"}, {"kind": "log", "value": "K2"},
            {"kind": "log", "value": "exit 0"}, {"kind": "text", "value": "exit 0"}]
    [row] = card_changes.current_rows({"doc_id": "d_ts", "group_id": "f"}, {"run_id": "run_9"},
                                      _stored(result_origin="payload", carried_from_run_id=None, evidence=held))
    assert [(item["kind"], item["value"], item.get("label")) for item in row["evidence"]] == [
        ("log", "fg-attachment:K1", "K1.txt"), ("log", "fg-attachment:K2", "K2.txt"),
        ("log", "exit 0", None), ("text", "exit 0", None)]


@pytest.mark.parametrize("locale, name, phrase", [
    ("ko", "F3-2(잠금 확인)의 시나리오", "은 F3-2(잠금 확인)의 시나리오의 시험 증거로"),
    ("ja", "F3-2(ロック確認)のシナリオ", "は F3-2(ロック確認)のシナリオの試験エビデンスとして")])
def test_the_evidence_sentence_joins_the_scenario_name_without_a_gap(locale, name, phrase):
    """The sentence read "...의 시나리오 의 시험 증거로": a space before the particle."""
    rows = [{"case_id": "TC-001", "title": "t", "required": True, "execution_mode": "manual", "expected": "e",
             "actual": "a", "status": "PASS", "evidence": [{"kind": "file", "value": "fg-attachment:K1", "label": "K1"}]}]
    text = spec.render_report_markdown(doc={"doc_id": "f.0002-TS"}, run={"run_id": "run_9", "revision_no": 1},
                                       rows=rows, summary={"overall": "PASS"}, unmapped=[], conflicts=[], title="T",
                                       locale=locale, ts_name=name)
    assert phrase in text


def test_a_file_the_record_holds_by_its_key_is_listed_by_its_name(monkeypatch):
    from flowgate.delivery.verify.runs import evidence

    monkeypatch.setattr(test_run_service, "_read_doc_content_or_empty", lambda d: SPEC)
    monkeypatch.setattr(evidence, "tagged", lambda d: [_file("K1")])
    held = [{"kind": "file", "value": "fg-attachment:K1"}, {"kind": "file", "value": "fg-attachment:GONE"}]
    [row] = card_changes.current_rows({"doc_id": "d_ts", "group_id": "f"}, {"run_id": "run_9"},
                                      _stored(result_origin="payload", carried_from_run_id=None, evidence=held))
    assert [(item["value"], item.get("label")) for item in row["evidence"]] == [
        ("fg-attachment:K1", "K1.txt"), ("fg-attachment:GONE", None)]


# ── the report names its scenario by its card ────────────────────────────────

@pytest.mark.parametrize("locale, name", [("ko", "F3-2(잠금 확인)의 시나리오"), ("en", "F3-2(Lock check)'s scenario"),
                                          ("ja", "F3-2(ロック確認)のシナリオ")])
def test_the_report_names_its_scenario_by_its_card(locale, name):
    """A reviewer sent the report back for naming its scenario ``TS <document number>``."""
    from flowgate.flow.card.identity import document_mentions

    rows = [{"case_id": "TC-001", "title": "t", "required": True, "execution_mode": "manual", "expected": "e",
             "actual": "a", "status": "PASS", "evidence": [{"kind": "file", "value": "fg-attachment:K1", "label": "K1"}]}]
    said = dict(doc={"doc_id": "f.0002-TS"}, run={"run_id": "run_9", "revision_no": 1}, title="T", locale=locale)
    text = spec.render_report_markdown(rows=rows, summary={"overall": "PASS"}, unmapped=[], conflicts=[],
                                       ts_name=name, **said)
    pending = spec.render_pending_report_markdown(cases=[], selected_case_ids=[], ts_name=name, **said)
    for body in (text, pending):
        assert name + " revision 1" in body and "f.0002-TS" not in document_mentions.prose(body)
    assert ">/documents/f.0002-TS/test-spec/evidence`" in text               # the address keeps the id
    # no numbered card holds it: named as before
    assert "TS f.0002-TS revision 1" in spec.render_pending_report_markdown(cases=[], selected_case_ids=[], **said)


def test_a_scenario_no_card_names_keeps_its_id(monkeypatch):
    from flowgate.flow.card.identity import document_cards

    doc = {"doc_id": "f.0002-TS", "group_id": "f"}
    monkeypatch.setattr(document_cards, "document_card", lambda doc_id, flow_id=None: None)
    assert card_changes.scenario_name(doc, "ko") is None
    monkeypatch.setattr(document_cards, "document_card",
                        lambda doc_id, flow_id=None: {"card_name": "F3-2(잠금 확인)", "slot": "scenario"})
    assert card_changes.scenario_name(doc, "ko").startswith("F3-2(잠금 확인)")

    def broken(doc_id, flow_id=None):
        raise RuntimeError("cards not read")

    monkeypatch.setattr(document_cards, "document_card", broken)
    assert card_changes.scenario_name(doc, "ko") is None


# ── a report rejection keeps the approved scenario, whoever wrote it ─────────

@pytest.mark.parametrize("reason, earlier, kept", [
    ("document_rejected:gtm_2", None, True),                               # the attempt this rejection ended wrote it
    ("approved_instruction", None, True),                                  # written by an attempt replaced since,
    ("report_rerun", None, True),                                          # whose documents stay the card's
    ("stage_reinterpret", None, True),
    ("document_rejected:gtm_1", {"disposition": "preserved"}, True),       # an earlier report rejection kept it
    ("document_rejected:gtm_1", {"disposition": "invalidated"}, False),
    ("document_rejected:gtm_1", None, False),
    ("stage_reopen", None, False),                                         # an ended attempt's leftover stays fenced
    ("user_stop", None, False),
    (None, None, False),
])
def test_a_preserved_scenario_is_kept_when_an_earlier_attempt_wrote_it(monkeypatch, reason, earlier, kept):
    """The first run after a report rejection wrote and reviewed the approved scenario again (two minutes, the badge
    said "writing the instruction"): the attempt the rejection ended had taken the scenario an earlier attempt wrote
    (replaced as ``approved_instruction``), and a scenario was kept only when the ended attempt itself wrote it."""
    from flowgate.flow.graph.store import run_store
    from flowgate.flow.graph.time_machine import rejection_store

    def fetch_one(sql, params):
        if "graph_node_attempts" in sql:
            return {"status": "invalidated", "invalidated_reason": reason}
        assert params == ["f", "gn_t", "document", "d_ts", "gtm_1"]
        return earlier

    monkeypatch.setattr(rejection_store, "document", lambda flow_id, key, doc_id: {"operation_id": "gtm_2"})
    monkeypatch.setattr(run_store, "registered_document_attempt", lambda group_id, doc_id: {"attempt_id": "att_w"})
    monkeypatch.setattr(rejection_store, "get_store", lambda: SimpleNamespace(_fetch_one=fetch_one))
    assert rejection_store.recoverable("f", "gn_t", {"doc_id": "d_ts"}) is kept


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


# ── a reviewer's evidence listing is the report's ────────────────────────────

def _evidence_listing(monkeypatch, review, latest=RUN_9):
    """The listing of TC-001 with yesterday's file (OLD) and the file of the shown result (NEW)."""
    from flowgate.delivery.verify.runs import evidence

    files = [{**item, "size": 1, "content_type": "text/plain"} for item in (OLD, NEW)]
    stored = {"run_9": _stored(result_origin="payload", carried_from_run_id=None),
              "run_4": [_case(result_origin="payload")]}
    monkeypatch.setattr(test_run_service, "_read_doc_content_or_empty", lambda d: SPEC)
    monkeypatch.setattr(test_run_service, "load_spec_ts", lambda doc_id: (None, spec.parse_spec(SPEC)))
    monkeypatch.setattr(evidence, "tagged", lambda d: files)
    monkeypatch.setattr(evidence, "attempt_for", lambda *a, **k: 1)
    monkeypatch.setattr(evidence, "pass_reason", lambda *a, **k: None)
    monkeypatch.setattr(card_changes, "_work_starts", lambda doc: [])
    monkeypatch.setattr(card_changes.test_runs, "latest_spec_run", lambda doc_id: latest)
    monkeypatch.setattr(card_changes.test_runs, "list_by_doc", lambda doc_id: [RUN_9, RUN_4])
    monkeypatch.setattr(card_changes.test_runs, "list_cases", lambda run_id: stored.get(run_id, []))
    return evidence.listing({"doc_id": "d_ts", "group_id": "f"}, review=review)


def test_a_reviewer_is_listed_the_files_of_the_report_and_earlier_runs_apart(monkeypatch):
    """F3-2: the run uploaded nothing, the listing gave yesterday's files as the newest, and the reviewer rejected the
    report for the working directory and durations it read in them."""
    listed = _evidence_listing(monkeypatch, review=True)
    assert [item["key"] for item in listed["attachments"]] == ["NEW"]
    assert [item["key"] for item in listed["earlier_attachments"]] == ["OLD"]
    assert listed["report_run_id"] == "run_9" and "run_9" in listed["note"] and "earlier_attachments" in listed["note"]
    assert listed["cases"]["TC-001"] == {"attempt": 1, "pass_reason": None}


def test_the_card_and_the_screen_keep_every_file_marked_by_the_report(monkeypatch):
    listed = _evidence_listing(monkeypatch, review=False)
    assert [(item["key"], item["in_report"]) for item in listed["attachments"]] == [("OLD", False), ("NEW", True)]
    assert "earlier_attachments" not in listed and "note" not in listed


@pytest.mark.parametrize("review", [True, False])
def test_a_scenario_with_no_recorded_result_lists_its_files_unmarked(monkeypatch, review):
    listed = _evidence_listing(monkeypatch, review=review, latest=None)
    assert [item["key"] for item in listed["attachments"]] == ["OLD", "NEW"]
    assert all("in_report" not in item for item in listed["attachments"])
    assert "earlier_attachments" not in listed and "report_run_id" not in listed


def test_a_report_projection_that_cannot_be_read_still_lists_the_files(monkeypatch):
    from flowgate.delivery.verify.runs import evidence

    def broken(doc_id):
        raise RuntimeError("runs not read")

    _evidence_listing(monkeypatch, review=True)
    monkeypatch.setattr(card_changes.test_runs, "latest_spec_run", broken)
    listed = evidence.listing({"doc_id": "d_ts", "group_id": "f"}, review=True)
    assert [item["key"] for item in listed["attachments"]] == ["OLD", "NEW"] and "earlier_attachments" not in listed


@pytest.mark.parametrize("locale", ["ko", "en", "ja"])
def test_the_report_tells_its_reviewer_which_files_are_its_evidence(locale):
    rows = [{"case_id": "TC-001", "title": "t", "required": True, "execution_mode": "manual", "expected": "e",
             "actual": "a", "status": "PASS", "evidence": [{"kind": "file", "value": "fg-attachment:K1", "label": "K1"}]}]
    text = spec.render_report_markdown(doc={"doc_id": "f.0002-TS"}, run={"run_id": "run_9", "revision_no": 1},
                                       rows=rows, summary={"overall": "PASS"}, unmapped=[], conflicts=[], title="T",
                                       locale=locale)
    assert "`in_report`" in text or "`in_report: false`" in text
    assert "`earlier_attachments`" in text


def test_the_report_heading_joins_the_revision_without_a_gap():
    """The heading read "...revision 9 의 Case ID별 결과": a space before the particle."""
    said = dict(doc={"doc_id": "f.0002-TS"}, run={"run_id": "run_9", "revision_no": 9}, title="T", locale="ko")
    text = spec.render_report_markdown(rows=[], summary={"overall": "PASS"}, unmapped=[], conflicts=[], **said)
    pending = spec.render_pending_report_markdown(cases=[], selected_case_ids=[], **said)
    for body in (text, pending):
        assert "revision 9의 Case ID별 결과" in body


def test_the_evidence_route_tells_a_review_token_from_the_card(monkeypatch):
    from flowgate.delivery.verify.runs import evidence, routes

    seen = []
    monkeypatch.setattr(evidence, "listing", lambda doc, case_id=None, kind=None, review=False: seen.append(review))
    for review in (True, False):
        monkeypatch.setattr(routes, "_evidence_auth", lambda ts_id, request, write=False: ({"doc_id": ts_id}, {}, review))
        routes.get_test_evidence("f.0002-TS", None)
    assert seen == [True, False]
