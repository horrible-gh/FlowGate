"""The card form of ``build_mention``: the whole body and work record with the card switch on in the test only.

A card mention falls back to the legacy text without an error, so every card case asserts that its record holds
``mention``. The stored lines and how to read a failure: ``testkit/seed/mention_golden.py``.
"""
import pytest

from flowgate.ai.prompt import terminal_prompt
from testkit.fakes.ai_prompt import card_rollout  # noqa: F401  (fixture)
from testkit.seed.mention_golden import LOCALES, fixed_mentions, golden_world  # noqa: F401  (fixtures)

REASON = "Golden rejection reason: the totals are wrong."


def new_card(world):
    world.head("N")
    node, held = world.cards()
    extra = world.document("N", 103, "Background")["doc_id"]
    world.policy("qa")
    raw, record = world.token("new")
    return world.args(
        raw_token=raw, card_token_rec=record, head_type="N", head_doc_type="T", head_doc_number="T0001",
        head_doc_title="Plan", head_canonical_doc_id=held["instruction"],
        ref_doc_ids=[extra, world.doc_id, "", extra], card_node={"node_key": node["node_key"], "title": node["label"]})


def report_rework(world):
    world.questions()
    world.review()
    raw, record = world.token("edit")
    return world.edit_args(
        raw_token=raw, card_token_rec=record, edit_reason="rejected",
        rejection_target={"reason": REASON, "rejection_id": "rej_golden", "review_id": 999},
        current_review={"revision_no": 3, "verdict": "issues"})


def instruction_first_write(world):
    raw, record = world.token("edit")
    return world.edit_args(raw_token=raw, card_token_rec=record, first_write=True, head_type="T")


def new_design_card(world):
    world.head("DB")
    raw, record = world.token("new")
    return world.args(raw_token=raw, card_token_rec=record, head_type="DB")


def in_card_locale(locale):
    return {"locale": "ko", "card_locale": locale}


def in_locale(locale):
    return {"locale": locale}


# case: (parent type, preparation, language arguments, (record value, text it holds) pairs)
CASES = {
    "K1": ("T", new_card, in_card_locale,
           [("card_ref", "Golden work"), ("reference_doc_ids", "0103-N"), ("materials", "Golden qa policy")]),
    "K2": ("TR", report_rework, in_locale,
           [("rejection_ref", "rejection_id=rej_golden, review_id=999"), ("materials", REASON),
            ("materials", "Golden review comment."), ("materials", "Round half to even."), ("self_check", "Self-check")]),
    "K3": ("T", instruction_first_write, in_locale, [("help_more", "authoring_guide/T")]),
    "K4": ("T", new_design_card, in_locale, [("help_first", "design_template/DB")]),
}


def card_values(text: str, locale: str) -> dict:
    record = terminal_prompt.split(text)[1]
    assert "mention" in record, "the card mention fell back to the legacy text"
    assert record["locale"] == locale
    return record["mention"]["values"]


@pytest.mark.parametrize("case", CASES)
def test_card_mention_is_the_stored_text(golden_world, fixed_mentions, card_rollout, case):
    parent_type, prepare, language, expected = CASES[case]
    world = golden_world(parent_type)
    args = prepare(world)
    texts = {}
    for locale in LOCALES:
        texts[locale] = world.build({**args, **language(locale)})
        values = card_values(texts[locale], locale)
        assert [(key, part) for key, part in expected if part not in (values.get(key) or "")] == []

    assert "mention_rollout" in card_rollout.reads
    fixed_mentions({f"{case}.{locale}": world.masked(text) for locale, text in texts.items()})


@pytest.mark.parametrize("over", [
    {"head_type": "TS"}, {"head_type": "TSR"}, {"head_type": "WP"}, {"continuous": True}, {"action_scope": "read"},
], ids=["scenario", "scenario_report", "work_plan", "continuous", "read_scope"])
def test_mention_outside_the_card_form_never_reads_the_switch(golden_world, card_rollout, over):
    world = golden_world()
    args = new_card(world)
    card_rollout.reads.clear()

    text = world.build({**args, **over})

    assert "mention_rollout" not in card_rollout.reads
    assert "mention" not in terminal_prompt.split(text)[1]
    world.build(args)
    assert "mention_rollout" in card_rollout.reads


@pytest.mark.parametrize("case", ["K1", "K2"])
def test_same_card_case_with_a_new_token_gives_the_same_text(golden_world, card_rollout, case):
    parent_type, prepare, language, _expected = CASES[case]
    world = golden_world(parent_type)
    args = prepare(world) | language("en")
    first = world.build(args)
    raw, record = world.token(args.get("action_scope", "new"))
    second = world.build({**args, "raw_token": raw, "card_token_rec": record})

    card_values(first, "en")
    card_values(second, "en")
    assert first != second
    assert world.masked(first) == world.masked(second)
