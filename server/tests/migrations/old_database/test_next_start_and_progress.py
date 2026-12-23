"""``db_migrate.py`` in an installation with later revisions: what the settings mean, and what it shows."""
import pytest

STOPS = ["Next start with AUTO_MIGRATION=false: stop", "Before that start, run: python db_migrate.py upgrade"]
APPLIES = ["Next start with AUTO_MIGRATION=true: apply the revisions"]


@pytest.fixture
def behind(old, installation):
    """``old`` after the handover, when the installation has the revision ``later`` besides."""
    code, _lines, errors = installation.run("upgrade")
    assert code == 0, errors
    installation.add_revision("later", "baseline")
    return old


def next_start(installation, **settings) -> list:
    code, lines, errors = installation.run("status", **settings)
    assert code == 0, errors
    return lines[[line.startswith("Next start") for line in lines].index(True):]


def test_status_reads_auto_migration_where_the_next_start_does(behind, installation):
    behind.remember()

    assert next_start(installation) == APPLIES
    installation.write(".env", "AUTO_MIGRATION=off\n")
    assert next_start(installation) == STOPS
    assert next_start(installation, AUTO_MIGRATION="true") == APPLIES
    installation.write(".env.startup", "AUTO_MIGRATION=false\n")
    assert next_start(installation, AUTO_MIGRATION="true") == STOPS

    assert behind.changes() == ((), ())


def test_status_refuses_a_value_that_the_server_does_not_start_with(behind, installation):
    code, _lines, errors = installation.run("status", AUTO_MIGRATION="perhaps")

    assert code == 78
    assert "AUTO_MIGRATION='perhaps'" in errors


def test_upgrade_applies_the_revisions_also_when_a_start_does_not(behind, installation):
    assert installation.run("upgrade", AUTO_MIGRATION="false")[0] == 0

    assert behind.versions() == ["later"]


def test_newer_version_is_accepted_only_when_the_settings_name_exactly_it(behind, installation):
    assert installation.run("upgrade")[0] == 0
    installation.add_revision("later", "baseline").unlink()
    behind.remember()
    named = {"DB_ALLOWED_NEWER_REVISION": "later"}

    for settings in ({}, {"DB_ALLOWED_NEWER_REVISION": "late"}):
        assert next_start(installation, **settings) == ["Next start with AUTO_MIGRATION=true: stop"]
        assert [installation.run(command, **settings)[0] for command in ("check", "upgrade")] == [78, 78]
    for automatic in ("true", "false"):
        assert next_start(installation, AUTO_MIGRATION=automatic, **named) == [
            f"Next start with AUTO_MIGRATION={automatic}: start"]
    assert [installation.run(command, **named)[0] for command in ("check", "upgrade")] == [0, 0]
    assert (behind.changes(), behind.versions()) == (((), ()), ["later"])


def test_upgrade_shows_what_it_applied_and_where_it_stopped(old, installation):
    installation.add_revision("first", "baseline")
    installation.add_revision("second", "first", "raise RuntimeError('stopped on purpose')")

    code, lines, errors = installation.run("upgrade")
    version = old.versions()
    installation.add_revision("second", "first")
    corrected, after, _errors = installation.run("upgrade")

    def place(shown, text) -> int:
        return [text in line for line in shown].index(True)

    assert (code, version) == (78, ["first"])
    steps = [place(lines, text) for text in ("Handed over: version baseline", ": baseline -> second",
                                             "applied first in ", "Revision second failed")]
    assert steps == sorted(steps)
    assert "Revision second failed" in errors and "stopped on purpose" in errors
    assert not any("applied second" in line for line in lines)
    assert sum(line.startswith("backup of ") for line in lines) == (2 if old.kind == "sqlite" else 0)

    assert (corrected, old.versions()) == (0, ["second"])
    assert place(after, ": first -> second") < place(after, "applied second in ")
    assert not any("applied first" in line for line in after)
