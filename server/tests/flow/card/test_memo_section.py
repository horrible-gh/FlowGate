"""The "User memos" section the card's AI is given (``memos.memos.section`` / ``memo_section``): only the memos
turned on, in writing order, never longer than its limit."""
import pytest

from flowgate.flow.card.memos import memos
from testkit.fakes.flow_card import card_flow, card_project  # noqa: F401  (fixtures)
from testkit.seed import flow_graph


def memo(title, body="", ai_ref=True):
    return {"title": title, "body": body, "ai_ref": ai_ref}


def test_no_memo_turned_on_gives_no_section():
    assert memos.section([]) == ""
    assert memos.section([memo("Off", "body", ai_ref=False)]) == ""


def test_section_holds_the_turned_on_memos_in_order():
    text = memos.section([memo("Port", " 8080 "), memo("Skip", "x", ai_ref=False), memo("Style")])

    assert text == "## User memos\n---\n### Port\n8080\n\n### Style"


def test_section_that_fits_has_no_truncation_note():
    text = memos.section([memo(f"T{i}", "b" * 50) for i in range(5)], limit=1000)

    assert "Truncated" not in text and text.count("### ") == 5


def test_over_long_bodies_leave_titles_only_with_a_note():
    text = memos.section([memo("A", "a" * 400), memo("B", "b" * 400)], limit=400)

    assert len(text) <= 400
    assert "### A" in text and "### B" in text
    assert "a" * 400 not in text
    assert text.endswith("2 memo(s) shown by title only, 0 memo(s) left out.]")


def test_titles_that_do_not_fit_are_left_out_and_counted():
    text = memos.section([memo(f"Title {i:02d} " + "t" * 60) for i in range(20)], limit=600)

    assert len(text) <= 600
    assert "### Title 00" in text and "### Title 19" not in text
    assert "memo(s) left out.]" in text and "0 memo(s) left out" not in text


@pytest.mark.parametrize("limit", [10, 50, 200])
def test_section_is_never_longer_than_its_limit(limit):
    assert len(memos.section([memo("A" * 100, "b" * 1000)] * 3, limit=limit)) <= limit


def test_card_memo_section_reads_the_turned_on_memos_of_that_card(client, card_flow, admin_user):
    keys = flow_graph.save_draft(card_flow, admin_user, [flow_graph.card("a"), flow_graph.card("b")])["keys"]
    base = f"/api/v1/flows/{card_flow['group_id']}/nodes"
    for key, title, on in ((keys["a"], "Read me", True), (keys["a"], "Hidden", False), (keys["b"], "Other", True)):
        saved = client.post(f"{base}/{key}/memos", json={"title": title, "body": "text", "ai_ref": on})
        assert saved.status_code == 201, saved.text

    text = memos.memo_section(card_flow["group_id"], keys["a"], None)

    assert "### Read me" in text
    assert "Hidden" not in text and "Other" not in text
    assert memos.memo_section(card_flow["group_id"], None, "no-such-doc") == ""
