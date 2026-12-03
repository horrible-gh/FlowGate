"""F57 (requirement 4.2 item 2, done criteria 7 and 8): the QA policy check right before an AI's question is registered.

Real SQLite registration, past-Q&A search and precheck audit; only the one AI call (``policy_precheck.complete``) and
the responder pick are stand-ins.
"""
import json
from contextlib import contextmanager

import pytest

from flowgate.workspace.question import policy_precheck as pp
from flowgate.workspace.question import q as qs
from flowgate.workspace.question.repository import user_question_policies as policies
from tests.flowgate.test_question_policy_0021 import store  # noqa: F401
from tests.modules.flow_gate.test_qa_container import DOC

ASKER = {"actual_provider_id": "A"}
POLICY = "- AI가 스스로 정함: 구현 세부사항, 라이브러리, 인덱스\n- 사용자에게 물음: 운영 데이터 삭제, 권한·설치"
IMPL_Q = "검색 결과 캐시를 dict로 둘지 lru_cache로 둘지 정해 주세요"
DELETE_Q = "운영 DB의 오래된 주문 데이터 삭제를 진행할까요"


@pytest.fixture
def ai(monkeypatch):
    """The one judging AI call: replies by question text, records every call."""
    state = {"calls": [], "replies": {}, "failure": None}

    def complete(project_id, provider_id, text, user_id, timeout):
        state["calls"].append({"project": project_id, "provider": provider_id, "prompt": text, "user": user_id,
                               "timeout": timeout})
        if state["failure"]:
            if state["failure"] == "raise":
                raise RuntimeError("transport down")
            return None, state["failure"]
        for needle, reply in state["replies"].items():
            if needle in text:
                return reply, None
        return json.dumps({"decision": "user", "reason": "not covered", "answer": ""}), None

    monkeypatch.setattr(pp, "complete", complete)
    monkeypatch.setattr(pp, "responder", lambda project, flow, run, asker: ("B", "card_review_ai") if asker else (None, None))
    return state


def ai_decides(answer="lru_cache로 진행하십시오. 구현 세부사항은 방침상 AI가 정합니다."):
    return json.dumps({"decision": "ai", "reason": "방침: 구현 세부사항은 AI가 정함", "answer": answer},
                      ensure_ascii=False)


def register(questions, answers=None, provenance=ASKER):
    return qs.add_questions(DOC, questions, asker_kind="ai", asker_provenance=provenance, policy_answers=answers)


def ask(questions, provenance=ASKER):
    """The route's two steps: the check before the write session, then the registration."""
    answers = pp.decide(DOC, questions, issued_to="u1", ai_run_id=None, provenance=provenance)
    return register(questions, answers, provenance)


def test_ai_decided_question_is_not_registered_and_the_answer_goes_back(store, ai):
    policies.save("u1", POLICY)
    ai["replies"][IMPL_Q] = "```json\n" + ai_decides() + "\n```"
    result = ask([{"body": IMPL_Q}])
    assert result["status"] == pp.STATUS and result["added_item_ids"] == []
    assert result["next_action"] == pp.NEXT_ACTION
    assert result["policy_answer"]["body"].startswith("lru_cache")
    assert result["policy_answer"]["decided_by"] == pp.SOURCE
    assert result["policy_answer"]["provider_id"] == "B"
    assert len(ai["calls"]) == 1
    # the policy text and the question are in the one prompt; the asker's policy owner is the token's person
    # (the prompt carries them as one JSON data block, so a multi-line policy is read back from it, not as raw text)
    sent = ai["calls"][0]["prompt"]
    data = json.loads(sent[sent.index("{\"user_question_policy\""):])
    assert data["user_question_policy"] == POLICY and data["question"]["body"] == IMPL_Q
    detail = qs.get_qa_detail(DOC)
    assert detail["items"] == []                      # no user-facing question
    record = next(r for r in detail["search_prechecks"] if r["precheck_id"] == result["precheck_id"])
    assert record["status"] == pp.STATUS and record["policy_answer"]["body"] == result["policy_answer"]["body"]


def test_user_decided_question_registers_as_today(store, ai):
    policies.save("u1", POLICY)
    ai["replies"][DELETE_Q] = json.dumps({"decision": "user", "reason": "운영 데이터 삭제", "answer": ""})
    result = ask([{"body": DELETE_Q}])
    assert result["status"] == "registered" and len(result["added_item_ids"]) == 1
    assert len(ai["calls"]) == 1
    assert [i["body"] for i in qs.get_qa_detail(DOC)["items"]] == [DELETE_Q]


def test_mixed_batch_one_call_per_question_and_only_the_ai_one_is_withheld(store, ai):
    policies.save("u1", POLICY)
    ai["replies"][IMPL_Q] = ai_decides()
    result = ask([{"body": IMPL_Q}, {"body": DELETE_Q}])
    assert [r["status"] for r in result["item_results"]] == [pp.STATUS, "registered"]
    assert len(ai["calls"]) == 2
    assert [i["body"] for i in qs.get_qa_detail(DOC)["items"]] == [DELETE_Q]


