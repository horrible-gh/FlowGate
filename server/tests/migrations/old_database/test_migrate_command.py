"""``db_migrate.py`` as a person runs it."""
import subprocess
import sys

import pytest

import db_migrate as tool
from db_migration.data_check import back_up, compare
from db_migration.legacy import BRIDGE_VERSION, shipped_files
from db_migration.revisions import read_revisions
from testkit import db as testdb
from testkit.seed import migrations as migration_seed

KIND = testdb.db_kind()
VERSION_ONLY = ((), ("alembic_version",))
IMPORTED = """
import sys
import db_migrate
status = db_migrate.main(sys.argv[1:])
print("IMPORTED", *sorted({"config", "flowgate"} & set(sys.modules)))
sys.exit(status)
"""
REVISION = 'revision = {name!r}\ndown_revision = {after!r}\nrollback = {rollback!r}\n\n\ndef upgrade():\n    pass\n'


def use_settings(monkeypatch, target, **others):
    values = {"DB_TYPE": target.kind, "DB_PATH": target.path, "DB_HOST": target.host, "DB_PORT": str(target.port),
              "DB_USER": target.user, "DB_PASSWORD": target.password, "DB_DATABASE": target.database, "DB_SCHEMA": "",
              "AUTO_MIGRATION": "true", "DB_ALLOWED_NEWER_REVISION": ""}
    for name, value in {**values, **others}.items():
        monkeypatch.setenv(name, value)


@pytest.fixture
def run(old, monkeypatch, capsys):
    """``run("status")`` -> (exit code, lines, errors); the settings name the old database."""
    use_settings(monkeypatch, old.target)

    def start(*arguments):
        code = tool.main(list(arguments))
        shown = capsys.readouterr()
        lines = shown.out.splitlines()
        assert lines[0].startswith(f"DB target: {old.kind}:")
        return code, lines[1:], shown.err
    return start


@pytest.fixture
def postgres(old):
    if old.kind != "postgres":
        pytest.skip("receipts and rehearsals are for PostgreSQL")
    return old


def test_script_shows_a_sqlite_file_and_takes_it_over_without_the_server(old, installation, monkeypatch):
    if old.kind != "sqlite":
        pytest.skip("--db names a SQLite file")
    monkeypatch.setenv("AUTO_MIGRATION", "true")

    def start(*command):
        return subprocess.run([sys.executable, *command, "--db", str(old.target.path)], cwd=installation.folder,
                              capture_output=True, text=True, encoding="utf-8")

    before = start("-c", IMPORTED, "status")
    done = start("db_migrate.py", "handover")
    after = start("db_migrate.py", "status")

    assert (before.returncode, done.returncode, after.returncode) == (0, 0, 0), before.stderr + done.stderr
    assert before.stdout.splitlines()[0] == f"DB target: {old.target.describe()}"
    assert "State: previous method, every file applied" in before.stdout
    assert "Next start with AUTO_MIGRATION=true: hand over" in before.stdout
    assert before.stdout.splitlines()[-1] == "IMPORTED"
    assert "Handed over: version baseline" in done.stdout
    assert "State: managed, up to date" in after.stdout
    assert f"The code alone can go back to: baseline, {BRIDGE_VERSION}" in after.stdout


def test_status_and_check_write_nothing(old, run):
    old.remember()

    assert run("status")[0] == 0
    code, lines, _errors = run("check")

    assert (code, lines[-1]) == (0, "The database can be handed over.")
    assert old.changes() == ((), ())
    assert old.files() == []


def test_missing_file_stops_check_handover_and_upgrade_and_nothing_is_written(old, original, run, monkeypatch):
    missing = sorted(shipped_files(old.kind))[-1]
    old.forget(missing)
    old.remember()
    handover = ["handover"]
    if old.kind == "postgres":   # with a receipt or a rehearsal the missing file is what stops it
        original.close()
        use_settings(monkeypatch, old.target, DB_DATABASE=original.database)
        handover += ["--rehearsal", "--database", old.target.database]
    place = handover[2:]

    for arguments in (["check", *place], handover, ["upgrade", *place]):
        code, lines, _errors = run(*arguments)
        assert code == 78, arguments
        assert f"  {missing}" in lines and BRIDGE_VERSION in "\n".join(lines), arguments
        assert old.versions() is None
        if arguments[0] != "upgrade":
            assert old.files() == []
    assert old.changes() == ((), ())


def test_differences_make_check_fail_and_are_all_shown(old, run):
    for number in "abc":
        old.scratch.execute(f"ALTER TABLE projects ADD COLUMN surprise_{number} INTEGER")

    code, lines, _errors = run("check")

    assert code == 78
    assert sum("only in the database: column projects.surprise_" in line for line in lines) == 3
    assert "The database can be handed over." not in lines


def test_added_trigger_on_the_version_table_stops_check_handover_and_upgrade(without_version, run):
    old = without_version
    if old.kind != "sqlite":
        pytest.skip("the handover of PostgreSQL asks for a receipt first")
    old.scratch.execute("CREATE TRIGGER touch AFTER INSERT ON alembic_version BEGIN DELETE FROM documents; END")
    old.remember()

    for command in ("check", "handover", "upgrade"):
        code, lines, _errors = run(command)
        assert code == 78, command
        assert "  only in the database: trigger alembic_version: [touch]" in lines, command
    assert (old.changes(), old.versions()) == (((), ()), [])


def test_upgrade_takes_the_database_over_once(old, installation):
    old.remember()

    first, second = installation.run("upgrade"), installation.run("upgrade")

    assert (first[0], second[0]) == (0, 0), first[2] + second[2]
    assert "Handed over: version baseline" in first[1] and "Handed over: version baseline" not in second[1]
    assert old.changes() == VERSION_ONLY
    assert sum(name.endswith(".bak") for name in old.files()) == (old.kind == "sqlite")


