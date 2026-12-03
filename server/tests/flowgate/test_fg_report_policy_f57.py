"""flowgate.v02test.0057 F57-5 (policy layer ②: the report section check; 0001-R 3.1-3.3, 5.2 last line, done 5, 6, 10).

* a card work AI's report is checked against the run starter's report policy right before it is stored; a rejection
  is a 422 ``report_policy_rejected`` with the reason (nothing stored), the same AI rewrites and submits again;
* one result (the node's attempt) is rejected at most ``reject_limit()`` times (System > AI run, default 2); the next
  submission passes with the "방침 미충족" mark and no AI call;
* rejections are run events of the attempt (no card review round) and reach the run read as ``report_policy``;
* the section switched off or empty: nothing is checked, nothing is recorded;
* the checking AI is never the work AI: the section's own AI, else the card's question responder pick.

Real SQLite policy sections (every migration, the shared ``store`` fixture). Stand-ins: the one policy AI call and the
responder pick (allowed by the instruction), who submits (``target``: the token -> node mapping) and the run event
table (``run_steps.append_run_event`` / ``exhaustion.records``, kept in memory with the same filter).
"""
import json

import pytest

from flowgate.workspace.question import report_policy_check as rpc
from flowgate.workspace.question.repository import user_policy_sections as sections
from tests.flowgate.test_question_policy_0021 import store  # noqa: F401

TABLES = "- 표 위주로 쓴다\n- 짧게 쓴다"
PARAGRAPHS = ("# 레포트\n\n이번 작업에서는 정책 검사를 추가했습니다. 테스트를 돌렸고 모두 통과했습니다. "
              "바꾼 파일은 세 개이며 각각 설명하면 다음과 같습니다. 첫째 파일은 검사 모듈입니다.\n")
TABLE_REPORT = "# 레포트\n\n| 파일 | 내용 |\n|---|---|\n| check.py | 검사 추가 |\n"
FOUND = {"flow_id": "flowgate.m.0001", "project_id": "p1", "run_id": "run1", "node_key": "n5", "attempt_id": "att1",
         "doc_type": "TR", "doc_id": "flowgate.m.0001.0010-TR", "ai_run_id": "air1", "issued_to": "u1"}
BODY = {"action": "edit", "doc_id": FOUND["doc_id"], "content": PARAGRAPHS}


@pytest.fixture
def events(monkeypatch):
    """The run event table of the attempt, in memory: what ``append_run_event`` writes and ``exhaustion.records``
    reads (same run / cause / node_key / attempt_id filter)."""
    from flowgate.flow.card.settings.review import exhaustion
    from flowgate.flow.card.settings.runtime import flow_access, run_steps
    rows = []

    def append(run_id, cause, reason, extra, ctx=None):
        rows.append({"run_id": run_id, "cause": cause, "reason": reason, **extra})

    def records(run_id, node_key, attempt_id, cause):
        return [r for r in rows if r["run_id"] == run_id and r["cause"] == cause
                and r.get("node_key") == node_key and r.get("attempt_id") == attempt_id]

    monkeypatch.setattr(run_steps, "append_run_event", append)
    monkeypatch.setattr(exhaustion, "records", records)
    monkeypatch.setattr(flow_access, "with_flow_guard", lambda flow_id, body: body())
    return rows


@pytest.fixture
def ai(monkeypatch):
    """The policy AI: rejects a report with no table row, records every call."""
    state = {"calls": [], "failure": None, "reply": None}

    def complete(project_id, provider_id, text, user_id, timeout):
        state["calls"].append({"provider": provider_id, "prompt": text, "user": user_id})
        if state["failure"] == "raise":
            raise RuntimeError("transport down")
        if state["failure"]:
            return None, state["failure"]
        if state["reply"] is not None:
            return state["reply"], None
        report = json.loads(text[text.index("{\"user_report_policy\""):])["report"]
        if "|" in report:
            return json.dumps({"verdict": "pass", "reason": ""}), None
        return "```json\n" + json.dumps({"verdict": "reject", "reason": "방침 '표 위주로' 위반: 문단만 있음. 표로 다시 쓰십시오."},
                                        ensure_ascii=False) + "\n```", None

    monkeypatch.setattr(rpc, "complete", complete)
    monkeypatch.setattr(rpc, "responder", lambda project, flow, run, asker: ("B", "card_review_ai"))
    monkeypatch.setattr(rpc, "_provider_of", lambda ai_run_id: "A")
    monkeypatch.setattr(rpc, "target", lambda token, action, body: dict(FOUND) if token else None)
    return state