def test_empty_policy_spends_no_call(store, ai):
    policies.save("u1", "")
    result = ask([{"body": IMPL_Q}])
    assert result["status"] == "registered" and ai["calls"] == []


def test_past_answer_found_spends_no_call(store, ai):
    policies.save("u1", POLICY)
    item = qs.add_questions(DOC, [{"body": "테스트 서버 커밋 확인"}], created_by="u1")["added_item_ids"][0]
    qs.register_answer(DOC, item, "테스트 서버에서 확인합니다", author_kind="human", author_id="u1")
    result = ask([{"body": "커밋 확인 테스트 서버"}])
    assert result["status"] == "reused_answer" and ai["calls"] == []


def test_unknown_asker_provider_spends_no_call(store, ai):
    policies.save("u1", POLICY)
    result = ask([{"body": IMPL_Q}], provenance={})
    assert result["status"] == "registered" and ai["calls"] == []


@pytest.mark.parametrize("failure", ["timeout", "provider_unavailable", "raise"])
def test_ai_failure_registers_as_today(store, ai, failure):
    policies.save("u1", POLICY)
    ai["replies"][IMPL_Q] = ai_decides()
    ai["failure"] = failure
    result = ask([{"body": IMPL_Q}])
    assert result["status"] == "registered" and len(result["added_item_ids"]) == 1
    assert len(ai["calls"]) == 1


@pytest.mark.parametrize("reply", ["not json at all", json.dumps({"decision": "ai", "answer": "  "}),
                                   json.dumps({"decision": "ai", "answer": "?? ???? ??"}),
                                   json.dumps({"verdict": "ai"})])
def test_unreadable_or_blank_reply_registers_as_today(store, ai, reply):
    policies.save("u1", POLICY)
    ai["replies"][IMPL_Q] = reply
    assert ask([{"body": IMPL_Q}])["status"] == "registered"


def test_identical_retry_returns_the_same_answer_without_a_second_call(store, ai):
    policies.save("u1", POLICY)
    ai["replies"][IMPL_Q] = ai_decides()
    first = ask([{"body": IMPL_Q}])
    second = ask([{"body": IMPL_Q}])
    assert second["status"] == pp.STATUS and second["policy_answer"] == first["policy_answer"]
    assert len(ai["calls"]) == 1


def test_budget_runs_out_remaining_questions_register(store, ai, monkeypatch):
    policies.save("u1", POLICY)
    ai["replies"]["질문"] = ai_decides()
    ticks = iter([0, 0, pp.BATCH_BUDGET])
    answers = pp.decide(DOC, [{"body": "첫 질문 구현 방식 선택"}, {"body": "둘째 질문 구현 방식 선택"}],
                        issued_to="u1", provenance=ASKER, clock=lambda: next(ticks))
    assert list(answers) == [0] and len(ai["calls"]) == 1


def test_human_question_ignores_policy_answers(store, ai):
    policies.save("u1", POLICY)
    result = qs.add_questions(DOC, [{"body": IMPL_Q}], asker_kind="human", created_by="u1",
                              policy_answers={0: {"body": "x"}})
    assert result["status"] == "registered"


def test_parse_reads_only_a_usable_ai_decision():
    assert pp.parse('noise {"decision": "ai", "reason": "r", "answer": "do X"} tail')["answer"] == "do X"
    assert pp.parse('{"decision": "user", "reason": "r", "answer": "ignored"}') == {
        "decision": "user", "reason": "r", "answer": ""}
    assert pp.parse('{"decision": "ai", "answer": ""}')["decision"] == "user"
    assert pp.parse("") is None and pp.parse(None) is None


def test_responder_is_never_the_askers_provider(monkeypatch):
    from flowgate.ai.invoke.engine import review
    from flowgate.flow.card.settings.runtime import auto_approval, run_reads
    from flowgate.ai.roles import qa_adapter
    monkeypatch.setattr(review, "_enabled_provider_chain", lambda project: [{"id": "A"}, {"id": "C"}])
    monkeypatch.setattr(auto_approval, "default_reviewer", lambda project: "A")
    monkeypatch.setattr(run_reads, "nodes_of_ai_run", lambda flow, run: [])
    assert pp.responder("p", "f", "run-1", "A") == ("C", "default")
    assert pp.responder("p", "f", "run-1", None) == (None, None)
    monkeypatch.setattr(review, "_enabled_provider_chain", lambda project: [{"id": "A"}])
    assert pp.responder("p", "f", "run-1", "A") == (None, None)
    # a known card: the card's question responder order (review AI first)
    monkeypatch.setattr(run_reads, "nodes_of_ai_run", lambda flow, run: [{"node_key": "n1"}])
    monkeypatch.setattr(qa_adapter, "candidates",
                        lambda flow, node, asker, role=None: ([("R", "card_review_ai")], None, True, "qa_legacy"))
    assert pp.responder("p", "f", "run-1", "A") == ("R", "card_review_ai")


