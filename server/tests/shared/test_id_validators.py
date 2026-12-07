import pytest

from flowgate.shared import id_validators as v

GROUP = "flowgate.v02test.0144"


@pytest.mark.parametrize("value", ["flowgate", "my-project_1", "a"])
def test_project_id_valid_value_is_returned_unchanged(value):
    assert v.validate_project_id(value) == value


@pytest.mark.parametrize("value", ["", "Upper", "has space", "dot.ted", "slash/x"])
def test_project_id_invalid_value_is_rejected(value):
    with pytest.raises(ValueError, match="project_id format is invalid"):
        v.validate_project_id(value)


def test_project_id_none_is_rejected():
    with pytest.raises(ValueError, match="cannot be None"):
        v.validate_project_id(None)


@pytest.mark.parametrize("value", [GROUP, "flowgate.none.0001", "p.m-1_x.9999"])
def test_group_id_valid_value_is_returned_unchanged(value):
    assert v.validate_group_id(value) == value


@pytest.mark.parametrize("value", [
    "flowgate.v02test.144", "flowgate.v02test.01444", "flowgate.0144", "Flowgate.m.0001", GROUP + ".0001-T",
])
def test_group_id_invalid_value_is_rejected(value):
    with pytest.raises(ValueError, match="group_id format is invalid"):
        v.validate_group_id(value)


def test_group_id_none_is_rejected():
    with pytest.raises(ValueError, match="cannot be None"):
        v.validate_group_id(None)


@pytest.mark.parametrize("value", [GROUP + ".0052-TR", "flowgate.none.0001.0002-B", GROUP + ".0001-A1B2"])
def test_doc_id_valid_value_is_returned_unchanged(value):
    assert v.validate_doc_id(value) == value


@pytest.mark.parametrize("value", [
    GROUP, GROUP + ".0052", GROUP + ".0052-tr", GROUP + ".0052-TOOLONG", GROUP + ".52-T", GROUP + ".0052-1T",
])
def test_doc_id_invalid_value_is_rejected(value):
    with pytest.raises(ValueError, match="doc_id format is invalid"):
        v.validate_doc_id(value)


def test_doc_id_none_is_rejected():
    with pytest.raises(ValueError, match="cannot be None"):
        v.validate_doc_id(None)
