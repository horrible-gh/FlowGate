"""The server's own command messages in the three languages; Korean when no language is passed."""
import json

import pytest

from flowgate.infra.process import command_limits, command_queue, command_requests

LOCALES = ("ko", "en", "ja")
REASONS = (command_limits.DISABLED, command_limits.WAIT_EXPIRED, command_limits.OVER_BUDGET,
           command_limits.CANCELLED)


@pytest.mark.parametrize("locale", LOCALES)
@pytest.mark.parametrize("reason", REASONS)
def test_refusal_is_told_in_the_given_language(reason, locale):
    expected = command_limits.REFUSAL_TEXTS[reason][locale]

    assert command_limits.refusal_text(reason, locale) == expected
    assert command_requests.refusal_text(reason, locale) == expected
    assert command_queue.Refused(reason).text(locale) == expected


@pytest.mark.parametrize("reason", REASONS)
def test_refusal_without_a_language_is_korean_as_before(reason):
    assert command_limits.refusal_text(reason) == command_limits.REFUSAL_TEXT[reason]
    assert command_requests.refusal_text(reason) == command_limits.REFUSAL_TEXT[reason]


def test_unknown_refusal_reason_is_itself():
    assert command_limits.refusal_text("something_else", "en") == "something_else"


@pytest.mark.parametrize("locale", LOCALES)
def test_memory_note_is_told_in_the_given_language(locale):
    assert command_limits.memory_note(None, locale) == command_limits.MEMORY_EXCEEDED_TEXTS[locale]


def test_memory_note_without_a_language_is_korean_as_before():
    assert command_limits.memory_note(None) == command_limits.MEMORY_EXCEEDED_TEXT == "메모리 초과로 중단"


@pytest.mark.parametrize("locale", ["en", "ja"])
def test_env_reference_carries_the_run_language_to_the_queue(locale):
    ref = command_requests.env_ref("child", tmp="t", locale=locale)

    assert command_queue.env_locale(ref) == locale


@pytest.mark.parametrize("locale", [None, "ko"])
def test_korean_env_reference_is_unchanged(locale):
    ref = command_requests.env_ref("child", tmp="t", locale=locale)

    assert ref == "child:" + json.dumps({"tmp": "t"})
    assert command_queue.env_locale(ref) == "ko"


@pytest.mark.parametrize("ref", [None, "child", "child:not-json", "child:[1]"])
def test_env_reference_without_a_language_is_korean(ref):
    assert command_queue.env_locale(ref) == "ko"