def test_chat_ai_uses_the_chatting_persons_policy(store, ai, monkeypatch):
    from flowgate.flow.graph.store import run_store
    monkeypatch.setattr(run_store, "active_run", lambda flow: {"started_by": "starter"})
    monkeypatch.setattr(pp, "_asker_run", lambda run_id: {"action_scope": "chat"})
    policies.save("u1", POLICY)
    ai["replies"][IMPL_Q] = ai_decides()
    assert pp.decide(DOC, [{"body": IMPL_Q}], issued_to="u1", ai_run_id="r", provenance=ASKER)
    assert ai["calls"][0]["user"] == "u1"
    # card work: the run starter's policy (empty here) -- no call
    monkeypatch.setattr(pp, "_asker_run", lambda run_id: {"action_scope": "edit"})
    assert pp.decide(DOC, [{"body": IMPL_Q + " 다시"}], issued_to="u1", ai_run_id="r", provenance=ASKER) == {}
    assert len(ai["calls"]) == 1


def test_prompt_is_one_call_that_classifies_and_answers():
    text = pp.prompt(POLICY, "캐시", IMPL_Q, [{"id": "o1", "label": "dict"}, {"id": "o2", "label": "lru_cache"}])
    assert '"decision"' in text and '"answer"' in text and "production" in text
    assert "lru_cache" in text and POLICY.splitlines()[0] in text


# -- the route: the check runs before the write session and only for a worker token ------------------------------

class _Request:
    def __init__(self, token):
        self.headers = {"Authorization": f"Bearer {token}"} if token else {}
        self.state = type("S", (), {})()


def _route(monkeypatch, seen, token_rec):
    from flowgate.workspace.question import tapi_routes as route

    @contextmanager
    def session():
        seen.append("write_session")
        yield

    monkeypatch.setattr(route.graph_source_hooks, "write_session", session)
    monkeypatch.setattr(route.token_service, "verify", lambda raw: dict(token_rec))
    monkeypatch.setattr(route.q_service, "is_question_responder_run", lambda run_id: False)
    monkeypatch.setattr(route.q_service, "resolve_question_anchor", lambda doc_id: doc_id)
    monkeypatch.setattr(route, "_reject_conversation_doc", lambda doc_id: None)
    monkeypatch.setattr(route, "_doc_project_or_403", lambda *a, **k: "p")
    monkeypatch.setattr(route, "_resolve_ai_provenance", lambda run_id: {"ai_run_id": run_id, "actual_provider_id": "A"})
    monkeypatch.setattr(route, "_resolve_writer", lambda request, doc_id, op=None: (token_rec["issued_to"], "ai", token_rec.get("ai_run_id")))
    monkeypatch.setattr(route, "_encoding_gate", lambda request, fields, probe=(): (None, dict(fields)))

    def decide(doc_id, questions, **kwargs):
        seen.append(("decide", doc_id, kwargs["issued_to"], kwargs["ai_run_id"], kwargs["provenance"]["actual_provider_id"]))
        return {0: {"body": "decided"}}

    monkeypatch.setattr(pp, "decide", decide)

    def response(doc_id, body, user_id, ai_run_id=None, policy_answers=None):
        seen.append(("register", policy_answers))
        return {"ok": True}

    monkeypatch.setattr(route, "_add_questions_response", response)
    return route


def test_route_checks_before_the_write_session_and_hands_answers_to_registration(monkeypatch):
    seen = []
    route = _route(monkeypatch, seen, {"doc_ref": DOC, "issued_to": "u1", "ai_run_id": "run-1"})
    body = route.AddQuestionsRequest(questions=[{"body": IMPL_Q}], asker_kind="ai")
    route.post_add_questions(DOC, body, _Request("raw"))
    assert seen == [("decide", DOC, "u1", "run-1", "A"), "write_session", ("register", {0: {"body": "decided"}})]


def test_route_skips_the_check_for_a_person_or_a_damaged_body(monkeypatch):
    from fastapi import HTTPException
    seen = []
    route = _route(monkeypatch, seen, {"doc_ref": DOC, "issued_to": "u1", "ai_run_id": "run-1"})

    def refuse(raw):
        raise HTTPException(401, "not a worker token")

    monkeypatch.setattr(route.token_service, "verify", refuse)
    body = route.AddQuestionsRequest(questions=[{"body": IMPL_Q}], asker_kind="human")
    assert route._policy_precheck(_Request("session-jwt"), DOC, body) == {}
    monkeypatch.setattr(route.token_service, "verify", lambda raw: {"doc_ref": DOC, "issued_to": "u1"})
    damaged = route.AddQuestionsRequest(questions=[{"body": "?? ???? ?? ????"}], asker_kind="ai")
    assert route._policy_precheck(_Request("raw"), DOC, damaged) == {}
    monkeypatch.setattr(route.token_service, "verify", lambda raw: {"doc_ref": "other-doc", "issued_to": "u1"})
    assert route._policy_precheck(_Request("raw"), DOC, body) == {}
    assert not any(isinstance(s, tuple) and s[0] == "decide" for s in seen)
