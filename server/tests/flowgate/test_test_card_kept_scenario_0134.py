"""F134 (테스트카드+플로우 오류): what was left after the test server check of 686e853.

* An approved scenario is the card's whatever attempts came before it: a scenario first written by an attempt that
  ended (a reopening, a Stop) and written again and approved by a later attempt that was replaced to run a rejected
  report's test again was still judged "left behind by an ended attempt" — the next attempt wrote it again and its
  review stopped the card (F3-2). The latest registration wins.
* A TEST card's approved scenario is taken as it is by a new attempt: no review of it is opened again.
* A card open in its instruction stage whose instruction review ended without passing shows its intervention, and one
  whose instruction is approved is opened again by the explicit command (it stopped with nothing to show and nothing a
  command moved).
* A report's reviewer reads the evidence files the report lists and the run that wrote it: the review token of a
  report was refused its scenario's evidence and the report's document read told no run, so the same report was
  rejected on every run (F7-2).

The F3-2 path on the real DB and routes is ``test_an_approved_scenario_of_a_reopened_card_is_kept_by_every_rerun``
(the harness of ``test_test_card_rerun_flow_0134``).
"""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from flowgate.flow.card.settings.stages import assignment as sa
from flowgate.flow.graph.engine.nodes import approval as node_approval
from flowgate.flow.graph.projection import run_documents

from test_test_card_rerun_flow_0134 import (  # noqa: F401 — fixtures used by name
    A, B, FA, SPEC, STAGE_ASSIGNMENTS, WORK_RUN, X, _ai_writes_instruction, _attempts, _idle, _of, _review_end,
    _review_status, _run_ended, _sql, ai_writes_result, command, db_path, decided, document_writes, env, flow,
    node_run, one, record_starts, roles, start, starts, wired,
)


# ── the latest registration wins ─────────────────────────────────────────────

def _events(monkeypatch, rows):
    """``workflow_events`` as ``[(event id, token, doc)]``."""
    def fetch_all(sql, params):
        token = params[1].split('"token_id":"')[1].split('"')[0]
        return [{"id": i, "metadata": json.dumps({"token_id": t, "doc_id": d})} for i, t, d in rows if t == token]

    monkeypatch.setattr(run_documents, "get_store", lambda: SimpleNamespace(_fetch_all=fetch_all))


def test_a_document_a_kept_attempt_registered_after_the_ended_one_is_taken_over(monkeypatch):
    _events(monkeypatch, [(1, "ended", "d_ts"), (2, "ended", "d_tsr"), (3, "kept", "d_ts")])
    assert run_documents.taken_over_documents("f", ["ended"], ["kept"]) == {"d_ts"}


def test_a_document_the_ended_attempt_wrote_last_stays_its_leftover(monkeypatch):
    _events(monkeypatch, [(1, "kept", "d_ts"), (2, "ended", "d_ts")])
    assert run_documents.taken_over_documents("f", ["ended"], ["kept"]) == set()
    assert run_documents.taken_over_documents("f", ["ended"], []) == set()


@pytest.mark.parametrize("kept, left", [(["kept"], {"d_tsr"}), ([], {"d_ts", "d_tsr"})])
def test_both_readers_of_stale_documents_ask_the_one_rule(monkeypatch, kept, left):
    from flowgate.flow.graph.store import run_store

    _events(monkeypatch, [(1, "ended", "d_ts"), (2, "ended", "d_tsr"), (3, "kept", "d_ts")])
    monkeypatch.setattr(run_store, "kept_token_ids", lambda run_id, node_key: kept)
    assert run_documents.without_taken_over("f", "r", "gn_t", ["ended"], {"d_ts", "d_tsr"}) == left
    assert run_documents.without_taken_over("f", "r", "gn_t", ["ended"], set()) == set()


def test_the_kept_tokens_are_those_of_the_attempts_whose_documents_stay(monkeypatch):
    from flowgate.flow.graph.store import run_store

    seen = {}

    def read(sql, params):
        seen.update(sql=sql, params=list(params))
        return [{"token_id": "t1"}]

    monkeypatch.setattr(run_store, "_all", read)
    assert run_store.kept_token_ids("r", "gn_t") == ["t1"]
    assert seen["params"] == ["r", "gn_t", *run_store.KEPT_DOCUMENT_REASONS]
    assert " IN (?, ?, ?)" in seen["sql"] and "NOT IN" not in seen["sql"]


# ── an approved scenario is taken as it is ───────────────────────────────────

