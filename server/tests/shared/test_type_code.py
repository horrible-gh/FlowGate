import pytest

from flowgate.shared import type_code as tc


@pytest.mark.parametrize("value", ["T", "TR", "A1", "AB12"])
def test_valid_type_code_is_accepted(value):
    assert tc.is_valid_type_code(value) is True


@pytest.mark.parametrize("value", ["", "t", "1A", "ABCDE", "A-B", None, 5])
def test_invalid_type_code_is_rejected(value):
    assert tc.is_valid_type_code(value) is False


@pytest.mark.parametrize("code, expected", [("0052-TR", ("TR", 52)), ("7-B", ("B", 7)), ("0001-a1", ("A1", 1))])
def test_doc_code_is_parsed_into_type_and_sequence(code, expected):
    assert tc.parse_doc_code(code) == expected


def test_lowercase_doc_code_is_rejected_when_not_allowed():
    with pytest.raises(ValueError, match="Invalid document code"):
        tc.parse_doc_code("0001-tr", allow_lowercase=False)


@pytest.mark.parametrize("code", ["", "TR", "0001", "0001-", "x-TR", None, 12])
def test_malformed_doc_code_is_rejected(code):
    with pytest.raises(ValueError, match="Invalid document code"):
        tc.parse_doc_code(code)


def test_doc_code_helpers_return_none_for_malformed_code():
    assert tc.doc_code_type("0052-TR") == "TR"
    assert tc.doc_code_type("bad") is None
    assert tc.doc_code_seq_text("0052-TR") == "0052"
    assert tc.doc_code_seq_text("bad") is None
    assert tc.doc_code_seq_text(None) is None


def test_doc_id_type_code_reads_the_tail():
    assert tc.doc_id_type_code("flowgate.v02test.0144.0052-TR") == "TR"
    assert tc.doc_id_type_code("flowgate.v02test.0144") is None
    assert tc.doc_id_type_code(None) is None


@pytest.mark.parametrize("key, expected", [("T#1", ("T", 1)), ("TR#12", ("TR", 12))])
def test_step_key_is_parsed(key, expected):
    assert tc.parse_step_key(key) == expected


@pytest.mark.parametrize("key", ["T#0", "T#01", "T", "t#1", "T#", None])
def test_malformed_step_key_returns_none(key):
    assert tc.parse_step_key(key) is None