def submit(text, token=None, stored=True):
    """One submission through the check; ``stored``: the inbox handler then stored it (the "방침 미충족" mark of a
    submission let through at the cap is written only then, as ``inbox`` does on a 2xx)."""
    body = {**BODY, "content": text}
    refused, unmet = rpc.check(token or {"token_id": "t1"}, "edit", body, lambda: body["content"])
    assert refused is None or unmet is None
    if unmet is not None and stored:
        rpc.record_unmet(unmet)
    return refused


# ── done criterion 5: "표 위주로" + paragraphs -> rejected -> rewritten ─────────────────────────────────

def test_paragraph_report_is_rejected_then_the_table_rewrite_passes(store, events, ai):
    sections.save("u1", "report", body=TABLES)
    refused = submit(PARAGRAPHS)
    assert refused["http_status"] == 422 and refused["error_code"] == rpc.REJECTED
    assert "표 위주로" in refused["policy_reason"]
    assert refused["policy_rejections"] == 1 and refused["policy_rejections_left"] == 1
    assert refused["next_action"] == "rewrite_report_and_resubmit"
    # the user's policy and the report are in the one prompt, on the responder (never the work AI "A")
    assert len(ai["calls"]) == 1 and ai["calls"][0]["provider"] == "B"
    # (the prompt carries them as one JSON data block, so a multi-line policy is read back from it, not as raw text)
    sent = ai["calls"][0]["prompt"]
    data = json.loads(sent[sent.index("{\"user_report_policy\""):])
    assert data["user_report_policy"] == TABLES and "정책 검사를 추가했습니다" in data["report"]
    assert submit(TABLE_REPORT) is None                     # the rewrite goes on to be stored and reviewed
    assert len(ai["calls"]) == 2
    rejected = [e for e in events if e["cause"] == rpc.REJECTED]
    assert len(rejected) == 1 and rejected[0]["rejection_no"] == 1 and rejected[0]["doc_id"] == FOUND["doc_id"]
    assert not [e for e in events if e["cause"] == rpc.UNMET]
    assert rpc.wire({"run_id": "run1", "node_key": "n5"}, "att1")["report_policy"] == {
        "rejections": 1, "unmet": False, "limit": 2,
        "reasons": [{"reason": rejected[0]["policy_reason"], "doc_id": FOUND["doc_id"], "seq": 1}]}


def test_two_rejections_then_the_third_passes_marked_unmet_without_a_call(store, events, ai):
    sections.save("u1", "report", body=TABLES)
    assert submit(PARAGRAPHS)["policy_rejections"] == 1
    second = submit(PARAGRAPHS)
    assert second["policy_rejections"] == 2 and second["policy_rejections_left"] == 0
    assert submit(PARAGRAPHS) is None                       # 3rd: passes, the card does not stop
    assert submit(PARAGRAPHS) is None                       # a later edit of the same result passes as well
    assert len(ai["calls"]) == 2                            # no call once the cap is reached
    unmet = [e for e in events if e["cause"] == rpc.UNMET]
    assert len(unmet) == 1 and unmet[0]["rejections"] == 2 and unmet[0]["limit"] == 2   # the mark is written once
    shown = rpc.wire({"run_id": "run1", "node_key": "n5"}, "att1")["report_policy"]
    assert shown["rejections"] == 2 and shown["unmet"] is True
    assert [r["seq"] for r in shown["reasons"]] == [1, 2]
    # another attempt of the node is another result: its count starts again
    assert rpc.wire({"run_id": "run1", "node_key": "n5"}, "att2")["report_policy"] is None