@pytest.mark.parametrize("kind, doc, approved", [
    (sa.fields.TEST, {"doc_review_status": "approved"}, True),
    (sa.fields.TEST, {"doc_review_status": "wf_done"}, True),
    (sa.fields.TEST, {"doc_review_status": "revised"}, False),
    (sa.fields.TEST, {"doc_review_status": "rejected"}, False),
    (sa.fields.TEST, None, False),
    (sa.fields.RUN, {"doc_review_status": "approved"}, False),     # any other card's instruction is reviewed as before
])
def test_only_a_test_card_s_approved_scenario_skips_its_review(monkeypatch, kind, doc, approved):
    monkeypatch.setattr(sa.run_steps, "document_row", lambda d: doc)
    assert sa.approved_scenario(kind, "d_ts") is approved
    assert sa.approved_scenario(kind, None) is False


def test_a_scenario_that_cannot_be_read_is_reviewed_as_before(monkeypatch):
    def broken(doc_id):
        raise RuntimeError("document not read")

    monkeypatch.setattr(sa.run_steps, "document_row", broken)
    assert sa.approved_scenario(sa.fields.TEST, "d_ts") is False


# ── a card that stopped in its instruction review ────────────────────────────

IR = {"stage": sa.INSTRUCTION_REVIEW, "stage_state": sa.DONE, "actor": sa.AI, "author": sa.AI, "attempt_id": "att_1",
      "seq": 1, "verdict": sa.NOT_PASSED + "retry_exhausted", "basis_doc_id": "d_ts"}
OPEN = {"node_key": "gn_t", "status": "open", "stage": sa.INSTRUCTION, "instruction_doc_id": "d_ts",
        "result_doc_id": None, "run_id": "r"}
APPROVED_TS = {"doc_id": "d_ts", "type_code": "TS", "doc_review_status": "approved"}


@pytest.mark.parametrize("a, row, doc, stopped", [
    (IR, OPEN, APPROVED_TS, True),                                            # F3-2 as it stopped
    ({**IR, "stage_state": sa.FAILED, "verdict": None}, OPEN, APPROVED_TS, True),
    ({**IR, "stage_state": sa.ACTIVE, "verdict": None}, OPEN, APPROVED_TS, False),      # its review works
    ({**IR, "verdict": sa.PASSED}, OPEN, APPROVED_TS, False),
    ({**IR, "verdict": sa.ISSUES}, OPEN, APPROVED_TS, False),                 # a person's rework wait
    (IR, OPEN, {**APPROVED_TS, "doc_review_status": "revised"}, False),       # its review is requested again
    (IR, OPEN, None, False),
    (IR, {**OPEN, "status": "review"}, APPROVED_TS, False),
    (IR, {**OPEN, "result_doc_id": "d_tsr"}, APPROVED_TS, False),
    (IR, {**OPEN, "instruction_doc_id": None}, APPROVED_TS, False),
    ({**IR, "stage": sa.INSTRUCTION}, OPEN, APPROVED_TS, False),
])
def test_an_instruction_review_that_ended_over_an_approved_instruction_is_stopped(monkeypatch, a, row, doc, stopped):
    monkeypatch.setattr(sa.run_steps, "document_row", lambda d: doc)
    assert sa.approved_instruction_stopped(row, a) is stopped


def _command(monkeypatch, a, doc):
    monkeypatch.setattr(sa, "role_card", lambda n: True)
    monkeypatch.setattr(sa, "enabled", lambda: True)
    monkeypatch.setattr(sa.run_steps, "held_nodes", lambda f: set())
    monkeypatch.setattr(sa.run_reads, "active_attempt_id", lambda *args: "att_1")
    monkeypatch.setattr(sa, "current_stage_assignment", lambda *args: a)
    monkeypatch.setattr(sa.run_steps, "document_row", lambda d: doc)
    monkeypatch.setattr(sa, "scenario_has_cases", lambda d: True)
    node = {"node_key": "gn_t", "node_type": "document", "doc_type": "TS"}
    ctx = SimpleNamespace(node_rows={"gn_t": node}, flow_id="f", run_id="r")
    return sa.needs_dispatch(ctx, dict(OPEN))


def test_the_command_opens_the_stopped_card_again_keeping_its_documents(monkeypatch):
    from flowgate.flow.graph.engine.nodes import dispatch
    from flowgate.flow.graph.store import run_store

    assert _command(monkeypatch, IR, APPROVED_TS) == sa.REOPEN_KEPT
    assert sa.REOPEN_KEPT in dispatch.REOPEN_VERDICTS
    assert run_store.APPROVED_INSTRUCTION_REASON in run_store.KEPT_DOCUMENT_REASONS
    # a review of an instruction that is not approved keeps its attempt: the command requests its next review
    assert _command(monkeypatch, IR, {**APPROVED_TS, "doc_review_status": "revised"}) == sa.NONE
    monkeypatch.setattr(sa.run_steps, "held_nodes", lambda f: {"gn_t"})
    ctx = SimpleNamespace(node_rows={"gn_t": {"node_key": "gn_t", "node_type": "document", "doc_type": "TS"}},
                          flow_id="f", run_id="r")
    assert sa.needs_dispatch(ctx, dict(OPEN)) == sa.NONE                       # a held card is never replaced