def test_upgrade_installs_an_empty_database(empty_database, monkeypatch, capsys):
    if empty_database.kind == "mysql":
        pytest.skip("needs the SQL for MariaDB")
    address = {"path": str(empty_database.path)}
    if empty_database.kind == "postgres":
        address = {**empty_database._server.target, "database": empty_database.database}
    use_settings(monkeypatch, tool.Target(empty_database.kind, **address))

    assert tool.main(["check"]) == 78
    assert tool.main(["upgrade"]) == 0

    assert "\napplied baseline in " in capsys.readouterr().out
    assert "projects" in empty_database.schema()["tables"]


def test_postgres_is_handed_over_only_with_the_receipt_of_its_own_backup(postgres, copy_of, run, tmp_path):
    dump, receipt = tmp_path / "x.dump", tmp_path / "x.verified.json"
    postgres.remember()
    summary = back_up(postgres.target, dump)
    copy = copy_of(postgres.scratch)
    assert compare(summary, copy.target, receipt).differences == ()
    proof = ["handover", "--verified-backup", str(receipt)]

    refused = {"none": run("handover"), "no such file": run(*proof[:2], f"{receipt}.gone"),
               "another database": run(*proof, "--database", copy.target.database)}
    moved = dump.rename(tmp_path / "moved.dump")
    refused["backup gone"] = run(*proof)
    moved.rename(dump)
    postgres.record("143_workflow_completion_decisions.sql")
    refused["ledger changed"] = run(*proof)
    postgres.forget("143_workflow_completion_decisions.sql")

    assert {reason: code for reason, (code, _lines, _errors) in refused.items()} == dict.fromkeys(refused, 78)
    assert "--verified-backup" in refused["none"][2]
    assert "another database" in refused["another database"][2]
    assert postgres.versions() is None and copy.versions() is None
    assert postgres.changes() == ((), ())

    assert run(*proof)[0] == 0
    assert postgres.changes() == VERSION_ONLY

    # The version table is new since that backup; a receipt from after the handover fits.
    again = run(*proof)
    later, fitting = tmp_path / "later.dump", tmp_path / "later.verified.json"
    summary = back_up(postgres.target, later)
    assert compare(summary, copy_of(postgres.scratch).target, fitting).differences == ()

    assert again[0] == 78 and "structure of the database has changed" in again[2]
    assert run(*proof[:2], str(fitting))[0] == 0
    assert postgres.changes() == VERSION_ONLY


def test_receipt_that_does_not_fit_is_refused_after_the_handover_too(old, run, tmp_path):
    assert run("upgrade")[0] == 0
    old.remember()

    code, lines, errors = run("handover", "--verified-backup", str(tmp_path / "gone.json"))

    assert code == 78
    assert "State: managed, up to date" in lines and "is not a receipt of this tool" in errors
    assert (old.changes(), old.versions()) == (((), ()), list(read_revisions().heads))


def test_rehearsal_is_only_for_another_database_than_the_configured_one(postgres, copy_of, run):
    copy = copy_of(postgres.scratch)

    alone = run("handover", "--rehearsal")
    configured = run("handover", "--rehearsal", "--database", postgres.target.database)

    assert (alone[0], configured[0]) == (78, 78)
    assert "needs --database" in alone[2] and "names the database of the settings" in configured[2]
    assert postgres.versions() is None
    assert run("handover", "--rehearsal", "--database", copy.target.database)[0] == 0
    assert (postgres.versions(), copy.versions()) == (None, ["baseline"])


def test_rehearsal_of_a_sqlite_installation_is_refused(old, run):
    if old.kind != "sqlite":
        pytest.skip("--database names a database on a server")

    assert run("handover", "--rehearsal")[0] == 78
    assert (old.versions(), old.files()) == (None, [])


def test_target_is_shown_without_the_password_also_when_nothing_answers(monkeypatch, capsys):
    target = tool.Target("postgres", host="127.0.0.1", port=1, user="flow", password="hidden-value", database="flow")
    use_settings(monkeypatch, target)

    assert [tool.main([command]) for command in ("status", "check", "handover", "upgrade")] == [1] * 4

    shown = capsys.readouterr()
    assert shown.out.splitlines() == ["DB target: postgres:127.0.0.1:1/flow"] * 4
    assert "hidden-value" not in shown.out + shown.err


@pytest.mark.parametrize("revisions, earliest", [
    ({"baseline": (None, "restore")}, "baseline"),
    ({"baseline": (None, "restore"), "a": ("baseline", "code_ok"), "b": ("a", "code_ok")}, "baseline"),
    ({"baseline": (None, "restore"), "a": ("baseline", "restore"), "b": ("a", "code_ok")}, "a"),
    ({"baseline": (None, "restore"), "a": ("baseline", "restore"), "b": ("baseline", "code_ok"),
      "merged": (("a", "b"), "code_ok")}, "a"),
    ({"baseline": (None, "restore"), "a": ("baseline", "restore"), "b": ("baseline", "restore"),
      "merged": (("a", "b"), "code_ok")}, "merged"),
], ids=["baseline", "all-code", "one-needs-a-backup", "in-one-branch", "in-both-branches"])
def test_code_can_go_back_as_far_as_no_revision_needs_a_backup(tmp_path, revisions, earliest):
    (tmp_path / "versions").mkdir()
    for name, (after, rollback) in revisions.items():
        (tmp_path / "versions" / f"{name}.py").write_text(
            REVISION.format(name=name, after=after, rollback=rollback), encoding="utf-8")

    assert tool.earliest_code(list(revisions)[-1], tmp_path) == earliest
