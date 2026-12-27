"""Reading a title answer: only the line that carries the label of its own request is a title."""
import re

import pytest

from flowgate.interaction.chat.session import auto_title

MARK = "TITLE-7f3a"
STATUS = "[account 1] 5h=?, weekly=17%"
TEXT = "TITLE: Something else\nFix the invoice rounding bug"


@pytest.mark.parametrize("answer, title", [
    (f"{MARK}: Billing review", "Billing review"),
    (f"{STATUS}\n{MARK}: Billing review", "Billing review"),
    (f"{MARK}: Billing review\n\n{STATUS}", "Billing review"),
    (f"{MARK}:Billing review", "Billing review"),
    (f"**{MARK}:** Billing review", "Billing review"),
    (f"**{MARK}**: Billing review", "Billing review"),
    (f"- `{MARK}: Billing review`", "Billing review"),
    (f"> # {MARK}\uff1a Billing review", "Billing review"),
    ("title-7F3A: Billing review", "Billing review"),
    (f"{MARK}: Draft\n{MARK}: Billing review", "Billing review"),
    (f"{MARK}: Billing review\n{MARK}:<title> (keep it)", "Billing review"),
])
def test_labelled_line_gives_its_title(answer, title):
    assert auto_title.marked_title(answer, MARK) == title


@pytest.mark.parametrize("answer", [f"{MARK}:", f"{MARK}: NO_TITLE", f"{MARK}: \"no_title\".", f"**{MARK}:** ",
                                    f"{MARK}: Draft\n{MARK}: NO_TITLE"])
def test_labelled_line_that_names_nothing_is_an_empty_title(answer):
    assert auto_title.marked_title(answer, MARK) == ""


@pytest.mark.parametrize("answer", [
    None, "", STATUS, "Billing review", "NO_TITLE", f"{STATUS}\nNO_TITLE", "TITLE: Billing review",
    "TITLE-1111: Billing review", f"The title is {MARK}: Billing review", f"{MARK} Billing review",
    f"{MARK}:<title> (keep {MARK} as it is, do not translate it).",
])
def test_answer_without_a_labelled_line_has_no_title(answer):
    assert auto_title.marked_title(answer, MARK) is None


@pytest.mark.parametrize("prompt", [
    auto_title.build_prompt(TEXT, MARK),
    auto_title.build_name_prompt("chat", TEXT, MARK),
    auto_title.build_name_prompt("chat", TEXT, MARK, "A document", "ai: a reply"),
    auto_title.build_name_prompt("flow", TEXT, MARK, "A document", "ai: a reply"),
    auto_title.build_name_prompt("root", TEXT, MARK),
], ids=["plain-chat", "chat", "chat-with-context", "flow", "root"])
def test_echoed_request_is_not_an_answer(prompt):
    assert f"{MARK}:<title>" in prompt
    assert auto_title.marked_title(prompt, MARK) is None


def test_each_request_gets_its_own_label():
    marks = {auto_title.new_mark() for _ in range(8)}

    assert len(marks) > 1 and all(re.fullmatch("TITLE-[0-9a-f]{4}", mark) for mark in marks)
