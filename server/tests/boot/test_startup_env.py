"""startup_env: the values saved on the System > Server start settings screen, applied when the server starts."""
import os
import stat

import pytest

import startup_env


def test_path_is_the_explicit_file_of_the_environment(startup_env_file):
    assert startup_env.path() == startup_env_file


def test_nothing_is_read_from_a_file_that_does_not_exist(startup_env_file):
    assert startup_env.read() == {}


def test_written_values_are_read_back(startup_env_file):
    startup_env.write({"FLOWGATE_PORT": "9001", "FLOWGATE_BIND_HOST": "127.0.0.1"})

    assert startup_env.read() == {"FLOWGATE_PORT": "9001", "FLOWGATE_BIND_HOST": "127.0.0.1"}


def test_file_lists_keys_in_order_under_a_header_comment(startup_env_file):
    startup_env.write({"B_KEY": "2", "A_KEY": "1"})

    lines = startup_env_file.read_text(encoding="utf-8").splitlines()
    assert lines[0].startswith("# Written by FlowGate")
    assert lines[1:] == ["A_KEY=1", "B_KEY=2"]


@pytest.mark.skipif(os.name == "nt", reason="file modes are not kept on Windows")
def test_file_is_readable_by_its_owner_only(startup_env_file):
    startup_env.write({"SECRET": "value"})

    assert stat.S_IMODE(startup_env_file.stat().st_mode) == 0o600


def test_write_replaces_the_whole_file(startup_env_file):
    startup_env.write({"OLD": "1"})
    startup_env.write({"NEW": "2"})

    assert startup_env.read() == {"NEW": "2"}


def test_write_leaves_no_temporary_file_behind(startup_env_file):
    startup_env.write({"A": "1"})

    assert [path.name for path in startup_env_file.parent.iterdir()] == [startup_env_file.name]


def test_write_creates_the_missing_folder(startup_env_file):
    assert not startup_env_file.parent.exists()

    startup_env.write({"A": "1"})

    assert startup_env_file.is_file()


@pytest.mark.parametrize("values", [{"KEY": "two\nlines"}, {"KEY": "return\rvalue"}, {"A=B": "1"}, {" ": "1"}, {"": "1"}])
def test_unusable_value_is_refused_and_nothing_is_written(startup_env_file, values):
    with pytest.raises(ValueError):
        startup_env.write(values)

    assert not startup_env_file.exists()


def test_read_skips_comments_blank_lines_and_lines_without_equal_sign(startup_env_file):
    startup_env_file.parent.mkdir()
    startup_env_file.write_text("# comment\n\nNO_EQUAL\n  SPACED = padded value  \nTWO=a=b\n=novalue\n", encoding="utf-8")

    assert startup_env.read() == {"SPACED": "padded value", "TWO": "a=b"}


def test_update_merges_changes_and_removes_keys_set_to_none(startup_env_file):
    startup_env.write({"KEEP": "1", "CHANGE": "old", "DROP": "x"})

    saved = startup_env.update({"CHANGE": "new", "ADD": "2", "DROP": None, "ABSENT": None})

    assert saved == {"KEEP": "1", "CHANGE": "new", "ADD": "2"}
    assert startup_env.read() == saved


def test_apply_puts_saved_values_over_the_environment(startup_env_file, monkeypatch):
    monkeypatch.setenv("FG_SAVED_VALUE", "from-the-service-definition")
    startup_env.write({"FG_SAVED_VALUE": "saved"})
    monkeypatch.setenv("TESTING", "0")

    startup_env.apply()

    assert os.environ["FG_SAVED_VALUE"] == "saved"


def test_apply_runs_once_per_process(startup_env_file, monkeypatch):
    monkeypatch.setenv("FG_SAVED_VALUE", "start")
    monkeypatch.setenv("TESTING", "0")
    startup_env.write({"FG_SAVED_VALUE": "first"})
    startup_env.apply()
    startup_env.write({"FG_SAVED_VALUE": "second"})

    startup_env.apply()

    assert os.environ["FG_SAVED_VALUE"] == "first"


def test_apply_changes_nothing_under_testing(startup_env_file, monkeypatch):
    monkeypatch.setenv("FG_SAVED_VALUE", "kept")
    monkeypatch.setenv("TESTING", "1")
    startup_env.write({"FG_SAVED_VALUE": "saved"})

    startup_env.apply()

    assert os.environ["FG_SAVED_VALUE"] == "kept"