def test_overlapping_submissions_of_one_result_never_share_a_number_nor_pass_the_cap(store, events, ai, monkeypatch):
    """Two submissions of one attempt both read one rejection before their AI calls; the second rejection is decided
    inside the Flow guard from the latest count, so the later one finds the cap reached and goes on (unmet)."""
    sections.save("u1", "report", body=TABLES)
    assert submit(PARAGRAPHS)["policy_rejections"] == 1
    original, inner = rpc.complete, {}

    def complete(*args):
        if not inner:                                       # the other submission lands while this one waits
            inner["started"] = True
            inner["refused"] = submit(PARAGRAPHS)
        return original(*args)

    monkeypatch.setattr(rpc, "complete", complete)
    refused, unmet = rpc.check({"token_id": "t1"}, "edit", dict(BODY), lambda: PARAGRAPHS)
    assert inner["refused"]["policy_rejections"] == 2 and inner["refused"]["policy_rejections_left"] == 0
    assert refused is None and unmet["rejections"] == 2 and unmet["limit"] == 2
    assert [e["rejection_no"] for e in events if e["cause"] == rpc.REJECTED] == [1, 2]   # never 2 twice, never 3
    assert not [e for e in events if e["cause"] == rpc.UNMET]                          # not stored yet: no mark
    rpc.record_unmet(unmet)
    assert rpc.wire({"run_id": "run1", "node_key": "n5"}, "att1")["report_policy"]["unmet"] is True


def test_the_unmet_mark_is_written_only_for_a_stored_submission(store, events, ai):
    sections.save("u1", "report", body=TABLES)
    submit(PARAGRAPHS)
    submit(PARAGRAPHS)
    assert submit(PARAGRAPHS, stored=False) is None          # at the cap, but the store refused it (e.g. a conflict)
    assert not [e for e in events if e["cause"] == rpc.UNMET]
    assert rpc.wire({"run_id": "run1", "node_key": "n5"}, "att1")["report_policy"]["unmet"] is False
    assert submit(PARAGRAPHS) is None                        # the next one is stored: now the mark
    assert len([e for e in events if e["cause"] == rpc.UNMET]) == 1
    rpc.record_unmet(None)                                   # nothing pending: nothing happens


def test_the_cap_is_a_setting(store, events, ai, monkeypatch):
    sections.save("u1", "report", body=TABLES)
    monkeypatch.setenv(rpc.LIMIT_ENV, "1")
    assert rpc.reject_limit() == 1
    assert submit(PARAGRAPHS)["policy_reject_limit"] == 1
    assert submit(PARAGRAPHS) is None and len(ai["calls"]) == 1
    monkeypatch.setenv(rpc.LIMIT_ENV, "99")
    assert rpc.reject_limit() == rpc.LIMIT_RANGE[1]
    monkeypatch.setenv(rpc.LIMIT_ENV, "x")
    assert rpc.reject_limit() == rpc.DEFAULT_LIMIT


def test_the_cap_is_on_the_system_ai_run_screen(monkeypatch):
    from flowgate.account.settings.system import runtime_service, runtime_values
    monkeypatch.delenv(rpc.LIMIT_ENV, raising=False)
    spec = runtime_values.SPECS[rpc.LIMIT_KEY]
    assert (spec.kind, spec.default, spec.low, spec.high) == ("int", 2, 1, 10)
    monkeypatch.setattr(runtime_values, "stored_int", lambda key: 3 if key == rpc.LIMIT_KEY else None)
    assert rpc.reject_limit() == 3
    import inspect
    assert "\"policy_reject_limit\": report_policy_check.reject_limit()" in inspect.getsource(runtime_service._effective)


# ── done criterion 6: the section off / empty -> as today ─────────────────────────────────────────────

def test_section_switched_off_checks_nothing(store, events, ai):
    sections.save("u1", "report", body=TABLES, enabled=False)
    assert submit(PARAGRAPHS) is None
    assert ai["calls"] == [] and events == []


