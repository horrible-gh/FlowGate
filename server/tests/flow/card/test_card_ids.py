"""Display ids of Flows and cards (``identity.card_ids``): ``F77``, ``F77-12``, ``#12`` and the longer forms."""
import pytest

from flowgate.flow.card.identity import card_ids


def test_flow_and_card_display_ids_come_from_the_group_number():
    assert card_ids.flow_label("flowgate.v02test.0077") == "F77"
    assert card_ids.flow_ref("flowgate.v02test.0077") == {
        "flow_no": 77, "label": "F77", "module_ref": "v02test.F77", "full": "flowgate.v02test.F77"}
    assert card_ids.card_ref("flowgate.v02test.0077", 12) == {
        "card_no": 12, "local": "#12", "short": "F77-12", "module_ref": "v02test.F77-12",
        "full": "flowgate.v02test.F77-12"}


@pytest.mark.parametrize("group_id", [None, "", "flowgate.0077", "flowgate.v02test.x77", "..0077"])
def test_group_id_without_a_group_number_has_no_display_id(group_id):
    assert card_ids.flow_label(group_id) is None
    assert card_ids.flow_ref(group_id) is None
    assert card_ids.card_ref(group_id, 3) is None


def test_card_without_a_number_has_no_display_id():
    assert card_ids.card_ref("flowgate.v02test.0077", None) is None


def test_dotted_project_keeps_its_dots():
    assert card_ids.split_group_id("a.b.mod.0005") == ("a.b", "mod", 5)


@pytest.mark.parametrize("text, expected", [
    ("F77", card_ids.ParsedRef(flow_no=77)),
    ("f0077-012", card_ids.ParsedRef(flow_no=77, card_no=12)),
    ("v02test.F77-12", card_ids.ParsedRef(flow_no=77, card_no=12, module="v02test")),
    ("flowgate.v02test.F77-12", card_ids.ParsedRef(flow_no=77, card_no=12, project="flowgate", module="v02test")),
    ("#12", card_ids.ParsedRef(flow_no=None, card_no=12)),
    (" 77 ", card_ids.ParsedRef(flow_no=77, bare=True)),
])
def test_typed_ids_are_parsed(text, expected):
    parsed = card_ids.parse(text)

    assert parsed == expected
    assert parsed.kind == ("card" if expected.card_no is not None else "flow")


@pytest.mark.parametrize("text", [None, "", "F0", "F7-0", "F77-", "G77", "flowgate.v02test.0077",
                                  "a.b.c.F1", "F" + "1" * 10, "x" * 301])
def test_text_that_is_no_typed_id_is_not_parsed(text):
    assert card_ids.parse(text) is None


def test_bare_and_local_forms_can_be_refused():
    assert card_ids.parse("77", allow_bare=False) is None
    assert card_ids.parse("#3", allow_local=False) is None


def test_keys_are_compared_without_case():
    assert card_ids.same_key("FlowGate", "flowgate")
    assert card_ids.same_key(None, "")
    assert not card_ids.same_key("v02", "v03")
