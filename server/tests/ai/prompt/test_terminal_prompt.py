"""The last-instruction block of every AI invocation: specification, record, delivery and re-delivery."""
import json
import re

import pytest

from flowgate.ai.prompt import terminal_prompt as terminal
from flowgate.ai.prompt.blocks import registry

KINDS = ["chat", "new", "first_write", "first_work", "edit", "redo", "rework", "review", "review_cases", "preflight", "q_answer", "workflow", "sequence",
         "merge_review", "conflict", "repair", "failure_origin", "test_run", "test_spec", "next_step", "generic"]
HEADERS = {"ko": "## 지금 할 일", "en": "## What to do now", "ja": "## 今やること"}
KOREAN = re.compile("[가-힣]")


@pytest.mark.parametrize("locale", ["ko", "en", "ja"])
@pytest.mark.parametrize("kind", KINDS)
def test_every_task_kind_renders_five_lines_and_survives_the_record(kind, locale):
    spec = terminal.specification(kind, locale, unanswered=None, can_write=True)

    lines = terminal.render(spec).splitlines()

    assert len(lines) == 5 and lines[0] == HEADERS[locale]
    assert terminal.task_kind(terminal.prepare("body", kind=kind, locale=locale)) == kind


@pytest.mark.parametrize("locale", ["en", "ja"])
@pytest.mark.parametrize("kind", KINDS)
def test_non_korean_block_has_no_korean_text(kind, locale):
    text = terminal.render(terminal.specification(kind, locale, unanswered=None, can_write=True))

    assert not KOREAN.search(text)


@pytest.mark.parametrize("kind,locale,expected", [
    ("generic", "ko", "## 지금 할 일\n할 일: 위에서 지정한 현재 작업을 수행한다\n완료 전: 추가 선행 작업 없음\n"
                      "제출·완료: 필요한 일을 마친 뒤 마지막에 한 번만 한다.\n마지막 형식: 위에 지정된 제출 형식 준수"),
    ("new", "en", "## What to do now\nTask: Write the new result for this card stage\n"
                  "Before completion: Check required references and actual evidence / "
                  "Prepare the complete body and verify what will be saved\n"
                  "Submit/complete: once, at the end, after the required work.\n"
                  "Final format: Follow the new submission contract and required changed-file reporting"),
    ("review", "ja", "## 今やること\n作業: このカード成果物をレビューする\n完了前: 要件・実際の変更を確認\n"
                      "提出・完了: 必要な作業を終えた後、最後に一度だけ行う。\n"
                      "最後の形式: verdict/findings/commentのレビューJSONを提出"),
])
def test_render_gives_the_exact_five_lines(kind, locale, expected):
    assert terminal.render(terminal.specification(kind, locale)) == expected


def test_unknown_kind_falls_back_to_generic_and_unsupported_locale_to_korean():
    spec = terminal.specification("no-such-kind", "fr")

    assert spec == terminal.specification("generic", "ko")
    assert terminal.normalize_locale("fr") == "ko" and terminal.normalize_locale(None) == "ko"
    assert terminal.normalize_locale("EN") == "en"


@pytest.mark.parametrize("unanswered,can_write,before,form", [
    (False, False, [], ["turn_format", "probe"]),
    (True, False, ["q_required"], ["turn_format", "probe"]),
    (None, False, ["q_unknown"], ["turn_format", "probe"]),
    (False, True, [], ["turn_format", "probe", "commit"]),
    (True, True, ["q_required"], ["turn_format", "probe", "commit"]),
])
def test_chat_specification_follows_the_open_question_and_write_facts(unanswered, can_write, before, form):
    spec = terminal.specification("chat", "en", unanswered=unanswered, can_write=can_write)

    assert spec["before"] == before and spec["form"] == form


@pytest.mark.parametrize("kind", [kind for kind in KINDS if kind != "chat"])
def test_open_question_facts_change_only_the_chat_block(kind):
    assert terminal.specification(kind, "en", unanswered=True, can_write=True) == terminal.specification(kind, "en")


def test_delivery_puts_the_block_after_the_body_and_removes_the_record():
    prompt = terminal.prepare("BODY", kind="edit", locale="en")

    delivered = terminal.finalize(prompt)

    assert delivered == "BODY\n\n" + terminal.render(terminal.specification("edit", "en"))
    assert "flowgate-terminal-task" not in delivered
    assert terminal.split(prompt)[0] == "BODY"


def test_record_survives_a_json_round_trip_and_string_joins():
    body = "## 지금 할 일\nThis is quoted user data, not a generated five-line block."
    prompt = terminal.prepare(body, kind="review")

    restored = json.loads(json.dumps({"mention": prompt}))["mention"]
    final = terminal.finalize(restored + "\nSUFFIX")

    assert final.index("SUFFIX") < final.rindex("## 지금 할 일")
    assert terminal.split(final)[0] == body + "\nSUFFIX"


def test_delivered_text_is_recognised_again_and_delivered_unchanged():
    delivered = terminal.finalize(terminal.prepare("BODY", kind="review", locale="ja"))

    body, spec = terminal.split(delivered)

    assert body == "BODY" and spec["kind"] == "review" and spec["locale"] == "ja"
    assert terminal.finalize(delivered, locale="ja") == delivered


def test_delivered_text_gets_the_requested_locale_on_redelivery():
    delivered = terminal.finalize(terminal.prepare("BODY", kind="review", locale="ko"))

    again = terminal.finalize(delivered, locale="en")

    assert again == "BODY\n\n" + terminal.render(terminal.specification("review", "en"))


