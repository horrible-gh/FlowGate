"""The whole ``build_mention`` text of edits, rejection reworks and failing lookups, character for character.

Each case names what its text must and must not hold, so a case cannot silently stop taking its path.
The stored lines and how to read a failure: ``testkit/seed/mention_golden.py``.
"""
import pytest

from testkit.fakes.ai_prompt import store_reads  # noqa: F401  (fixture)
from testkit.seed.mention_golden import LOCALES, fixed_mentions, golden_world  # noqa: F401  (fixtures)

HUMAN = "## Human rejection (latest)"
REVIEW = "## Automated review feedback"
TEMPLATE = "## Document template"
REASON = "Golden rejection reason: the totals are wrong."
SHOWN_REVIEW = {"revision_no": 3, "verdict": "issues", "comment": "Golden shown comment."}
FINDINGS = [{"locus": "Summary", "note": "Too vague."}, "not a finding", {"note": "No locus given."}]


def plain(**over):
    return lambda world: world.edit_args(**over)


def edit_with_review_and_questions(world):
    world.questions()
    return world.edit_args(current_review={**SHOWN_REVIEW, "findings": FINDINGS}, self_check_notice=None)


def rejected(world, **over):
    return world.edit_args(edit_reason="rejected", **over)


def person_only(world):
    return rejected(world, rejection_target={"reason": REASON})


def review_only(world):
    world.review()
    return rejected(world, rejection_target=None, current_review=dict(SHOWN_REVIEW))


def person_and_review(world):
    world.review()
    return rejected(world, rejection_target={"reason": REASON, "rejection_id": "rej_golden", "review_id": 999},
                    current_review=dict(SHOWN_REVIEW))


def rejection_from_the_printed_review(world):
    row = world.review()
    return rejected(world, rejection_target={"reason": REASON, "review_id": row["id"]},
                    current_review=dict(SHOWN_REVIEW))


def empty_rejection_target(world):
    return rejected(world, rejection_target={}, current_review={"id": 5, **SHOWN_REVIEW})


def review_that_cannot_be_matched(world):
    return rejected(world, rejection_target={"reason": "  ", "rejection_id": 5},
                    current_review={"revision_no": 2, "verdict": "issues", "findings": "x"})


# case: (parent type, preparation, texts the mention holds, texts it does not hold)
CASES = {
    "E1": ("NR", plain(parent_content_state=None), ["## Revision instructions", "## Work scope"],
           ["content_state=", '"expected_revision"']),
    "E2": ("TR", edit_with_review_and_questions,
           [REVIEW, "- Unspecified location: No locus given.", "Round half to even.", "Who signs the release?",
            "Self-check: "], [HUMAN, "not a finding"]),
    "E3": ("T", plain(first_write=True), ["This document has no body yet", "/authoring_guide/T"],
           ["## Work instructions"]),
    "E4": ("TR", plain(first_write=True), ["Do the work of the instruction in the source first"], []),
    "E5": ("TS", plain(first_write=True, spec_rewrite=True), ["test_contract_version: 2", "/authoring_guide/TS"], []),
    "E6": ("TR", plain(redo=True), ["This card's earlier work was taken back"], []),
    "E7": ("DB", plain(), [TEMPLATE], [HUMAN, REVIEW]),
    "R1": ("TR", person_only, [HUMAN, REASON, '"rejection_response"'], [REVIEW, '"review_id"']),
    "R2": ("TR", review_only, [REVIEW, "Golden review comment.", '"review_id"'], [HUMAN]),
    "R3": ("TR", person_and_review, [HUMAN, REVIEW, "rej_golden", '"review_id": 999'], []),
    "R4": ("TR", rejection_from_the_printed_review, [REVIEW, '"review_id"'], [HUMAN, REASON]),
    "R5": ("TR", empty_rejection_target, [REVIEW, '"printed_review_id":5'], [HUMAN, '"rejection_id"']),
    "R6": ("TR", review_that_cannot_be_matched, [REVIEW, "Target revision: 2", '"rejection_response"'],
           [HUMAN, "Findings to address:", '"rejection_id"', '"printed_review_id"']),
}


@pytest.mark.parametrize("case", CASES)
def test_edit_mention_is_the_stored_text(golden_world, fixed_mentions, case):
    parent_type, prepare, holds, lacks = CASES[case]
    world = golden_world(parent_type)
    args = prepare(world)
    texts = {locale: world.build({**args, "locale": locale}) for locale in LOCALES}

    for text in texts.values():
        assert [part for part in holds if part not in text] == []
        assert [part for part in lacks if part in text] == []

    fixed_mentions({f"{case}.{locale}": world.masked(text) for locale, text in texts.items()})


def test_mention_with_a_failing_question_lookup_is_the_stored_text(golden_world, fixed_mentions, store_reads):
    world = golden_world("TR")
    world.questions()
    args = world.edit_args()
    assert "Round half to even." in world.build(args)
    store_reads.fail_question_context()
    texts = {locale: world.build({**args, "locale": locale}) for locale in LOCALES}

    for text in texts.values():
        assert "Round half to even." not in text and "## Reference documents" in text

    fixed_mentions({f"X1.{locale}": world.masked(text) for locale, text in texts.items()})


def test_mention_with_a_failing_template_lookup_is_the_stored_text(golden_world, fixed_mentions, store_reads):
    world = golden_world()
    args = world.args(head_type="DB")
    assert TEMPLATE in world.build(args)
    store_reads.fail_body_template()
    texts = {locale: world.build({**args, "locale": locale}) for locale in LOCALES}

    for text in texts.values():
        assert TEMPLATE not in text

    fixed_mentions({f"X2.{locale}": world.masked(text) for locale, text in texts.items()})


@pytest.mark.parametrize("case", ["E2", "R2"])
def test_same_edit_case_built_twice_gives_the_same_text(golden_world, case):
    parent_type, prepare, _holds, _lacks = CASES[case]
    world = golden_world(parent_type)
    args = prepare(world)

    assert world.masked(world.build(args)) == world.masked(world.build(args))