def _intervention(monkeypatch, *, reason="review_not_passed:retry_exhausted", working=False, waits=False,
                  kind="needs_intervention", row=None):
    ports = node_approval.card_settings_ports
    monkeypatch.setattr(ports, "ai_working", lambda flow_id, key, doc_id: working)
    monkeypatch.setattr(ports, "stage_waits", lambda flow_id, r: waits)
    monkeypatch.setattr(ports, "intervention", lambda flow_id, r: {"kind": kind, "reason": reason})
    monkeypatch.setattr(ports, "action_required", lambda flow_id, r: None)
    return node_approval.intervention("f", row or dict(OPEN), "document")


def test_a_card_stopped_in_its_instruction_review_shows_its_intervention(monkeypatch):
    assert _intervention(monkeypatch) == {"kind": "needs_intervention", "reason": "review_not_passed:retry_exhausted"}
    assert _intervention(monkeypatch, reason="run_not_clean:failed")["kind"] == "needs_intervention"


def test_a_card_something_still_moves_shows_no_intervention(monkeypatch):
    assert _intervention(monkeypatch, working=True) is None                    # its review or its writer works
    assert _intervention(monkeypatch, waits=True) is None                      # a person is asked to write
    assert _intervention(monkeypatch, waits=None) is None                      # a pre-feature attempt: as before
    assert _intervention(monkeypatch, reason="completion_missing") is None     # nothing recorded for it
    assert _intervention(monkeypatch, reason=None) is None
    assert _intervention(monkeypatch, row={**OPEN, "stage": "result"}) is None
    assert _intervention(monkeypatch, row={**OPEN, "instruction_doc_id": None}) is None
    assert node_approval.intervention("f", dict(OPEN), "gate") is None


def test_an_instruction_system_error_is_still_told_first(monkeypatch):
    found = _intervention(monkeypatch, kind="system_error", reason="review_not_started")
    assert found == {"kind": "system_error", "reason": "review_not_started"}


# ── the F3-2 path on the real DB ─────────────────────────────────────────────

def _reject_report(env, monkeypatch, starts, key, attempt_id, report, work_run, review_run):
    """The report's review rejects it and ends not passed: the card waits in review."""
    from flowgate.workspace.document.repository import documents as db_documents

    record_starts(monkeypatch, starts)
    _run_ended(work_run, provider_id=X)
    [rr] = [a for a in _of(env, key, attempt_id, "result_review") if a["stage_state"] == "active"]
    db_documents.update(report, {"doc_review_status": "rejected"})
    _review_end(env, rr, "awaiting_author_revision", run_id=review_run)
    assert node_run(env, key)["status"] == "review"


def _rewrites_scenario(env, attempt_id, run_id, key, ts):
    """The attempt wrote the scenario again with its own edit token (the inbox edit's record: the token's consume)."""
    from flowgate.flow.graph.canvas.flow_guard import with_flow_guard
    from flowgate.flow.graph.store import run_store
    from flowgate.flow.workflow.repository import workflow_events

    token = "tok_rewrite_" + attempt_id

    def seed():
        run_store.get_store()._execute(
            "INSERT INTO graph_run_token_map (token_id, run_id, node_key, mapped_at, attempt_id, stage) "
            "VALUES (?, ?, ?, ?, ?, ?)", [token, run_id, key, "now", attempt_id, "instruction"])
        workflow_events.create({"event_type": "token_issued", "project_id": "flowgate", "group_id": FA,
                                "actor_user_id": "u_kim",
                                "metadata": json.dumps({"token_id": token, "action_scope": "edit"})})
        workflow_events.create({"event_type": "token_consumed", "project_id": "flowgate", "group_id": FA,
                                "actor_user_id": "u_kim",
                                "metadata": json.dumps({"token_id": token, "doc_id": ts}, separators=(",", ":"))})

    with_flow_guard(FA, seed)


