"""What stays inline in every worker mention: one help block, address-plus-pointer submissions, no Korean in en/ja."""
import re

import pytest

from flowgate.ai.prompt.mention import service
from flowgate.interaction.help import tree as help_tree

BASE = "http://testserver/flowgate/api/v1"
TOKEN = "tok-reduction"
KINDS = ["new", "decide", "sequence", "review"]
HANGUL = re.compile("[\uac00-\ud7a3]")


@pytest.fixture
def mentions(mention_args, token_rec, target_doc):
    """``make(kind, locale="en", **over)``: the text of one worker mention builder."""
    def make(kind, locale="en", **over):
        if kind == "new":
            return service.build_mention(**{**mention_args, "raw_token": TOKEN, "locale": locale, **over})
        build = {"decide": service.build_workflow_decision_mention, "sequence": service.build_sequence_edit_mention,
                 "review": service.build_review_mention}[kind]
        return build(token_rec=token_rec, target_doc=target_doc, api_base_url=BASE, raw_token=TOKEN, locale=locale,
                     **over)

    return make


def headers(text):
    return [line for line in text.splitlines() if line.startswith("## ")]


@pytest.mark.parametrize("locale", ["ko", "en", "ja"])
@pytest.mark.parametrize("kind", KINDS)
def test_every_worker_mention_carries_the_help_block_once(mentions, kind, locale):
    text = mentions(kind, locale)

    assert text.count("## Help\n") == 1
    block = text.split("## Help\n", 1)[1].split("\n\n", 1)[0]
    leaves = re.findall(rf"GET {re.escape(BASE)}/help/items/(\w+(?:/\w+)?)", block)
    assert all(leaf.split("/")[0] in help_tree.AREA_ORDER for leaf in leaves)
    assert leaves or kind != "new"
    assert f"Authorization: Bearer {TOKEN}" in block
    assert f"GET {BASE}/help\n" not in text and f"GET {BASE}/help?detail=true" not in text
    assert f"GET {BASE}/help/items/{{name}}" not in text


@pytest.mark.parametrize("kind", KINDS)
def test_help_block_sits_right_below_identity_and_guide(mentions, kind):
    found = headers(mentions(kind))

    assert found[0] == "## Document information" and found[1] == "## Clarification guide" and found[2] == "## Help"


def test_help_block_keeps_its_slot_in_continuous_mode(mentions):
    assert headers(mentions("new", continuous=True))[:3] == ["## Document information", "## Continuous work", "## Help"]


@pytest.mark.parametrize("locale", ["ko", "en", "ja"])
@pytest.mark.parametrize("kind", ["new", "review"])
def test_help_block_points_at_the_attachments_leaf(mentions, kind, locale):
    assert f"GET {BASE}/help/items/attachments/read" in mentions(kind, locale)


@pytest.mark.parametrize("kind", ["decide", "sequence"])
def test_calls_that_attach_nothing_carry_no_attachment_pointer(mentions, kind):
    assert f"{BASE}/help/items/attachments/" not in mentions(kind)


@pytest.mark.parametrize("kind", KINDS)
def test_standalone_doc_type_guide_section_is_gone(mentions, kind):
    text = mentions(kind, "ko")

    assert "## doc_type guide" not in text and "/help/doc_type" not in text


@pytest.mark.parametrize("kind", ["decide", "sequence"])
def test_decide_and_sequence_edit_point_at_the_doc_type_leaf_inline(mentions, kind):
    assert f"GET {BASE}/help/items/documents/doc_type" in mentions(kind)


@pytest.mark.parametrize("locale", ["ko", "en", "ja"])
def test_clarification_guide_keeps_the_address_and_drops_the_json_body(mentions, mention_args, locale):
    text = mentions("new", locale)

    assert f"POST {BASE}/q/{mention_args['parent_canonical_doc_id']}/questions" in text
    assert '"asker_kind"' not in text
    assert f"GET {BASE}/help/items/question" in text
    assert "Do NOT present choices" in text and "register a Q" in text


def test_review_phase_guide_keeps_the_address_and_drops_the_json_body(mentions):
    text = mentions("new", continuous=True, continuous_review_mode=True)

    assert "## Review phase" in text and "/questions" in text
    assert '"asker_kind"' not in text
    assert f"GET {BASE}/help/items/question" in text


def test_decide_submission_is_address_plus_pointer(mentions):
    text = mentions("decide")

    assert f"Submit the workflow decision: POST {BASE}/workflow/decide" in text
    assert f"GET {BASE}/help/items/submit" in text
    assert '"doc_class"' not in text and '"sequence"' not in text


def test_sequence_edit_submission_is_address_plus_pointer(mentions):
    text = mentions("sequence")

    assert f"Submit the sequence edit: PATCH {BASE}/workflow/sequence" in text
    assert f"GET {BASE}/help/items/submit" in text
    assert '"items"' not in text


def test_review_submission_is_address_plus_pointer_and_the_verdict_guide_stays(mentions):
    text = mentions("review")

    assert f"Submit your review: POST {BASE}/inbox" in text
    assert f"GET {BASE}/help/items/submit" in text
    assert '"action": "review"' not in text
    assert "## Verdict guide" in text and "verdict values:" in text
    for value in ("- pass", "- issues", "- hold"):
        assert value in text


def test_test_scenario_mention_points_at_the_authoring_guide_without_engine_recipes(mentions):
    text = mentions("new", head_type="TS")

    assert "## Engine recipes" not in text
    assert "help/items/authoring_guide/TS" in text


@pytest.mark.parametrize("locale", ["en", "ja"])
@pytest.mark.parametrize("kind", KINDS)
def test_english_and_japanese_mentions_leak_no_korean(mentions, kind, locale):
    for line in mentions(kind, locale).splitlines():
        if "\ubcc0\uacbd \ud30c\uc77c" in line:   # the parser-literal changed-files title is never translated
            continue
        if line.startswith("Canvas names:"):      # its example card titles are Korean in every locale
            continue
        assert not HANGUL.search(line), line