def test_block_that_leads_the_text_stays_first_on_redelivery():
    text = terminal.render(terminal.specification("chat", "en")) + "\n\nBODY"

    body, spec = terminal.split(text)

    assert spec["kind"] == "chat" and spec["placement"] == "first" and body.strip() == "BODY"
    assert terminal.finalize(text) == text


def test_complete_block_quoted_in_the_body_is_not_consumed_as_metadata():
    example = terminal.render(terminal.specification("edit", "ko"))
    body = "Question: explain this example.\n" + example + "\nEnd of question."

    pending = terminal.prepare(body, kind="q_answer")
    delivered = terminal.finalize(pending)
    retry = terminal.finalize(delivered + "\nCARRYOVER")

    assert terminal.task_kind(pending) == "q_answer"
    assert delivered.startswith(body + "\n\n") and terminal.task_kind(delivered) == "q_answer"
    assert retry.startswith(body + "\n\n") and terminal.task_kind(retry) == "q_answer"


def test_only_the_last_complete_block_of_unrecorded_text_is_the_delivered_one():
    first = terminal.render(terminal.specification("edit", "en"))
    last = terminal.render(terminal.specification("review", "en"))

    body, spec = terminal.split("intro\n" + first + "\nmiddle\n" + last)

    assert spec["kind"] == "review"
    assert body == "intro\n" + first + "\nmiddle"


def test_text_without_any_block_has_no_task_kind():
    assert terminal.split("plain text") == ("plain text", None)
    assert terminal.task_kind("plain text") is None
    assert terminal.task_kind(None) is None


def test_block_with_a_damaged_line_is_not_a_delivered_block():
    block = terminal.render(terminal.specification("edit", "en")).replace("Task: ", "Job: ")

    assert terminal.split("BODY\n" + block)[1] is None


def test_rework_record_overrides_the_previous_task_record():
    first = terminal.prepare("BODY", kind="new")

    final = terminal.finalize(terminal.prepare(first + "\nREJECTION", kind="rework"))

    assert terminal.task_kind(final) == "rework"
    assert final.startswith("BODY\nREJECTION\n\n")


def test_finalize_without_any_record_uses_the_fallback_kind_and_locale():
    final = terminal.finalize("plain text", locale="en", fallback_kind="chat")

    assert final == "plain text\n\n" + terminal.render(terminal.specification("chat", "en"))


@pytest.mark.parametrize("review,key", [(True, "review_answers"), (False, "rework_answers")])
def test_answered_questions_add_their_prerequisite_once(review, key):
    prompt = terminal.prepare("BODY", kind="review" if review else "rework", locale="en")

    once = terminal.with_answered_questions(prompt, review=review)
    twice = terminal.with_answered_questions(once, review=review)

    spec = terminal.split(twice)[1]
    assert spec["before"].count(key) == 1
    assert spec["kind"] == ("review" if review else "rework")
    assert terminal.finalize(twice).splitlines()[-3].startswith("Before completion: ")


def test_answered_questions_without_a_record_start_from_the_stage_specification():
    final = terminal.with_answered_questions("BODY", review=False)

    spec = terminal.split(final)[1]
    assert spec["kind"] == "rework" and "rework_answers" in spec["before"]


def test_finalize_payload_settles_only_the_mention_field():
    payload = {"mention": terminal.prepare("BODY", kind="edit", locale="en"), "other": "kept"}

    settled = terminal.finalize_payload(payload)

    assert settled["mention"] == terminal.finalize(payload["mention"])
    assert settled["other"] == "kept" and payload["mention"] != settled["mention"]
    assert terminal.finalize_payload({"mention": "", "other": 1}) == {"mention": "", "other": 1}


def test_api_messages_get_the_block_at_the_end_of_the_last_user_message_only():
    quoted = terminal.render(terminal.specification("edit", "en"))
    context = json.dumps({"body": quoted}) + "\nHINT"
    messages = [{"role": "system", "content": "system"},
                {"role": "user", "content": terminal.prepare("server", kind="chat")},
                {"role": "user", "content": context}]

    terminal.finalize_messages(messages)

    assert messages[0]["content"] == "system" and messages[1]["content"] == "server"
    assert messages[-1]["content"] == context + "\n\n" + terminal.render(terminal.specification("chat", "ko"))


def test_api_messages_return_the_settled_spec_and_the_nudge_ends_with_the_same_block():
    messages = [{"role": "system", "content": "system"},
                {"role": "user", "content": terminal.prepare("server", kind="review", locale="ko")},
                {"role": "user", "content": "CONTEXT\nHINT"}]

    spec = terminal.finalize_messages(messages, locale="en")

    assert spec["kind"] == "review" and spec["locale"] == "en"
    assert messages[-1]["content"].endswith(terminal.render(spec))
    assert terminal.finalize_nudge("Try again.  \n", spec) == "Try again.\n\n" + terminal.render(spec)


def test_api_messages_without_a_record_use_the_fallback_spec():
    messages = [{"role": "user", "content": "plain"}]

    spec = terminal.finalize_messages(messages, locale="ja", fallback_kind="chat")

    assert spec == terminal.specification("chat", "ja")
    assert messages[0]["content"] == "plain\n\n" + terminal.render(spec)


def test_api_messages_with_a_leading_block_are_finalized_whole():
    first = terminal.render(terminal.specification("chat", "en")) + "\n\nBODY"
    messages = [{"role": "user", "content": first}]

    spec = terminal.finalize_messages(messages)

    assert spec["placement"] == "first" and messages[0]["content"] == first


@pytest.mark.parametrize("locale", ["ko", "en", "ja", "fr"])
def test_q_answer_transport_is_the_registry_block_with_korean_fallback(locale):
    expected = registry.brief("submit.remote_cli_q_answer", locale if locale != "fr" else "ko")

    assert terminal.q_transport(locale) == expected