def test_an_approved_scenario_of_a_reopened_card_is_kept_by_every_rerun(env, decided, monkeypatch, starts):
    """F3-2: the scenario was first written by an attempt that ended for a reopening, written again and approved by
    the next attempt, whose report was rejected twice. Every 「실행」 runs the test again with that approved scenario:
    nobody writes it again and no review of it is opened."""
    from flowgate.flow.card.completion import run_records
    from flowgate.flow.card.settings.runtime import run_reads

    key = flow(env, "TS", extra_settings=(("review_count", 1), ("case_review_count", 0)))
    roles(key, A, X, B)
    run = start(env)
    ts = _ai_writes_instruction(env, monkeypatch, provider=A, body=SPEC)
    assert _review_status(ts) == "approved"
    [rjob] = env["jobs"]
    report = ai_writes_result(env, monkeypatch, key, rjob, typ="TSR")
    [first] = [a["attempt_id"] for a in _attempts(env, key)]
    _reject_report(env, monkeypatch, starts, key, first, report, WORK_RUN, "air_card_review")

    env["jobs"].clear()
    _idle(env)
    command(env, "full")                                             # 「실행」 1: the test runs again
    second = _attempts(env, key)[1]["attempt_id"]
    # as F3-2 was: the first attempt had ended for a reopening (its documents are leftovers), and the second attempt
    # wrote the scenario again with its own token before its approval
    _sql(env["db"], "UPDATE graph_node_attempts SET invalidated_reason = 'stage_reopen' WHERE attempt_id = ?", (first,))
    _rewrites_scenario(env, second, run["run_id"], key, ts)
    assert ts not in run_reads.invalidated_documents(FA, key)       # the live attempt's own document
    [job] = env["jobs"]
    report2 = ai_writes_result(env, monkeypatch, key, job, seq=82, typ="TSR", run_id="air_card_work_2")
    _reject_report(env, monkeypatch, starts, key, second, report2, "air_card_work_2", "air_card_review_2")

    env["jobs"].clear()
    _idle(env)
    command(env, "full")                                             # 「실행」 2: the path that stopped F3-2
    attempts = _attempts(env, key)
    assert [(a["status"], a["invalidated_reason"]) for a in attempts] == [
        ("invalidated", "stage_reopen"), ("invalidated", "report_rerun"), ("active", None)]
    third = attempts[2]["attempt_id"]
    assert ts not in run_reads.invalidated_documents(FA, key)       # the replaced attempt's approved scenario is kept
    assert ts not in run_records.stale_documents(FA, key)
    row = node_run(env, key)
    assert (row["status"], row["stage"], row["instruction_doc_id"], row["result_doc_id"]) == ("open", "result", ts, None)
    assert row["dispatch_error_code"] is None and _review_status(ts) == "approved"
    assert _of(env, key, third, "instruction") == []                 # no writer asked for the scenario
    assert _of(env, key, third, "instruction_review") == []          # and no review of the approved scenario
    [job] = env["jobs"]
    assert (job["stage"], job["result_doc_type"], job["provider_id"]) == ("result", "TSR", X)

    # the new run's report passes its review: the card completes
    report3 = ai_writes_result(env, monkeypatch, key, job, seq=83, typ="TSR", run_id="air_card_work_3")
    record_starts(monkeypatch, starts)
    _run_ended("air_card_work_3", provider_id=X)
    [rr3] = _of(env, key, third, "result_review")
    monkeypatch.setattr(run_reads, "submission_passed", lambda doc_id: True)
    _review_end(env, rr3, "review_passed", run_id="air_card_review_3")
    assert _review_status(report3) == "approved" and node_run(env, key)["status"] == "done"


# ── the report's reviewer reads its evidence and its run ─────────────────────

TS_DOC = {"doc_id": "f.0002-TS", "type_code": "TS", "group_id": "f", "project_id": "p"}
TSR_DOC = {"doc_id": "f.0003-TSR", "type_code": "TSR", "group_id": "f", "target_id": "f.0002-TS"}


def _evidence_routes(monkeypatch, auth):
    from flowgate.delivery.verify.runs import routes

    docs = {d["doc_id"]: d for d in (TS_DOC, TSR_DOC, {**TSR_DOC, "doc_id": "f.0009-TSR", "target_id": "f.0008-TS"})}
    monkeypatch.setattr(routes.db_docs, "get_by_id", lambda doc_id: docs.get(doc_id))
    monkeypatch.setattr(routes, "verify_bearer", lambda request: auth)
    monkeypatch.setattr(routes, "has_permission", lambda user, project, permission: True)
    return routes


