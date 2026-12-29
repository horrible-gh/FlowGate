"""``build_mention`` for a card that runs again after its work was taken back: do the work in the source again."""
import pytest

from flowgate.ai.prompt import terminal_prompt
from flowgate.ai.prompt.mention import service


def build(args, **over):
    return service.build_mention(**{**args, **over})


def edit(args, **over):
    return build(args, action_scope="edit", parent_revision_no=3, parent_content_state="readable", **over)


def test_redo_asks_for_the_work_in_the_source_and_a_new_report(mention_args):
    text = edit(mention_args, redo=True, locale="en")

    body = text.split("## Work instructions\n---\n", 1)[1].split("\n\n## ", 1)[0]
    assert "earlier work was taken back and is not in the source any more" in body
    assert "Do the work of the instruction in the source again" in body and "write the report anew" in body
    assert "## Revision instructions" not in text and "Revise the existing document" not in text
    assert terminal_prompt.task_kind(text) == "redo"


@pytest.mark.parametrize("extra", [{"first_write": True}, {"edit_reason": "rejected"}])
def test_redo_changes_no_first_write_and_no_rejection(mention_args, extra):
    assert edit(mention_args, redo=True, locale="en", **extra) == edit(mention_args, locale="en", **extra)


def test_redo_is_ignored_by_a_new_mention(mention_args):
    assert build(mention_args, redo=True, locale="en") == build(mention_args, locale="en")
