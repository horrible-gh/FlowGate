"""Why an automatic conflict resolution attempt ended, shown in the reader's language.

A new attempt keeps the code and values of the server's own wording and is worded for each reader; an attempt stored
without them is shown as stored, except the two "no AI" reasons its ``reason_code`` still tells.
"""
import copy
import json

import pytest

from flowgate.delivery.gate.merge import conflict_record
from flowgate.flow.card.merge import auto_resolve as ar
from flowgate.shared import locale as request_locale
from flowgate.shared import stored_messages
from testkit.fakes.merge_resolver import PROVIDER, merge_card, resolver_request  # noqa: F401 (fixture)

LOCALES = ("ko", "en", "ja")
AI_FAILED = {"ko": "AI 실행 실패: overloaded", "en": "AI run failed: overloaded", "ja": "AI実行失敗: overloaded"}
AI_FAILED_EXIT = {"ko": "AI 실행 실패 (exit code 2): boom", "en": "AI run failed (exit code 2): boom",
                  "ja": "AI実行失敗（exit code 2）: boom"}
NOT_REGISTERED = {"ko": "AI 실행 등록 전에 중단되었습니다", "en": "Stopped before the AI run was registered",
                  "ja": "AI実行の登録前に中断されました"}


def read_in(locale, call):
    token = request_locale.set_current_locale(locale)
    try:
        return call()
    finally:
        request_locale.reset_current_locale(token)


def fail_the_first_run(world, **record):
    row = world["row"]
    ar.step(row)
    world["records"]["ai-1"] = {"status": "finished", "provider": dict(PROVIDER), **record}
    ar.step(row)
    return row


@pytest.mark.parametrize("locale", LOCALES)
@pytest.mark.parametrize("record,texts", [
    (dict(outcome="error", error_message="overloaded"), AI_FAILED),
    (dict(outcome="error", error_message="boom", exit_code=2), AI_FAILED_EXIT),
])
def test_a_new_failed_attempt_is_worded_for_the_reader(merge_card, record, texts, locale):
    row = fail_the_first_run(merge_card, **record)
    stored = copy.deepcopy(row["data"]["attempts"])

    [attempt] = read_in(locale, lambda: ar.wire(row))["attempts"]

    assert (attempt["reason"], attempt["reason_summary"]) == (texts[locale], texts[locale])
    assert stored_messages.FAILURE_KEY not in attempt
    assert row["data"]["attempts"] == stored
    assert (stored[0]["reason"], stored[0]["reason_summary"]) == (texts["ko"], texts["ko"])
    assert ar.wire(row, stored=True)["attempts"] == stored


@pytest.mark.parametrize("locale", LOCALES)
def test_a_failed_check_keeps_its_diagnostic_and_words_the_summary(merge_card, locale):
    row = merge_card["row"]
    reason = json.dumps({"status": "failed", "failures": [{"path": "a.py", "line": 3}]})
    stored = {"result": "check_failed", "reason": reason,
              "reason_summary": ar.reason_summary("check_failed", reason),
              stored_messages.FAILURE_KEY: ar.check_failure_values("check_failed", reason)}
    row["data"]["attempts"] = [dict(stored)]
    texts = stored_messages.MERGE_CHECK_TEXTS

    [attempt] = read_in(locale, lambda: ar.wire(row))["attempts"]

    assert stored["reason_summary"] == "검사 · a.py:3: 검사 실패"
    assert attempt["reason_summary"] == f"{texts['checker'][locale]} · a.py:3: {texts['message'][locale]}"
    assert attempt["reason"] == reason
    assert row["data"]["attempts"] == [stored]


@pytest.mark.parametrize("locale", LOCALES)
@pytest.mark.parametrize("result,code", [("no_other_ai", "no_other_ai"), ("ai_error", "no_available_ai")])
def test_an_old_attempt_without_an_ai_is_worded_by_its_reason_code(merge_card, result, code, locale):
    row = merge_card["row"]
    text = stored_messages.NO_AI_REASONS[code]["ko"]
    row["data"]["attempts"] = [{"result": result, "reason_code": code, "reason": text, "reason_summary": text}]

    [attempt] = read_in(locale, lambda: ar.wire(row))["attempts"]

    expected = stored_messages.NO_AI_REASONS[code][locale]
    assert (attempt["reason"], attempt["reason_summary"]) == (expected, expected)
    assert row["data"]["attempts"][0]["reason"] == text


def test_an_old_attempt_without_a_code_is_shown_as_stored(merge_card):
    row = merge_card["row"]
    old = {"result": "ai_error", "reason": AI_FAILED["ko"], "reason_summary": AI_FAILED["ko"]}
    row["data"]["attempts"] = [dict(old)]

    assert read_in("en", lambda: ar.wire(row))["attempts"] == [old]


@pytest.mark.parametrize("stored,expected", [("ja", "ja"), (None, "ko")])
def test_a_later_run_speaks_the_language_of_the_execution_that_made_the_resolution(merge_card, stored, expected):
    if stored:
        merge_card["row"]["data"]["locale"] = stored

    read_in("en", lambda: ar.step(merge_card["row"]))

    assert merge_card["started"][0]["continuation_locale"] == expected


@pytest.mark.parametrize("locale", LOCALES)
def test_the_last_resolver_attempt_of_a_conflict_session_is_worded_for_the_reader(locale):
    values = {"code": stored_messages.AI_NOT_REGISTERED}
    attempt = {"run_id": "r1", "code": "ai_error", "reason_summary": NOT_REGISTERED["ko"],
               stored_messages.FAILURE_KEY: values}
    session = {"context": json.dumps({"resolver_attempt": attempt}, ensure_ascii=False)}
    before = dict(session)

    shown = read_in(locale, lambda: conflict_record.resolver_attempt(session))

    assert shown == {"run_id": "r1", "code": "ai_error", "reason_summary": NOT_REGISTERED[locale]}
    assert session == before