def test_empty_policy_checks_nothing(store, events, ai):
    sections.save("u1", "report", body="  \n")
    assert submit(PARAGRAPHS) is None
    assert ai["calls"] == [] and events == []


def test_only_the_report_section_counts(store, events, ai):
    sections.save("u1", "qa", body=TABLES)                  # a QA or test policy is not a report policy
    sections.save("u1", "test", body=TABLES)
    assert submit(PARAGRAPHS) is None and ai["calls"] == []


# ── the checking AI and failures ──────────────────────────────────────────────────────────────────────

def test_the_sections_own_ai_checks_unless_it_is_the_work_ai(store, events, ai):
    sections.save("u1", "report", body=TABLES, provider_id="C")
    submit(PARAGRAPHS)
    assert ai["calls"][-1]["provider"] == "C"
    sections.save("u1", "report", provider_id="A")          # the work AI itself: the responder pick instead
    submit(PARAGRAPHS)
    assert ai["calls"][-1]["provider"] == "B"


def test_no_independent_ai_checks_nothing(store, events, ai, monkeypatch):
    sections.save("u1", "report", body=TABLES)
    monkeypatch.setattr(rpc, "responder", lambda *a: (None, None))
    assert submit(PARAGRAPHS) is None and ai["calls"] == [] and events == []
    monkeypatch.setattr(rpc, "responder", lambda *a: ("A", "default"))   # never the work AI's own provider
    assert submit(PARAGRAPHS) is None and ai["calls"] == []


@pytest.mark.parametrize("failure", ["timeout", "provider_unavailable", "raise"])
def test_ai_failure_lets_the_report_through_unmarked(store, events, ai, failure):
    sections.save("u1", "report", body=TABLES)
    ai["failure"] = failure
    assert submit(PARAGRAPHS) is None and events == []


@pytest.mark.parametrize("reply", ["not json", json.dumps({"verdict": "maybe"}), json.dumps({"verdict": "reject", "reason": " "})])
def test_unreadable_or_reasonless_reply_passes(store, events, ai, reply):
    sections.save("u1", "report", body=TABLES)
    ai["reply"] = reply
    assert submit(PARAGRAPHS) is None and events == []


def test_parse_and_prompt():
    assert rpc.parse('noise {"verdict": "pass", "reason": "ok"} tail') == {"verdict": "pass", "reason": "ok"}
    assert rpc.parse(json.dumps({"verdict": "reject", "reason": "표가 없음"}, ensure_ascii=False)) == {
        "verdict": "reject", "reason": "표가 없음"}
    assert rpc.parse(json.dumps({"verdict": "reject", "reason": ""})) == {"verdict": "pass", "reason": ""}
    assert rpc.parse(None) is None and rpc.parse("{}") is None
    text = rpc.prompt(TABLES, "x" * (rpc.MAX_REPORT_CHARS + 50))
    data = json.loads(text[text.index("{\"user_report_policy\""):])
    assert data["user_report_policy"] == TABLES and len(data["report"]) == rpc.MAX_REPORT_CHARS


# ── who is checked ────────────────────────────────────────────────────────────────────────────────────

@pytest.fixture
def mapped(monkeypatch):
    """``target``'s reads: the token's node mapping, the submitted document's type, the run and its project."""
    from flowgate.flow.card.settings.runtime import run_reads
    from flowgate.flow.graph.store import run_store
    from flowgate.workspace.question import q as q_service
    state = {"mapping": {"run_id": "run1", "node_key": "n5", "stage": "result", "attempt_id": "att1"},
             "kind": "TR", "responder": False}
    monkeypatch.setattr(rpc, "_token_mapping", lambda token_id: state["mapping"])
    monkeypatch.setattr(rpc, "_doc_type", lambda action, body, token: (state["kind"], FOUND["doc_id"]))
    monkeypatch.setattr(run_store, "run_by_id", lambda run_id: {"run_id": run_id, "group_id": FOUND["flow_id"]})
    monkeypatch.setattr(run_reads, "project_of", lambda flow_id: "p1")
    monkeypatch.setattr(q_service, "is_question_responder_run", lambda run_id: state["responder"])
    return state


