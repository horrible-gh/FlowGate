"""Question guidance of the workflow-decision mention, and the identity warning of a report predecessor."""
import pytest

from flowgate.ai.prompt.mention import service

BASE = "http://testserver/flowgate/api/v1"
TOKEN = "tok-decision"
WARNINGS = {
    "ko": ("\uc774 \uc815\ubcf4\ub294 \uc55e \ubb38\uc11c(\ucc38\uace0\uc6a9)\uc774\uba70 \uc9c0\uae08 \uc791\uc131\ud560 "
           "\ubb38\uc11c\uc758 \uc2e0\uc6d0\uc774 \uc544\ub2d9\ub2c8\ub2e4. \uc2e4\uc81c\ub85c \uc81c\ucd9c\ud560 "
           "\ubb38\uc11c \ud0c0\uc785\uc740 \uc544\ub798 next_type\uc744 \ub530\ub974\uc2ed\uc2dc\uc624."),
    "ja": ("\u3053\u306e\u60c5\u5831\u306f\u524d\u306e\u6587\u66f8\uff08\u53c2\u7167\u7528\uff09\u306e\u3082\u306e\u3067"
           "\u3042\u308a\u3001\u73fe\u5728\u4f5c\u6210\u3059\u308b\u6587\u66f8\u306e\u8b58\u5225\u60c5\u5831\u3067\u306f"
           "\u3042\u308a\u307e\u305b\u3093\u3002\u5b9f\u969b\u306b\u63d0\u51fa\u3059\u308b\u6587\u66f8\u30bf\u30a4\u30d7"
           "\u306f\u3001\u4e0b\u306e next_type \u306b\u5f93\u3063\u3066\u304f\u3060\u3055\u3044\u3002"),
    "en": ("This information identifies the preceding document for reference; it is not the identity of the "
           "document you are writing now. Follow next_type below for the document type to submit."),
}
MISSING_CONTEXT = "Explain what context is missing so the user can clarify it"


@pytest.fixture
def decide(token_rec, target_doc):
    """``decide(locale, **flags)``: the workflow-decision mention of the Flow's document."""
    def build(locale="ko", **flags):
        return service.build_workflow_decision_mention(token_rec=token_rec, target_doc=target_doc, api_base_url=BASE,
                                                       raw_token=TOKEN, locale=locale, **flags)

    return build


def test_decision_mention_embeds_the_question_post_on_its_own_document(decide, target_doc):
    text = decide("ko")

    assert f"POST {BASE}/q/{target_doc['doc_id']}/questions" in text
    assert f"Authorization: Bearer {TOKEN}" in text
    assert "register a Q" in text


def test_decision_mention_repeats_the_question_address_in_a_bottom_reminder(decide, target_doc):
    text = decide("ko")

    assert "## Reminder" in text
    assert text.count(f"q/{target_doc['doc_id']}/questions") >= 2


def test_decision_guide_follows_the_locale_with_no_english_fixed_sentence(decide):
    texts = {locale: decide(locale) for locale in ("ko", "ja", "en")}

    assert "\ucd94\uce21\ud558\uac70\ub098 \uac00\uc815\uc73c\ub85c \uc9c4\ud589\ud558\uc9c0 \ub9c8\uc2ed\uc2dc\uc624" in texts["ko"]
    assert "\u63a8\u6e2c\u305b\u305a" in texts["ja"]
    assert "do NOT guess and do NOT proceed on assumptions" in texts["en"]
    assert not any(MISSING_CONTEXT in text for text in texts.values())


def test_continuous_decision_replaces_the_question_guide_with_the_unmanned_block(decide):
    text = decide("ko", continuous=True)

    assert "\ubb34\uc778(UNMANNED)" in text
    assert "register a Q" not in text and "/questions" not in text


def test_continuous_review_decision_keeps_the_pre_flight_review_block(decide):
    text = decide("ko", continuous=True, continuous_review_mode=True)

    assert "\uc0ac\uc804 \uac80\ud1a0 \ub2e8\uacc4" in text
    assert MISSING_CONTEXT not in text


def new_mention(args, predecessor_type, *, locale="ko", **over):
    """A new hand-off of ``args`` whose predecessor document has ``predecessor_type`` (None: no override)."""
    named = {} if predecessor_type is None else dict(
        head_doc_type=predecessor_type, head_doc_number=f"{predecessor_type}0001", head_doc_title="predecessor")
    return service.build_mention(**{**args, "head_type": "T", "locale": locale, **named, **over})


@pytest.mark.parametrize("predecessor_type", ["TR", "NR", "TSR", "TR2"])
def test_report_predecessor_adds_the_identity_warning(mention_args, predecessor_type):
    text = new_mention(mention_args, predecessor_type)

    assert f"\ntype: {predecessor_type}\n" in text
    assert WARNINGS["ko"] in text and "next_type: T" in text


@pytest.mark.parametrize("predecessor_type", ["N", "T", "TS", "R"])
def test_instruction_predecessor_adds_no_identity_warning(mention_args, predecessor_type):
    assert WARNINGS["ko"] not in new_mention(mention_args, predecessor_type)


def test_first_step_without_a_predecessor_override_has_no_warning(mention_args):
    text = new_mention(mention_args, None)

    assert "\ntype: T\n" in text and WARNINGS["ko"] not in text


def test_edit_ignores_the_predecessor_override(mention_args):
    text = new_mention(mention_args, "TR", action_scope="edit", parent_revision_no=3, parent_content_state="readable")

    assert "\ntype: T\n" in text and WARNINGS["ko"] not in text


@pytest.mark.parametrize("locale", ["ko", "ja", "en"])
def test_identity_warning_follows_the_locale(mention_args, locale):
    text = new_mention(mention_args, "TR", locale=locale)

    assert WARNINGS[locale] in text
    assert not any(warning in text for other, warning in WARNINGS.items() if other != locale)
