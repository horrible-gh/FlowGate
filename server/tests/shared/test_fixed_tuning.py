from flowgate.shared import fixed_tuning

NAME = "FLOWGATE_TEST_TUNING_VALUE"


def test_override_is_returned_in_a_test_run(monkeypatch):
    monkeypatch.setenv("TESTING", "1")
    monkeypatch.setenv(NAME, "7")
    assert fixed_tuning.override(NAME) == "7"


def test_unset_variable_gives_none(monkeypatch):
    monkeypatch.setenv("TESTING", "1")
    monkeypatch.delenv(NAME, raising=False)
    assert fixed_tuning.override(NAME) is None


def test_override_is_ignored_outside_a_test_run(monkeypatch):
    monkeypatch.setenv("TESTING", "0")
    monkeypatch.setenv(NAME, "7")
    assert fixed_tuning.override(NAME) is None