TOKEN = {"token_id": "t1", "ai_run_id": "air1", "action_scope": "edit", "issued_to": "u1"}


def test_target_is_a_card_work_ais_report(mapped):
    found = rpc.target(TOKEN, "edit", BODY)
    assert {k: found[k] for k in ("flow_id", "run_id", "node_key", "attempt_id", "doc_type", "issued_to")} == {
        "flow_id": FOUND["flow_id"], "run_id": "run1", "node_key": "n5", "attempt_id": "att1", "doc_type": "TR",
        "issued_to": "u1"}
    for kind in ("NR", "TR2", "TSR"):
        mapped["kind"] = kind
        assert rpc.target(TOKEN, "new", BODY) is not None


@pytest.mark.parametrize("case", ["person", "chat", "responder", "unmapped", "instruction", "not_report", "review"])
def test_everything_else_is_not_checked(mapped, case):
    token, action = dict(TOKEN), "edit"
    if case == "person":
        token["ai_run_id"] = None
    elif case == "chat":
        token["action_scope"] = "chat"
    elif case == "responder":
        mapped["responder"] = True
    elif case == "unmapped":
        mapped["mapping"] = None
    elif case == "instruction":
        mapped["mapping"]["stage"] = "instruction"
    elif case == "not_report":
        mapped["kind"] = "T"
    elif case == "review":
        action = "review"
    assert rpc.target(token, action, BODY) is None


def test_doc_type_of_new_and_edit(monkeypatch):
    from flowgate.workspace.document.repository import documents as db_documents
    assert rpc._doc_type("new", {"doc_type": "tr"}, {}) == ("TR", None)
    monkeypatch.setattr(db_documents, "get_by_id", lambda doc_id: {"doc_id": doc_id, "type_code": "TR"} if doc_id == "d1" else None)
    assert rpc._doc_type("edit", {"doc_id": "d1"}, {}) == ("TR", "d1")
    assert rpc._doc_type("edit", {}, {"doc_ref": "d1"}) == ("TR", "d1")
    assert rpc._doc_type("edit", {"doc_id": "zz"}, {}) == (None, None)


def test_check_never_raises(monkeypatch):
    monkeypatch.setattr(rpc, "target", lambda *a: (_ for _ in ()).throw(RuntimeError("db down")))
    assert rpc.check(TOKEN, "edit", BODY, lambda: PARAGRAPHS) == (None, None)
    monkeypatch.setattr(rpc, "_append", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("db down")))
    rpc.record_unmet({"flow_id": "f", "run_id": "r", "node_key": "n", "attempt_id": "a", "rejections": 2, "limit": 2})


# ── the inbox gate ────────────────────────────────────────────────────────────────────────────────────

def test_inbox_gate_refuses_with_422_before_the_write_session(monkeypatch):
    from flowgate.workspace.document.inbox import routes
    seen = {}

    def check(token, action, body, read_text):
        seen.update(action=action, text=read_text())
        return rpc.refusal("표 위주로 쓰십시오", 1, 2), None

    monkeypatch.setattr(rpc, "check", check)
    response = routes._report_policy_gate(TOKEN, dict(BODY))
    assert response.status_code == 422
    payload = json.loads(response.body)
    assert payload["ok"] is False and payload["error_code"] == rpc.REJECTED and payload["policy_rejections"] == 1
    assert seen == {"action": "edit", "text": PARAGRAPHS}
    # an edit token's body without an action is an edit
    routes._report_policy_gate(TOKEN, {"doc_id": "d", "content": "x"})
    assert seen["action"] == "edit"