@pytest.mark.parametrize("auth, reads", [
    ({"action_scope": "review", "doc_ref": "f.0003-TSR", "group_id": "f"}, True),       # the report's reviewer
    ({"action_scope": "review", "doc_ref": "f.0002-TS", "group_id": "f"}, True),        # the scenario's reviewer
    ({"action_scope": "review", "doc_ref": "f.0009-TSR", "group_id": "f"}, False),      # another scenario's report
    ({"action_scope": "review", "doc_ref": "f.0003-TSR", "group_id": "g"}, False),      # another Flow's token
    ({"action_scope": "review", "doc_ref": None, "group_id": "f"}, False),
    ({"action_scope": "new", "doc_ref": "f.0003-TSR", "group_id": "f"}, False),
])
def test_the_reviewer_of_a_report_reads_the_evidence_of_its_scenario(monkeypatch, auth, reads):
    from fastapi import HTTPException

    routes = _evidence_routes(monkeypatch, {"issued_to": "u", **auth})
    assert routes._review_reads_evidence(auth, TS_DOC) is reads
    if reads:
        assert routes._evidence_auth("f.0002-TS", None)[0]["doc_id"] == "f.0002-TS"
    else:
        with pytest.raises(HTTPException) as denied:
            routes._evidence_auth("f.0002-TS", None)
        assert denied.value.status_code == 403
    with pytest.raises(HTTPException) as denied:                       # a reviewer never writes evidence
        routes._evidence_auth("f.0002-TS", None, True)
    assert denied.value.status_code == 403


def test_a_report_is_read_with_the_runs_that_wrote_it(monkeypatch):
    """The report's document read told ``test_run: null``: the run named in its body could not be checked."""
    from flowgate.delivery.verify.runs import service as runs

    wrote = [{"run_id": "trun_2", "doc_id": "f.0002-TS", "tsr_doc_id": "f.0003-TSR"},
             {"run_id": "trun_1", "doc_id": "f.0002-TS", "tsr_doc_id": "f.0003-TSR"}]
    monkeypatch.setattr(runs.db_test_runs, "list_by_doc", lambda doc_id: wrote if doc_id == "f.0002-TS" else [])
    monkeypatch.setattr(runs.db_test_runs, "list_by_tsr_doc", lambda doc_id: wrote if doc_id == "f.0003-TSR" else [])
    monkeypatch.setattr(runs, "shape_run", lambda row, include_cases=False: {"run_id": row["run_id"],
                                                                             "cases": include_cases})
    latest, history = runs.load_test_run_embed("f.0003-TSR")
    assert latest == {"run_id": "trun_2", "cases": True}
    assert [r["run_id"] for r in history] == ["trun_2", "trun_1"]
    assert runs.load_test_run_embed("f.0002-TS")[0]["run_id"] == "trun_2"           # a scenario's read is unchanged
    assert runs.load_test_run_embed("f.0001-R") == (None, [])


def test_the_runs_of_a_report_are_read_by_its_id(monkeypatch):
    from flowgate.delivery.verify.repository import ts_runs

    seen = {}

    def fetch_all(sql, params):
        seen.update(sql=sql, params=list(params))
        return [{"run_id": "trun_2"}]

    monkeypatch.setattr(ts_runs, "get_store", lambda: SimpleNamespace(_fetch_all=fetch_all))
    assert ts_runs.list_by_tsr_doc("f.0003-TSR") == [{"run_id": "trun_2"}]
    assert seen["params"] == ["f.0003-TSR"] and "tsr_doc_id = ?" in seen["sql"] and "DESC" in seen["sql"]


def _report(evidence, locale="ko"):
    from flowgate.delivery.verify.runs import spec

    rows = [{"case_id": "TC-001", "title": "t", "required": True, "execution_mode": "auto", "expected": "e",
             "actual": "a", "status": "PASS", "evidence": evidence}]
    return spec.render_report_markdown(doc=TS_DOC, run={"run_id": "trun_2", "revision_no": 3}, rows=rows,
                                       summary={"overall": "PASS"}, unmapped=[], conflicts=[], title="T",
                                       locale=locale)


@pytest.mark.parametrize("locale", ["ko", "en", "ja"])
def test_the_report_says_where_its_evidence_files_open(locale):
    text = _report([{"kind": "file", "value": "fg-attachment:KEY1", "label": "TC-001-attempt-1-output.txt"}], locale)
    assert "documents/f.0002-TS/test-spec/evidence" in text and "/<key>/download" in text
    assert "fg-attachment:KEY1" in text
    assert text.index("test-spec/evidence") < text.index("fg-attachment:KEY1")     # told before the files


def test_a_report_with_no_evidence_file_says_nothing_of_them():
    assert "test-spec/evidence" not in _report([])
    assert "test-spec/evidence" not in _report([{"kind": "text", "value": "seen on screen", "label": None}])
