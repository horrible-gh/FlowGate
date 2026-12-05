"""The conversation wire format (turns/wire_format.py): headers in every language, the provider slot, and the
escaping of header-like body lines. The basic round trip is in the units file."""
import pytest

from flowgate.workspace.conversation.turns import wire_format

TS = "2026-06-14T10:00:00+09:00"
LATER = "2099-01-01T00:00:00+09:00"


def serialized(speaker, body, **extra):
    return wire_format.serialize_conversation([{"speaker": speaker, "ts": TS, "body": body, **extra}])


# ── headers ─────────────────────────────────────────────────────────────────

def test_a_turn_block_starts_with_the_fixed_header_of_its_speaker():
    assert wire_format.serialize_turn("user", TS, "안녕하세요").splitlines()[0] == f"## 🧑 사용자 · {TS}"
    assert wire_format.serialize_turn("ai", TS, "Hi").splitlines()[0] == f"## 🤖 AI · {TS}"


@pytest.mark.parametrize("label", ["🧑 사용자", "사용자", "🧑 User", "User", "🧑 ユーザー", "ユーザー"])
def test_every_language_and_emoji_variant_of_the_user_label_keys_to_user(label):
    assert wire_format.speaker_key(label) == "user"


def test_the_ai_label_keys_to_ai_with_or_without_the_emoji_and_an_unknown_label_stays_as_written():
    assert wire_format.speaker_key("🤖 AI") == "ai" and wire_format.speaker_key("AI") == "ai"
    assert wire_format.speaker_key("System") == "System"


def test_the_user_header_is_written_in_the_language_of_the_author_and_the_ai_header_ignores_it():
    assert wire_format.turn_header("user", TS, locale="ko") == f"## 🧑 사용자 · {TS}"
    assert wire_format.turn_header("user", TS, locale="en") == f"## 🧑 User · {TS}"
    assert wire_format.turn_header("user", TS, locale="ja") == f"## 🧑 ユーザー · {TS}"
    assert wire_format.turn_header("user", TS, locale="fr") == f"## 🧑 사용자 · {TS}"
    assert wire_format.turn_header("user", TS) == f"## 🧑 사용자 · {TS}"
    assert wire_format.turn_header("ai", TS, locale="en") == f"## 🤖 AI · {TS}"


def test_appending_a_user_turn_records_it_in_the_callers_language():
    text = wire_format.append_turn("", "user", TS, "hello", locale="en")

    assert text.splitlines()[0] == f"## 🧑 User · {TS}"


def test_a_conversation_written_in_three_languages_parses_every_turn_as_user_with_its_locale():
    parsed = wire_format.parse_conversation(
        f"## 🧑 사용자 · {TS}\n안녕\n\n## 🧑 User · {TS}\nhi\n\n## ユーザー · {TS}\nこんにちは\n")

    assert [t["speaker"] for t in parsed["turns"]] == ["user", "user", "user"]
    assert [t["body"] for t in parsed["turns"]] == ["안녕", "hi", "こんにちは"]
    assert [t["locale"] for t in parsed["turns"]] == ["ko", "en", "ja"]


def test_serializing_parsed_turns_keeps_each_user_turn_in_its_own_language():
    text = f"## 🧑 User · {TS}\nhi\n\n## 🧑 ユーザー · {TS}\nやあ\n"

    assert wire_format.serialize_conversation(wire_format.parse_conversation(text)["turns"]) == text


# ── the provider slot ───────────────────────────────────────────────────────

def test_a_header_with_a_provider_is_still_an_ai_turn_and_names_its_provider():
    parsed = wire_format.parse_conversation(f"## 🤖 AI(claude-opus-4-8) · {TS}\nhi\n")

    assert [t["speaker"] for t in parsed["turns"]] == ["ai"]
    assert parsed["turns"][0]["provider"] == "claude-opus-4-8" and parsed["turns"][0]["body"] == "hi"


def test_the_provider_slot_is_optional_and_empty_parentheses_carry_nothing():
    assert wire_format.speaker_key("AI(gpt-5.6-sol)") == "ai"
    assert wire_format.speaker_provider("AI(gpt-5.6-sol)") == "gpt-5.6-sol"
    assert wire_format.speaker_provider("🤖 AI") is None and wire_format.speaker_provider("AI()") is None
    assert "provider" not in wire_format.parse_conversation(f"## 🤖 AI · {TS}\nhi\n")["turns"][0]


def test_a_provider_survives_serializing_and_parsing_again():
    text = serialized("ai", "hi", provider="claude-opus-4-8")

    assert text.splitlines()[0] == f"## 🤖 AI(claude-opus-4-8) · {TS}"
    assert wire_format.serialize_conversation(wire_format.parse_conversation(text)["turns"]) == text


# ── header-like lines in a body ─────────────────────────────────────────────

@pytest.mark.parametrize("speaker, line", [
    ("ai", f"## 🧑 사용자 · {LATER}"),
    ("user", f"## AI · {LATER}"),
    ("user", f"## 🤖 AI(x) · {LATER}"),
    ("ai", f"## 🧑 User · {LATER}"),
    ("ai", f"## ユーザー · {LATER}"),
], ids=["user-header", "ai-without-emoji", "ai-with-provider", "english-user", "japanese-user"])
def test_a_body_line_that_looks_like_a_header_in_any_form_is_escaped_and_stays_one_turn(speaker, line):
    text = serialized(speaker, line)

    parsed = wire_format.parse_conversation(text)

    assert "\\" + line in text
    assert [(t["speaker"], t["body"]) for t in parsed["turns"]] == [(speaker, line)]


def test_a_body_that_is_already_an_escaped_header_line_comes_back_unchanged():
    body = f"\\## 🤖 AI · {LATER}"

    parsed = wire_format.parse_conversation(serialized("user", body))

    assert [(t["speaker"], t["body"]) for t in parsed["turns"]] == [("user", body)]
