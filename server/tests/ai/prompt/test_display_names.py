"""How AI-facing text names a Flow or a card: number and name together, stored ids kept for API calls."""
import pytest

from flowgate.ai.prompt import display_names, invoke_mention
from flowgate.ai.prompt.blocks.blocks import cards

BASE = "http://testserver/flowgate/api/v1"
CARD_REF = {"card_no": 12, "local": "#12", "short": "F77-12", "module_ref": "v02test.F77-12",
            "full": "flowgate.v02test.F77-12"}


@pytest.mark.parametrize("group_id,title,expected", [
    ("flowgate.v02test.0068", "Git", "F68(Git)"),
    ("flowgate.v02test.0077", "  I\nD ", "F77(I D)"),
    ("flowgate.v02test.10000", "x", "F10000(x)"),
    ("flowgate.v02test.0077", None, "F77"),
    ("flowgate.v02test.0077", "   ", "F77"),
    ("not-a-group", "x", None),
    (None, "x", None),
])
def test_flow_name_joins_number_and_name(group_id, title, expected):
    assert display_names.flow_name(group_id, title) == expected


@pytest.mark.parametrize("card_ref,title,expected", [
    (CARD_REF, "Sidebar", "F77-12(Sidebar)"),
    (CARD_REF, "", "F77-12"),
    (CARD_REF, None, "F77-12"),
    (CARD_REF, "two\nlines", "F77-12(two lines)"),
    (None, "unnumbered", None),
    ({}, "unnumbered", None),
])
def test_card_name_uses_the_short_card_id_and_title(card_ref, title, expected):
    assert display_names.card_name(card_ref, title) == expected


def test_bound_flow_line_keeps_the_stored_id_and_adds_display_ids():
    line = display_names.bound_flow_line("flowgate.v02test.0068", "Git")

    assert line == "Bound flow_id: flowgate.v02test.0068 = F68(Git) (full id flowgate.v02test.F68)."


def test_bound_flow_line_without_a_title_names_the_number_only():
    line = display_names.bound_flow_line("flowgate.v02test.0068", None)

    assert line == "Bound flow_id: flowgate.v02test.0068 = F68 (full id flowgate.v02test.F68)."


def test_bound_flow_line_of_an_id_without_group_number_gives_the_stored_id_only():
    assert display_names.bound_flow_line("odd", "x") == "Bound flow_id: odd."


def test_naming_rule_says_number_with_name_and_keeps_api_ids():
    rule = display_names.NAMING_RULE

    assert "F68(" in rule and "F77-12(card title)" in rule
    assert "0068" in rule and "document id alone" in rule
    assert "node_key" in rule and "doc_id" in rule and "flow_id/group_id" in rule
    assert display_names.DOCUMENT_RULE in rule


def test_document_rule_forbids_document_numbers_in_replies():
    rule = display_names.DOCUMENT_RULE

    assert "0061-T" in rule and "0061-TR" in rule and "T0061" in rule
    assert "the server rejects those" in rule


def test_graph_state_read_carries_display_ids_next_to_stored_ids():
    text = cards.graph_state_read(BASE)

    assert text.startswith("[Bound Graph state read]\n")
    assert text.endswith(cards.DISPLAY_IDS)
    for field in ("flow_name", "card_name", "card_ref", "F77-12(card title)", "node_key", "doc_id", "flow_id"):
        assert field in cards.DISPLAY_IDS
    assert display_names.DOCUMENT_RULE in cards.DISPLAY_IDS


def test_chat_mention_names_the_bound_flow_and_carries_the_naming_rule(flow, conversation, admin_user):
    gid = flow["group_id"]
    project_key, module_key, number = gid.rsplit(".", 2)
    expected = f"Bound flow_id: {gid} = F{int(number)}(Billing) (full id {project_key}.{module_key}.F{int(number)})."

    text = invoke_mention.build_conversation_mention(
        doc_id=conversation["doc_id"], project=flow["project_id"], module=module_key, group_name=gid,
        raw_token="not-a-real-token", token_id="tok-names", api_base_url=BASE, user_id=admin_user["user_id"],
        source_access="read")

    assert expected in text
    assert display_names.NAMING_RULE in text
    assert "Read cards/state help to discover node keys when needed." in text
    assert f"{BASE}/list/groups/<group_id>" in text
    assert "(flow_label F77, flow_name F77(name))" in text
