"""The transport probe and the language-neutral corruption signals of ``flowgate.ai.source.encoding_probe``."""
import pytest

from flowgate.ai.source import encoding_probe

TOKEN_ID = "tok_20261113_000099"
PROBE = encoding_probe.probe_for(TOKEN_ID)

QUESTION_MARKS = "\u00c3\u00ac\u00c2\u0099\u00c2\u009c \u00c3\u00ac\u00c2\u0095\u00c2\u0088\u00c3\u00ab\u00c2\u0090\u00c2\u0098\u00c3\u00ac\u00c2\u00a7\u00c2\u0080??\n?? ??? ?\n????"
MULTILINGUAL = [
    "\u00c3\u00ad\u00c2\u0095\u00c2\u009c\u00c3\u00aa\u00c2\u00b8\u00c2\u0080 \u00c3\u00ab\u00c2\u00ac\u00c2\u00b8\u00c3\u00ac\u00c2\u009e\u00c2\u00a5\u00c3\u00ac\u00c2\u009e\u00c2\u0085\u00c3\u00ab\u00c2\u008b\u00c2\u0088\u00c3\u00ab\u00c2\u008b\u00c2\u00a4. \u00c3\u00ac\u00c2\u0099\u00c2\u009c \u00c3\u00ac\u00c2\u0095\u00c2\u0088\u00c3\u00ab\u00c2\u0090\u00c2\u0098\u00c3\u00ac\u00c2\u00a7\u00c2\u0080??",
    "\u00c3\u00a6\u00c2\u0097\u00c2\u00a5\u00c3\u00a6\u00c2\u009c\u00c2\u00ac\u00c3\u00a8\u00c2\u00aa\u00c2\u009e\u00c3\u00a3\u00c2\u0081\u00c2\u00ae\u00c3\u00a3\u00c2\u0083\u00c2\u0086\u00c3\u00a3\u00c2\u0082\u00c2\u00b9\u00c3\u00a3\u00c2\u0083\u00c2\u0088\u00c3\u00a3\u00c2\u0081\u00c2\u00a7\u00c3\u00a3\u00c2\u0081\u00c2\u0099\u00c3\u00a3\u00c2\u0080\u00c2\u0082\u00c3\u00a9\u00c2\u00a7\u00c2\u0085\u00c3\u00a3\u00c2\u0081\u00c2\u00be\u00c3\u00a3\u00c2\u0081\u00c2\u00a7\u00c3\u00a6\u00c2\u00ad\u00c2\u00a9\u00c3\u00a3\u00c2\u0081\u00c2\u008d\u00c3\u00a3\u00c2\u0081\u00c2\u00be\u00c3\u00a3\u00c2\u0081\u00c2\u0099",
    "\u00c3\u00a7\u00c2\u00ae\u00c2\u0080\u00c3\u00a4\u00c2\u00bd\u00c2\u0093\u00c3\u00a4\u00c2\u00b8\u00c2\u00ad\u00c3\u00a6\u00c2\u0096\u00c2\u0087\u00c3\u00a6\u00c2\u00b5\u00c2\u008b\u00c3\u00a8\u00c2\u00af\u00c2\u0095\u00c3\u00af\u00c2\u00bc\u00c2\u008c\u00c3\u00a8\u00c2\u00bf\u00c2\u0099\u00c3\u00a6\u00c2\u0098\u00c2\u00af\u00c3\u00a4\u00c2\u00b8\u00c2\u0080\u00c3\u00a4\u00c2\u00b8\u00c2\u00aa\u00c3\u00a5\u00c2\u008f\u00c2\u00a5\u00c3\u00a5\u00c2\u00ad\u00c2\u0090\u00c3\u00a3\u00c2\u0080\u00c2\u0082",
    "\u00c3\u00a7\u00c2\u00b9\u00c2\u0081\u00c3\u00a9\u00c2\u00ab\u00c2\u0094\u00c3\u00a4\u00c2\u00b8\u00c2\u00ad\u00c3\u00a6\u00c2\u0096\u00c2\u0087\u00c3\u00a6\u00c2\u00b8\u00c2\u00ac\u00c3\u00a8\u00c2\u00a9\u00c2\u00a6\u00c3\u00af\u00c2\u00bc\u00c2\u008c\u00c3\u00a9\u00c2\u0080\u00c2\u0099\u00c3\u00a6\u00c2\u0098\u00c2\u00af\u00c3\u00a4\u00c2\u00b8\u00c2\u0080\u00c3\u00a5\u00c2\u0080\u00c2\u008b\u00c3\u00a5\u00c2\u008f\u00c2\u00a5\u00c3\u00a5\u00c2\u00ad\u00c2\u0090\u00c3\u00a3\u00c2\u0080\u00c2\u0082",
    "\u00c3\u0090\u00c2\u009f\u00c3\u0091\u00c2\u0080\u00c3\u0090\u00c2\u00b8\u00c3\u0090\u00c2\u00b2\u00c3\u0090\u00c2\u00b5\u00c3\u0091\u00c2\u0082, \u00c3\u0090\u00c2\u00ba\u00c3\u0090\u00c2\u00b0\u00c3\u0090\u00c2\u00ba \u00c3\u0090\u00c2\u00b4\u00c3\u0090\u00c2\u00b5\u00c3\u0090\u00c2\u00bb\u00c3\u0090\u00c2\u00b0? \u00c3\u0090\u00c2\u00ad\u00c3\u0091\u00c2\u0082\u00c3\u0090\u00c2\u00be \u00c3\u0091\u00c2\u0082\u00c3\u0090\u00c2\u00b5\u00c3\u0091\u00c2\u0081\u00c3\u0091\u00c2\u0082.",
    "Caf\u00c3\u0083\u00c2\u00a9, na\u00c3\u0083\u00c2\u00afve, r\u00c3\u0083\u00c2\u00a9sum\u00c3\u0083\u00c2\u00a9, d\u00c3\u0083\u00c2\u00a9j\u00c3\u0083\u00c2\u00a0 vu, \u00c3\u0083\u00c2\u009f, \u00c3\u0083\u00c2\u00bc",
    "\u00c3\u00b0\u00c2\u009f\u00c2\u0098\u00c2\u0080 \u00c3\u00b0\u00c2\u009f\u00c2\u008e\u00c2\u0089 \u00c3\u00b0\u00c2\u009f\u00c2\u0091\u00c2\u008d \u00c3\u00b0\u00c2\u00a0\u00c2\u00ae\u00c2\u00b7\u00c3\u00a9\u00c2\u0087\u00c2\u008e\u00c3\u00a5\u00c2\u00ae\u00c2\u00b6",
    "\u00c3\u008e\u00c2\u00b1\u00c3\u008e\u00c2\u00b2\u00c3\u008e\u00c2\u00b3 \u00c3\u008e\u00c2\u0095\u00c3\u008e\u00c2\u00bb\u00c3\u008e\u00c2\u00bb\u00c3\u008e\u00c2\u00b7\u00c3\u008e\u00c2\u00bd\u00c3\u008e\u00c2\u00b9\u00c3\u008e\u00c2\u00ba\u00c3\u008e\u00c2\u00ac \u00c3\u00a2\u00c2\u0080\u00c2\u0094 \u00c3\u0097\u00c2\u00a2\u00c3\u0097\u00c2\u0091\u00c3\u0097\u00c2\u00a8\u00c3\u0097\u00c2\u0099\u00c3\u0097\u00c2\u00aa \u00c3\u0097\u00c2\u00a9\u00c3\u0097\u00c2\u009c\u00c3\u0097\u00c2\u0095\u00c3\u0097\u00c2\u009d \u00c3\u00a2\u00c2\u0080\u00c2\u0094 \u00c3\u0098\u00c2\u00a7\u00c3\u0099\u00c2\u0084\u00c3\u0098\u00c2\u00b9\u00c3\u0098\u00c2\u00b1\u00c3\u0098\u00c2\u00a8\u00c3\u0099\u00c2\u008a\u00c3\u0098\u00c2\u00a9 \u00c3\u0099\u00c2\u0085\u00c3\u0098\u00c2\u00b1\u00c3\u0098\u00c2\u00ad\u00c3\u0098\u00c2\u00a8\u00c3\u0098\u00c2\u00a7 \u00c3\u00a2\u00c2\u0080\u00c2\u0094 \u00c3\u00a0\u00c2\u00b9\u00c2\u0084\u00c3\u00a0\u00c2\u00b8\u00c2\u0097\u00c3\u00a0\u00c2\u00b8\u00c2\u00a2 \u00c3\u00a0\u00c2\u00b8\u00c2\u00aa\u00c3\u00a0\u00c2\u00b8\u00c2\u00a7\u00c3\u00a0\u00c2\u00b8\u00c2\u00b1\u00c3\u00a0\u00c2\u00b8\u00c2\u00aa\u00c3\u00a0\u00c2\u00b8\u00c2\u0094\u00c3\u00a0\u00c2\u00b8\u00c2\u00b5 \u00c3\u00a2\u00c2\u0080\u00c2\u0094 \u00c3\u00a0\u00c2\u00a4\u00c2\u00b9\u00c3\u00a0\u00c2\u00a4\u00c2\u00bf\u00c3\u00a0\u00c2\u00a4\u00c2\u00a8\u00c3\u00a0\u00c2\u00a5\u00c2\u008d\u00c3\u00a0\u00c2\u00a4\u00c2\u00a6\u00c3\u00a0\u00c2\u00a5\u00c2\u0080",
    "\u00c3\u00a2\u00c2\u0086\u00c2\u0092 \u00c3\u00a2\u00c2\u0086\u00c2\u0090 \u00c3\u00a2\u00c2\u0080\u00c2\u00a2 \u00c3\u00a2\u00c2\u0080\u00c2\u00a6 \u00c3\u00a2\u00c2\u0080\u00c2\u0094 \u00c3\u00a2\u00c2\u0080\u00c2\u009cquotes\u00c3\u00a2\u00c2\u0080\u00c2\u009d \u00c3\u0082\u00c2\u00a9 \u00c3\u0082\u00c2\u00ae \u00c3\u00a2\u00c2\u0084\u00c2\u00a2 \u00c3\u00a2\u00c2\u0082\u00c2\u00ac \u00c3\u0082\u00c2\u00a3 \u00c3\u0082\u00c2\u00a5 \u00c3\u00a2\u00c2\u009c\u00c2\u0093 \u00c3\u00a2\u00c2\u009c\u00c2\u0097 \u00c3\u00a2\u00c2\u0098\u00c2\u0085",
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
    (f"body\n\u00c3\u00af\u00c2\u00bb\u00c2\u00bf{PROBE}\n", "body"),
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
    signal = encoding_probe.hard_corruption_signal("looks fine \u00c3\u00af\u00c2\u00bf\u00c2\u00bd looks broken")
    assert signal == encoding_probe.SIGNAL_REPLACEMENT_CHAR


@pytest.mark.parametrize(
    "text, codec",
    [
        ("\u00c3\u00ad\u00c2\u0095\u00c2\u009c\u00c3\u00aa\u00c2\u00b8\u00c2\u0080 \u00c3\u00ab\u00c2\u00ac\u00c2\u00b8\u00c3\u00ac\u00c2\u009e\u00c2\u00a5\u00c3\u00ac\u00c2\u009e\u00c2\u0085\u00c3\u00ab\u00c2\u008b\u00c2\u0088\u00c3\u00ab\u00c2\u008b\u00c2\u00a4", "cp1252"),
        ("\u00c3\u00a6\u00c2\u0097\u00c2\u00a5\u00c3\u00a6\u00c2\u009c\u00c2\u00ac\u00c3\u00a8\u00c2\u00aa\u00c2\u009e\u00c3\u00a3\u00c2\u0081\u00c2\u00ae\u00c3\u00a3\u00c2\u0083\u00c2\u0086\u00c3\u00a3\u00c2\u0082\u00c2\u00b9\u00c3\u00a3\u00c2\u0083\u00c2\u0088\u00c3\u00a3\u00c2\u0081\u00c2\u00a7\u00c3\u00a3\u00c2\u0081\u00c2\u0099", "cp949"),
        ("\u00c3\u00a7\u00c2\u00ae\u00c2\u0080\u00c3\u00a4\u00c2\u00bd\u00c2\u0093\u00c3\u00a4\u00c2\u00b8\u00c2\u00ad\u00c3\u00a6\u00c2\u0096\u00c2\u0087\u00c3\u00a6\u00c2\u00b5\u00c2\u008b\u00c3\u00a8\u00c2\u00af\u00c2\u0095\u00c3\u00a5\u00c2\u008f\u00c2\u00a5\u00c3\u00a5\u00c2\u00ad\u00c2\u0090", "cp932"),
        ("\u00c3\u0090\u00c2\u009f\u00c3\u0091\u00c2\u0080\u00c3\u0090\u00c2\u00b8\u00c3\u0090\u00c2\u00b2\u00c3\u0090\u00c2\u00b5\u00c3\u0091\u00c2\u0082 \u00c3\u0090\u00c2\u00bc\u00c3\u0090\u00c2\u00b8\u00c3\u0091\u00c2\u0080", "cp1252"),
        ("Caf\u00c3\u0083\u00c2\u00a9 d\u00c3\u0083\u00c2\u00a9j\u00c3\u0083\u00c2\u00a0 vu", "latin-1"),
        ("emoji \u00c3\u00b0\u00c2\u009f\u00c2\u0098\u00c2\u0080 test", "cp1252"),
    ],
)
def test_utf8_read_through_a_legacy_codepage_is_a_hard_signal(text, codec):
    mangled = text.encode("utf-8").decode(codec, errors="replace")
    assert encoding_probe.hard_corruption_signal(mangled) in {
        encoding_probe.SIGNAL_REPLACEMENT_CHAR,
        encoding_probe.SIGNAL_MOJIBAKE,
    }


def test_reversible_mojibake_line_is_reported_even_among_clean_lines():
    mangled = "\u00ed\u0095\u009c\u00ea\u00b8\u0080".encode("utf-8").decode("cp1252")
    assert encoding_probe.line_is_mojibake(mangled) is True
    assert encoding_probe.hard_corruption_signal(f"clean line\n{mangled}\nclean again") == encoding_probe.SIGNAL_MOJIBAKE


@pytest.mark.parametrize("line", ["", "plain ascii ?? ???", "Caf\u00c3\u0083\u00c2\u00a9", "\u00c3\u00ad\u00c2\u0095\u00c2\u009c\u00c3\u00aa\u00c2\u00b8\u00c2\u0080"])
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
