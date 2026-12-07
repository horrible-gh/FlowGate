"""Composition of a worker prompt: the caller's text is opaque and the task block closes every delivered prompt."""
import pytest

from flowgate.ai.prompt import terminal_prompt as terminal
from flowgate.ai.prompt.blocks.compose import compose
from flowgate.ai.prompt.mention import service

BASE = "http://testserver/flowgate/api/v1"
TOKEN = "tok-compose"
HEADERS = {"ko": "## \uc9c0\uae08 \ud560 \uc77c", "en": "## What to do now", "ja": "## \u4eca\u3084\u308b\u3053\u3068"}
# Caller-owned text: placeholders, a heading that looks like the task block, and non-English policy words.
OPAQUE = ("token={{token}}; {doc_id}; idempotency_key=unique\n"
          "## What to do now\nquoted heading only\n"
          "\uc0ac\uc6a9\uc790 \uc9c8\uc758 \ubc29\uce68 / \u539f\u6587 / \u2018quotes\u2019")


def section(text, header):
    start = text.index(f"## {header}\n---\n") + len(f"## {header}\n---\n")
    end = text.find("\n\n## ", start)
    return text[start:] if end < 0 else text[start:end]


# -- the caller's text -----------------------------------------------------------------------------------------

@pytest.mark.parametrize("locale", ["ko", "en", "ja"])
@pytest.mark.parametrize("kind", ["new", "edit", "review", "workflow"])
def test_caller_text_passes_through_compose_unchanged(kind, locale):
    text = compose([OPAQUE], kind=kind, locale=locale)

    body, spec = terminal.split(text)
    assert body == OPAQUE and spec["kind"] == kind
    assert terminal.finalize(text).startswith(OPAQUE + "\n\n" + HEADERS[locale])


@pytest.mark.parametrize("unanswered,can_write,before", [(False, False, []), (True, True, ["q_required"]),
                                                         (None, False, ["q_unknown"])])
def test_chat_facts_change_the_block_and_never_the_caller_text(unanswered, can_write, before):
    text = compose([OPAQUE], kind="chat", locale="en", unanswered=unanswered, can_write=can_write)

    body, spec = terminal.split(text)
    assert body == OPAQUE and spec["before"] == before
    assert ("commit" in spec["form"]) is can_write


def test_a_second_composition_over_a_composed_prompt_keeps_the_text_and_takes_the_new_kind():
    first = compose([OPAQUE], kind="new", locale="en")

    again = compose([first, "REJECTION"], kind="rework", locale="en")

    assert terminal.split(again)[0] == OPAQUE + "\n\nREJECTION"
    assert terminal.task_kind(again) == "rework"


# -- every builder ends its delivered prompt with the block ------------------------------------------------------------

EDIT = dict(action_scope="edit", parent_revision_no=3, parent_content_state="readable")
MENTION_EXTRAS = {"new": {}, "edit": EDIT, "first_write": dict(EDIT, first_write=True),
                  "rework": dict(EDIT, edit_reason="rejected"),
                  "preflight": dict(continuous=True, continuous_review_mode=True)}


def build(kind, locale, mention_args, token_rec, target_doc):
    if kind in MENTION_EXTRAS:
        return service.build_mention(**{**mention_args, **MENTION_EXTRAS[kind], "locale": locale})
    common = dict(token_rec=token_rec, target_doc=target_doc, raw_token=TOKEN, locale=locale)
    if kind == "review":
        return service.build_review_mention(api_base_url=BASE, **common)
    if kind == "workflow":
        return service.build_workflow_decision_mention(api_base_url=BASE, **common)
    if kind == "sequence":
        return service.build_sequence_edit_mention(api_base_url=BASE, sequence_items=None, **common)
    return service.build_work_plan_fill_mention(api_base_url="http://testserver", body={"steps": [], "quantities": {}},
                                                scope={}, **common)


@pytest.mark.parametrize("locale", ["ko", "en", "ja"])
@pytest.mark.parametrize("kind", ["new", "edit", "first_write", "rework", "preflight", "review", "workflow",
                                  "sequence", "work_plan"])
def test_delivered_prompt_ends_with_one_block_after_everything_carried_over(
        kind, locale, mention_args, token_rec, target_doc):
    prompt = build(kind, locale, mention_args, token_rec, target_doc)
    assert terminal.task_kind(prompt) == kind

    delivered = terminal.finalize(prompt + "\n\nCARRYOVER\nANSWERED-Q FOLLOW-UP")

    block = terminal.render(terminal.split(delivered)[1])
    lines = block.splitlines()
    assert delivered.endswith(block) and len(lines) == 5 and lines[0] == HEADERS[locale]
    body = delivered[:-len(block)].rstrip()
    assert body.endswith("ANSWERED-Q FOLLOW-UP") and body.count("CARRYOVER") == 1
    assert "flowgate-terminal-task" not in delivered
    assert terminal.finalize(delivered, locale=locale) == delivered


# -- the question guide and the turn-end addendum ------------------------------------------------------------------

@pytest.mark.parametrize("locale", ["ko", "ja", "en"])
@pytest.mark.parametrize("extra", [EDIT, dict(EDIT, edit_reason="rejected")])
def test_edit_mention_adds_the_turn_end_addendum_after_the_question_guide(mention_args, locale, extra):
    text = service.build_mention(**{**mention_args, **extra, "locale": locale})

    guide = section(text, "Clarification guide")
    canonical = mention_args["parent_canonical_doc_id"]
    assert f"POST {BASE}/q/{canonical}/questions" in guide
    assert f"{BASE}/help/items/question/register" in guide
    assert guide.index("will NOT auto re-invoke") > guide.index(f"POST {BASE}/q/{canonical}/questions")
    assert "background" in guide and "synchronously" in guide
    assert "do not ask interactive questions" in section(text, "Reminder")


@pytest.mark.parametrize("locale", ["ko", "ja", "en"])
@pytest.mark.parametrize("extra", [{}, dict(continuous=True)])
def test_new_and_unmanned_mentions_carry_no_turn_end_addendum(mention_args, locale, extra):
    text = service.build_mention(**{**mention_args, **extra, "locale": locale})

    assert "will NOT auto re-invoke" not in text
    assert ("## Continuous work" in text) is bool(extra)

