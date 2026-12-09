"""The transport probe and the language-neutral corruption signals of ``flowgate.ai.source.encoding_probe``."""
import pytest

from flowgate.ai.source import encoding_probe

TOKEN_ID = "tok_20261113_000099"
PROBE = encoding_probe.probe_for(TOKEN_ID)

QUESTION_MARKS = "왜 안되지??\n?? ??? ?\n????"
MULTILINGUAL = [
    "한글 문장입니다. 왜 안되지??",
    "日本語のテストです。駅まで歩きます",
    "简体中文测试，这是一个句子。",
    "繁體中文測試，這是一個句子。",
    "Привет, как дела? Это тест.",
    "Café, naïve, résumé, déjà vu, ß, ü",
    "😀 🎉 👍 𠮷野家",
    "αβγ Ελληνικά — עברית שלום — العربية مرحبا — ไทย สวัสดี — हिन्दी",
    "→ ← • … — “quotes” © ® ™ € £ ¥ ✓ ✗ ★",
]


def damaged(text: str, codec: str) -> str:
    """``text`` after a round trip through a legacy codepage that replaces what it cannot carry."""
    return text.encode(codec, errors="replace").decode(codec)


def test_probe_is_per_token_and_ends_with_a_supplementary_plane_glyph():
    assert PROBE.startswith(encoding_probe.PROBE_PREFIX)
    assert PROBE.endswith("\U00020BB7")
    assert PROBE == encoding_probe.probe_for(TOKEN_ID)
    assert PROBE != encoding_probe.probe_for("tok_20261113_000100")


@pytest.mark.parametrize("token_id", [None, ""])
def test_token_without_an_id_gets_no_probe(token_id):
    assert encoding_probe.probe_for(token_id) is None


@pytest.mark.parametrize(
    "codec", ["ascii", "latin-1", "cp1252", "cp1251", "cp949", "cp932", "cp936", "big5", "shift_jis"]
)
def test_every_legacy_codepage_breaks_the_probe(codec):
    lost = damaged(PROBE, codec)
    _text, status, received = encoding_probe.split_probe(f"body\n{lost}", PROBE)
    assert status == encoding_probe.PROBE_BROKEN
    assert received == lost


@pytest.mark.parametrize("sent, kept", [
    (f"line one??\n\nline two\r\n{PROBE}\r\n\n", "line one??\n\nline two"),
    (f"body\n{PROBE}", "body"),
    (f"body\n\ufeff{PROBE}\n", "body"),
])
def test_matching_probe_on_the_last_line_is_removed_with_the_blank_lines_after_it(sent, kept):
    text, status, received = encoding_probe.split_probe(sent, PROBE)
    assert status == encoding_probe.PROBE_MATCHED
    assert text.rstrip("\r") == kept
    assert received == PROBE


def test_probe_that_is_not_the_last_non_blank_line_is_just_text():
    body = f"{PROBE}\nmore text"
    assert encoding_probe.split_probe(body, PROBE) == (body, encoding_probe.PROBE_ABSENT, None)


@pytest.mark.parametrize("text, expected", [
    ("plain text", None),
    (f"plain text\n{PROBE}", None),
    ("", PROBE),
    (None, PROBE),
    ("\n \n", PROBE),
])
def test_split_without_expected_probe_or_probe_line_reports_absent(text, expected):
    _text, status, received = encoding_probe.split_probe(text, expected)
    assert status == encoding_probe.PROBE_ABSENT
    assert received is None


def test_probe_line_of_another_token_is_broken_not_absent():
    other = encoding_probe.probe_for("tok_20261113_000100")
    body = f"body\n{other}"
    assert encoding_probe.split_probe(body, PROBE) == (body, encoding_probe.PROBE_BROKEN, other)


def test_describe_received_is_ascii_only():
    rendered = encoding_probe.describe_received(PROBE)
    assert rendered.isascii()
    assert "\\U00020bb7" in rendered


def test_describe_received_cuts_a_long_value_to_the_limit():
    rendered = encoding_probe.describe_received("x" * 500)
    assert len(rendered) == 80
    assert rendered.endswith("...")
    assert encoding_probe.describe_received(None) == "''"


@pytest.mark.parametrize("line", MULTILINGUAL + [QUESTION_MARKS])
def test_clean_text_in_any_language_raises_no_hard_signal(line):
    assert encoding_probe.hard_corruption_signal(line) is None


@pytest.mark.parametrize("text", [None, ""])
def test_empty_text_raises_no_hard_signal(text):
    assert encoding_probe.hard_corruption_signal(text) is None


def test_replacement_character_is_reported_as_such():
    signal = encoding_probe.hard_corruption_signal("looks fine \ufffd looks broken")
    assert signal == encoding_probe.SIGNAL_REPLACEMENT_CHAR


@pytest.mark.parametrize(
    "text, codec",
    [
        ("한글 문장입니다", "cp1252"),
        ("日本語のテストです", "cp949"),
        ("简体中文测试句子", "cp932"),
        ("Привет мир", "cp1252"),
        ("Café déjà vu", "latin-1"),
        ("emoji 😀 test", "cp1252"),
    ],
)
def test_utf8_read_through_a_legacy_codepage_is_a_hard_signal(text, codec):
    mangled = text.encode("utf-8").decode(codec, errors="replace")
    assert encoding_probe.hard_corruption_signal(mangled) in {
        encoding_probe.SIGNAL_REPLACEMENT_CHAR,
        encoding_probe.SIGNAL_MOJIBAKE,
    }


def test_reversible_mojibake_line_is_reported_even_among_clean_lines():
    mangled = "한글".encode("utf-8").decode("cp1252")
    assert encoding_probe.line_is_mojibake(mangled) is True
    assert encoding_probe.hard_corruption_signal(f"clean line\n{mangled}\nclean again") == encoding_probe.SIGNAL_MOJIBAKE


@pytest.mark.parametrize("line", ["", "plain ascii ?? ???", "Café", "한글"])
def test_line_that_does_not_shrink_when_repaired_is_not_mojibake(line):
    assert encoding_probe.line_is_mojibake(line) is False


@pytest.mark.parametrize("text, expected, kept", [
    (f"a\n{PROBE}\n{PROBE}", PROBE, "a"),
    (f"a\n{PROBE}\n\n{PROBE}\n", PROBE, "a"),
    ("a", PROBE, "a"),
    (f"{PROBE}\nb", PROBE, f"{PROBE}\nb"),
    ("a\nfg-probe:0000000000-?", PROBE, "a\nfg-probe:0000000000-?"),
    (f"a\n{PROBE}", None, f"a\n{PROBE}"),
])
def test_strip_trailing_probes_removes_only_intact_probe_lines_at_the_end(text, expected, kept):
    assert encoding_probe.strip_trailing_probes(text, expected) == kept
