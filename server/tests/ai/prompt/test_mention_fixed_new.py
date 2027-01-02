"""The whole ``build_mention`` text of new hand-offs and continuous runs, character for character.

Each case names what its text must and must not hold, so a case cannot silently stop taking its path.
The stored lines and how to read a failure: ``testkit/seed/mention_golden.py``.
"""
import pytest

from flowgate.account.settings.system import source_mode
from testkit.fakes.ai_prompt import task_names  # noqa: F401  (fixture)
from testkit.seed.mention_golden import LOCALES, fixed_mentions, golden_world  # noqa: F401  (fixtures)

CRUD = "## Remote project source CRUD"
TEMPLATE = "## Document template"
POST = "## Artifact registration"


def unknown_next_step(world, request):
    return world.args(head_type="")


def new_investigation(world, request):
    request.getfixturevalue("clock")
    _node, held = world.cards()
    talk, empty = world.conversations()
    report = held["report"]
    return world.args(head_type="N", head_doc_type="T", head_doc_number="T0001", head_doc_title="Plan",
                      head_canonical_doc_id=held["instruction"], ref_doc_ids=[report, report, "", talk, empty],
                      card_token_rec={"issued_to": world.user["user_id"]})


def after_a_report_with_local_source(world, request):
    source_mode.set_project_mode("golden", "local")
    return world.args(head_type="T", head_status="in_progress", head_doc_type="TR")


def new_scenario_without_flow_and_token(world, request):
    return world.args(head_type="TS", group_id="", raw_token="")


def new_design(world, request):
    return world.args(head_type="DB")


def new_report_with_every_policy(world, request):
    return world.args(card_token_rec=world.policy("qa", "report", "test"), self_check_notice=None)


def policy_without_a_question_policy(world, request):
    return world.args(card_token_rec=world.policy("report"), self_check_notice="Self-check: fixed")


def continuous_run(world, request):
    return world.args(continuous=True, card_token_rec=world.policy("qa"))


def preflight_review(head_type):
    return lambda world, request: world.args(continuous=True, continuous_review_mode=True, head_type=head_type)


# case: (preparation, texts the mention holds, texts it does not hold)
CASES = {
    "N1": (unknown_next_step, ["<Sequence undecided>", POST], [TEMPLATE, "next_type_detail"]),
    "N2": (new_investigation, ["\ncard: ", "--- turn 2 [Bob]", "## Work scope"], []),
    "N3": (after_a_report_with_local_source, ["<In progress: T>", "doc_number: T0101"], [CRUD, "\ncard: "]),
    "N4": (new_scenario_without_flow_and_token, ["/authoring_guide/TS"], [CRUD]),
    "N5": (new_design, [TEMPLATE], ["## Work scope"]),
    "N6": (new_report_with_every_policy, ["Golden qa policy", "Golden test policy", "Self-check: "], []),
    "N7": (policy_without_a_question_policy, ["Golden report policy", "Self-check: fixed"], ["Golden qa policy"]),
    "C1": (continuous_run, ["## Continuous work", "Golden qa policy", POST], ["## Clarification guide"]),
    "C2": (preflight_review("N"), ["do NOT create it yet"], [POST, "## Work scope"]),
    "C3": (preflight_review(""), ["<Sequence undecided>"], [POST, "next_type_detail"]),
    "C4": (preflight_review("DB"), ["do NOT create it yet"], [POST, TEMPLATE]),
}


@pytest.mark.parametrize("case", CASES)
def test_new_hand_off_mention_is_the_stored_text(golden_world, fixed_mentions, request, case):
    prepare, holds, lacks = CASES[case]
    world = golden_world()
    args = prepare(world, request)
    texts = {locale: world.build({**args, "locale": locale}) for locale in LOCALES}

    for text in texts.values():
        assert [part for part in holds if part not in text] == []
        assert [part for part in lacks if part in text] == []

    fixed_mentions({f"{case}.{locale}": world.masked(text) for locale, text in texts.items()})


def test_unsupported_locale_mention_is_the_stored_text(golden_world, fixed_mentions, request):
    world = golden_world()
    args = after_a_report_with_local_source(world, request)

    fixed_mentions({f"U1.{locale}": world.masked(world.build({**args, "locale": locale})) for locale in ("zh", "EN")})


def test_task_names_request_mention_is_the_stored_text(golden_world, fixed_mentions, task_names):
    world = golden_world()
    texts = {locale: world.build(world.args(locale=locale)) for locale in (*LOCALES, "zh")}

    for locale, text in texts.items():
        assert f"Golden task names request ({locale}, new)" in text

    fixed_mentions({f"U2.{locale}": world.masked(text) for locale, text in texts.items()})


@pytest.mark.parametrize("case", ["N2", "N6"])
def test_same_new_case_built_twice_gives_the_same_text(golden_world, request, case):
    world = golden_world()
    args = CASES[case][0](world, request)

    assert world.masked(world.build(args)) == world.masked(world.build(args))