def test_inbox_gate_skips_dry_runs_reviews_and_tokenless(monkeypatch):
    from flowgate.workspace.document.inbox import routes
    calls = []
    monkeypatch.setattr(rpc, "check", lambda *a: calls.append(a) or (rpc.refusal("r", 1, 2), None))
    assert routes._report_policy_gate(TOKEN, {**BODY, "dry_run": True}) is None
    assert routes._report_policy_gate(TOKEN, {"action": "review", "doc_id": "d"}) is None
    assert routes._report_policy_gate({}, dict(BODY)) is None
    assert routes._report_policy_gate(TOKEN, "not a dict") is None
    assert calls == []
    monkeypatch.setattr(rpc, "check", lambda *a: (None, None))
    assert routes._report_policy_gate(TOKEN, dict(BODY)) is None


PENDING = {"flow_id": FOUND["flow_id"], "run_id": "run1", "node_key": "n5", "attempt_id": "att1",
           "doc_id": FOUND["doc_id"], "rejections": 2, "limit": 2}


def test_inbox_writes_the_unmet_mark_only_after_the_store_succeeded(monkeypatch):
    """Done criterion 5 (rework): the gate leaves the pending mark in ``seen``; ``inbox`` writes it only on a stored
    (2xx, ok) response, never on a refused one (revision conflict, validation, Step 3)."""
    import inspect

    from fastapi.responses import JSONResponse

    from flowgate.workspace.document.inbox import routes
    monkeypatch.setattr(rpc, "check", lambda *a: (None, dict(PENDING)))
    seen = {}
    assert routes._report_policy_gate(TOKEN, dict(BODY), seen) is None
    assert seen["report_policy_unmet"] == PENDING
    marks = []
    monkeypatch.setattr(rpc, "record_unmet", lambda pending, doc_id=None: marks.append((pending["run_id"], doc_id)))
    for refused in (JSONResponse(status_code=409, content={"ok": False, "error_code": "revision_conflict"}),
                    JSONResponse(status_code=422, content={"ok": False}),
                    JSONResponse(status_code=200, content={"ok": False})):
        routes._record_report_policy_unmet(seen, refused)
    assert marks == []
    routes._record_report_policy_unmet(seen, JSONResponse(status_code=200, content={"ok": True, "doc_id": "d9"}))
    assert marks == [("run1", "d9")]
    # the endpoint calls it after the handler, with the handler's response
    source = inspect.getsource(routes.inbox)
    assert source.index("_inbox_dispatch(request, seen)") < source.index("_record_report_policy_unmet, seen, response")
    assert "_report_policy_gate, dispatch_token, body, seen" in inspect.getsource(routes._inbox_dispatch)


def test_inbox_gate_reads_only_a_doc_path_inside_the_scratch(monkeypatch, tmp_path):
    from flowgate.workspace.document.inbox import routes
    scratch, outside = tmp_path / "scratch", tmp_path / "other"
    scratch.mkdir()
    outside.mkdir()
    (scratch / "r.md").write_text(TABLE_REPORT, encoding="utf-8")
    (outside / "secret.md").write_text("secret", encoding="utf-8")
    texts = []
    monkeypatch.setattr(rpc, "check", lambda token, action, body, read_text: texts.append(read_text()) or (None, None))
    token = {**TOKEN, "scratch_dir": str(scratch)}
    routes._report_policy_gate(token, {"action": "edit", "doc_path": str(scratch / "r.md")})
    routes._report_policy_gate(token, {"action": "edit", "doc_path": str(outside / "secret.md")})
    assert texts == [TABLE_REPORT, None]


# ── done criterion 10 and the card review count ───────────────────────────────────────────────────────

def test_no_review_round_and_the_card_run_limits_are_unchanged(store, events, ai):
    from flowgate.flow.card.settings import fields
    sections.save("u1", "report", body=TABLES)
    submit(PARAGRAPHS)
    # a policy rejection is a run event of its own cause, never a review loop or a review round record
    assert {e["cause"] for e in events} == {rpc.REJECTED}
    # the card run limits keep their current defaults (nothing here reads or changes them)
    assert (fields.DEFAULT_VERIFY_MAX_RUNS, fields.DEFAULT_VERIFY_RUN_MINUTES) == (10, 1)
    text = open(fields.__file__, encoding="utf-8").read()
    assert "report_policy" not in text and "policy_reject" not in text
