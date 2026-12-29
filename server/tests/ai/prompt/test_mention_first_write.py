"""``build_mention`` for the first write of an empty document: a work report does the work in the source first."""
import pytest

from flowgate.ai.prompt import terminal_prompt
from flowgate.ai.prompt.mention import service


def build(args, **over):
    return service.build_mention(**{**args, **over})


def edit(args, **over):
    return build(args, action_scope="edit", parent_revision_no=3, parent_content_state="readable", **over)


def section(text, header):
    """The body of one ``## header`` section (up to the next blank-line-and-heading)."""
    start = text.index(f"## {header}\n---\n") + len(f"## {header}\n---\n")
    end = text.find("\n\n## ", start)
    return text[start:] if end < 0 else text[start:end]


def test_first_write_names_the_empty_document_and_keeps_its_header(mention_args):
    text = edit(mention_args, first_write=True, locale="en")

    body = section(text, "Writing instructions")
    assert "This document has no body yet: this is its first write, not a revision" in body
    assert "Keep the document's existing header (front matter) as it is" in body
    assert "## Revision instructions" not in text
    assert terminal_prompt.task_kind(text) == "first_write"


def test_first_write_of_a_work_report_asks_for_the_work_in_the_source_first(mention_args):
    text = edit(mention_args, first_write=True, parent_type="TR", locale="en")

    body = section(text, "Work instructions")
    assert body.index("Do the work of the instruction in the source first") < body.index("Then write the report")
    assert "Writing only the document does not complete the card" in body
    assert "need no source change, say so in the report" in body
    assert "This document has no body yet" in body and "existing header (front matter) as it is" in body
    assert "## Writing instructions" not in text and "## Revision instructions" not in text
    assert terminal_prompt.task_kind(text) == "first_work"


@pytest.mark.parametrize("parent_type", ["N", "NR", "T", "D"])
def test_first_write_of_any_other_document_asks_for_the_document_only(mention_args, parent_type):
    text = edit(mention_args, first_write=True, parent_type=parent_type, locale="en")

    assert "## Work instructions" not in text and "## Writing instructions" in text
    assert terminal_prompt.task_kind(text) == "first_write"


def test_spec_rewrite_requires_the_contract_declaration(mention_args):
    body = section(edit(mention_args, first_write=True, spec_rewrite=True, parent_type="TS", locale="en"),
                   "Writing instructions")

    assert "declare `test_contract_version: 2` in the header" in body
    assert "Write it as a specification TS" in body


def test_first_write_is_ignored_by_a_new_mention(mention_args):
    assert build(mention_args, first_write=True, locale="en") == build(mention_args, locale="en")
