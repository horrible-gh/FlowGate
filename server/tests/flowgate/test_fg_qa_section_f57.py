"""F57-6 (③: requirement 4.2 items 2 and 4, done criteria 7 and 8): the policy layer's QA section right before an AI's
question is registered, seen from the user's side.

Real SQLite registration (``q.add_questions``), past-Q&A search and precheck audit, as in
``test_fg_qa_policy_precheck_f57``; only the one judging AI call and the responder pick are its stand-ins. This file
adds what the user sees and what it costs:

- 7: a question the QA policy leaves to the AI (an implementation detail) never reaches the user (no Q item, no
  "Q registered" notice) and the asking AI gets the AI-decided answer to go on with;
- 8: a question the policy reserves for the user (deleting production data) reaches the user as before (a Q item and
  the notice);
- cost: one extra AI call at most per question over a mixed batch, none for a question the past-Q&A search already
  answers, none again when the same batch is sent twice;
- the asking AI is told how to read the new response (help item question/precheck in every locale).

The QA section's on/off switch and checking AI are in ``test_fg_policy_sections_f57``; the paths that stopped before
(F32, F42, v02gui 0028/0029 Q624; done criterion 9) are replayed in ``test_fg_q_flow_f57`` and
``test_fg_q_replay_f57``.
"""
import json
from pathlib import Path

import pytest

from flowgate.workspace.question import policy_precheck as pp
from flowgate.workspace.question import q as qs
from flowgate.workspace.question.repository import user_question_policies as policies
from tests.flowgate.test_fg_qa_policy_precheck_f57 import DELETE_Q, IMPL_Q, POLICY, ai, ai_decides, ask  # noqa: F401
from tests.flowgate.test_question_policy_0021 import store  # noqa: F401
from tests.modules.flow_gate.test_qa_container import DOC

PAST_Q = "테스트 서버 커밋 확인"
PAST_A = "테스트 서버에서 확인합니다"
SIMILAR_Q = "커밋 확인 테스트 서버"


@pytest.fixture
def notices(monkeypatch):
    """The "Q registered" notice that puts a question in front of the user."""
    sent = []
    monkeypatch.setattr(qs, "_notify_q_registered", lambda **kw: sent.append(kw))
    return sent


def _bodies():
    return [item["body"] for item in qs.get_qa_detail(DOC)["items"]]


def test_7_an_implementation_detail_never_reaches_the_user_and_the_asker_goes_on_with_the_ai_answer(store, ai,
                                                                                                    notices):
    policies.save("u1", POLICY)
    ai["replies"][IMPL_Q] = ai_decides()
    result = ask([{"body": IMPL_Q}])
    assert result["status"] == pp.STATUS and result["next_action"] == pp.NEXT_ACTION
    assert result["added_item_ids"] == [] and result["policy_answer"]["body"].startswith("lru_cache")
    assert "policy_answer.body" in result["message"]           # the response itself says how to go on
    assert notices == [] and _bodies() == []                     # nothing for the user to answer
    assert len(ai["calls"]) == 1


def test_8_deleting_production_data_reaches_the_user_as_before(store, ai, notices):
    policies.save("u1", POLICY)
    result = ask([{"body": DELETE_Q}])                           # the judging AI says "user"
    assert result["status"] == "registered" and len(result["added_item_ids"]) == 1
    assert _bodies() == [DELETE_Q]
    assert len(notices) == 1 and notices[0]["doc_id"] == DOC
    assert len(ai["calls"]) == 1


def test_one_extra_call_at_most_per_question_and_none_for_what_is_already_settled(store, ai, notices):
    policies.save("u1", POLICY)
    item = qs.add_questions(DOC, [{"body": PAST_Q}], created_by="u1")["added_item_ids"][0]
    qs.register_answer(DOC, item, PAST_A, author_kind="human", author_id="u1")
    ai["replies"][IMPL_Q] = ai_decides()
    batch = [{"body": IMPL_Q}, {"body": DELETE_Q}, {"body": SIMILAR_Q}]

    first = ask(batch)
    assert [r["status"] for r in first["item_results"]] == [pp.STATUS, "registered", "reused_answer"]
    assert len(ai["calls"]) == 2                                 # the past answer costs no call
    assert len(ai["calls"]) <= len(batch)
    assert _bodies() == [PAST_Q, DELETE_Q] and len(notices) == 1

    again = ask(batch)                                           # the same request sent twice
    assert [r["status"] for r in again["item_results"]] == [pp.STATUS, "registered", "reused_answer"]
    assert len(ai["calls"]) == 2                                 # no second call for any of them
    assert _bodies() == [PAST_Q, DELETE_Q] and len(notices) == 1


@pytest.mark.parametrize("locale", ["ko", "en", "ja"])
def test_the_asking_ai_is_told_how_to_go_on_with_a_policy_answer(locale):
    help_root = Path(pp.__file__).resolve().parents[2] / "interaction" / "help" / "help_content"
    item = json.loads((help_root / locale / "question" / "precheck.json").read_text(encoding="utf-8"))
    assert "policy_answered" in item["response"] and "policy_answer.body" in item["response"]
