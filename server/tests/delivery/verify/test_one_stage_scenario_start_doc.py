"""F172-11: the scenario section of a one-stage test card's mention names the document its cases are written from."""
import pytest

from flowgate.delivery.verify.runs import service as runs

API = "http://testserver/flowgate/api/v1"
TS = "flowgate.v02test.0172.0020-TS"
START = "flowgate.v02test.0172.0001-R"
START_URL = f"GET {API}/document/{START}\n"
DOC = {"doc_id": TS, "project_id": "flowgate", "module": "v02test", "group_id": "flowgate.v02test.0172",
       "title": "scenario"}


def block(has_cases, locale="ko", **over):
    return runs._one_stage_scenario_block(API, TS, has_cases, locale, **over)


def mention(**over):
    return runs._build_test_run_mention(doc=DOC, api_base_url=API, raw_token="tok", locale="ko", specification=True,
                                        **over)


@pytest.fixture(autouse=True)
def empty_scenario(monkeypatch):
    """The TS the mention reads has no body yet: a card whose writer writes the cases itself."""
    monkeypatch.setattr(runs, "_read_doc_content_or_empty", lambda doc: "")


@pytest.mark.parametrize("locale", ["ko", "en", "ja"])
@pytest.mark.parametrize("has_cases", [False, True])
def test_start_document_address_is_in_the_section_once_and_nothing_else_moves(locale, has_cases):
    text = block(has_cases, locale, start_doc_id=START)

    assert text.count(START_URL) == 1
    rest = "".join(line for line in text.splitlines(keepends=True) if START_URL not in line)
    assert rest == block(has_cases, locale)


@pytest.mark.parametrize("locale", ["ko", "en", "ja"])
def test_start_document_address_sits_with_the_rejection_notice_too(locale):
    text = block(False, locale, rejected_report_id="flowgate.v02test.0172.0019-TSR", start_doc_id=START)

    assert text.count(START_URL) == 1
    assert "flowgate.v02test.0172.0019-TSR" in text


@pytest.mark.parametrize("has_cases", [False, True])
def test_no_start_document_leaves_the_section_as_it_was(has_cases):
    assert START not in block(has_cases, start_doc_id=None)
    assert block(has_cases, start_doc_id=None) == block(has_cases)
    assert block(has_cases, start_doc_id=TS) == block(has_cases)


def test_english_and_japanese_wording_leaks_no_korean():
    for locale in ("en", "ja"):
        line = next(row for row in block(False, locale, start_doc_id=START).splitlines() if START in row)
        assert not any("가" <= char <= "힣" for char in line), line


def test_one_stage_mention_carries_the_start_document_address_once_without_cases():
    text = mention(one_stage=True, start_doc_id=START)

    assert text.count(START_URL) == 1
    assert text.count(f"GET {API}/document/{START}") == 1


def test_one_stage_mention_without_a_start_document_is_what_it_was():
    assert mention(one_stage=True, start_doc_id=None) == mention(one_stage=True)
    assert START not in mention(one_stage=True)


def test_two_stage_mention_is_not_changed_by_a_start_document():
    assert mention(one_stage=False, start_doc_id=START) == mention(one_stage=False)
    assert START not in mention(one_stage=False, start_doc_id=START)
