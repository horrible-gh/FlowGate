"""``_tools/records_migrate.py``: copy, compare, repoint, and only then remove the old files."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from _tools import records_migrate
from testkit import db as testdb
from testkit import seed
from testkit.fakes.records_migration import during_copy  # noqa: F401  (registers the fixture)
from testkit.seed import records as made_records
from testkit.seed import workspace_conversation


class Stopped(BaseException):
    """The run is killed."""


@pytest.fixture(autouse=True)
def own_folder(store, storage_root, monkeypatch):
    monkeypatch.chdir(storage_root.parent)
    monkeypatch.setenv("FLOWGATE_AGENT_PEPPER_ID", "primary")   # a route's imports may set it: put back after
    return storage_root


@pytest.fixture
def project(admin_user):
    return seed.projects.create_project(admin_user)


@pytest.fixture
def flow(project):
    return seed.flows.create_flow(project)


@pytest.fixture
def conversation(flow, admin_user):
    return seed.conversations.create_conversation(flow, admin_user, title="Records")


@pytest.fixture
def made(storage_root, flow, conversation, admin_user):
    """One record of each kind, all in the older place."""
    records = made_records.seed_records(flow, conversation, admin_user)
    records["content"] = made_records.read_records(records)
    made_records.make_older(storage_root)
    return records


@pytest.fixture
def tool(capsys):
    """``tool(*arguments)``: ``(exit code, printed report)``."""
    def run(*arguments):
        capsys.readouterr()
        code = records_migrate.run(list(arguments))
        return code, json.loads(capsys.readouterr().out)

    return run


def reasons(report: dict, section: str = "problems") -> list:
    return sorted(entry["reason"] for entry in report[section])


def test_preview_changes_nothing(storage_root, made, tool):
    before = (made_records.files_under(storage_root), made_records.stored_paths(),
              sorted(str(path) for path in storage_root.rglob("*")))

    code, report = tool()

    assert code == 0 and report["problems"] == []
    assert sum(entry["to_copy"] for entry in report["files"].values()) == 6
    assert report["files"]["message_texts"]["to_copy_bytes"] == len(b"pasted\ntext")
    assert (made_records.files_under(storage_root), made_records.stored_paths(),
            sorted(str(path) for path in storage_root.rglob("*"))) == before


def test_apply_then_delete_old(storage_root, made, tool):
    old = made_records.files_under(storage_root / "work")

    code, report = tool("--apply")

    assert code == 0 and sum(entry["verified"] for entry in report["files"].values()) == 6
    assert made_records.files_under(storage_root / "work") == old
    assert [path for path in made_records.stored_paths() if not path.startswith("records/")] == []
    assert made_records.read_records(made) == made["content"]

    code, report = tool("--delete-old")

    assert code == 0 and not (storage_root / "work").exists()
    assert made_records.read_records(made) == made["content"]
    made_records.remove_records(made)
    assert {name.split("/")[0] for name in made_records.files_under(storage_root / "records")
            if not name.startswith(".")} == {"commit_reflections"}


def test_a_stopped_run_is_finished_by_the_next(storage_root, made, tool, during_copy):
    def stop(source, target, copy):
        target.parent.mkdir(parents=True, exist_ok=True)
        (target.parent / ".records-migrate-half.tmp").write_bytes(b"half")
        raise Stopped()

    during_copy(stop, at=3)
    with pytest.raises(Stopped):
        tool("--apply")

    assert [path for path in made_records.stored_paths() if path.startswith("records/")] == []
    assert made_records.read_records(made) == made["content"]

    code, report = tool("--apply")

    assert code == 0 and sum(entry["verified"] for entry in report["files"].values()) == 6
    assert list(storage_root.rglob(".records-migrate-*.tmp")) == []
    assert made_records.read_records(made) == made["content"]


def test_a_different_file_at_the_new_place_is_not_overwritten(storage_root, made, tool):
    old = next((storage_root / "work" / "_message_images").rglob("img_*"))
    new = storage_root / "records" / old.relative_to(storage_root / "work").as_posix().lstrip("_")
    new.parent.mkdir(parents=True)
    new.write_bytes(b"something else")

    code, report = tool("--apply")

    assert code == 1
    assert reasons(report) == ["different_content_at_the_new_place", "stored_path_kept (the copy is not verified)"]
    assert new.read_bytes() == b"something else" and old.is_file()
    code, _report = tool("--delete-old")
    assert code == 1 and old.is_file()


def test_delete_old_keeps_a_file_that_a_stored_path_names(store, storage_root, made, tool):
    assert tool("--apply")[0] == 0
    store._execute("UPDATE message_texts SET file_path = REPLACE(file_path, 'records/', 'work/_')")
    old = next((storage_root / "work" / "_message_texts").rglob("txt_*"))

    code, report = tool("--delete-old")

    assert code == 1 and reasons(report) == ["kept (a stored path still names it)"]
    assert old.is_file() and not (storage_root / "work" / "_message_images").exists()


def test_a_record_removed_during_its_copy_leaves_no_copy(storage_root, made, tool, during_copy):
    def remove_source(source, target, copy):
        copy(source, target)
        source.unlink()
        remove_source.target = target

    during_copy(remove_source)

    code, report = tool("--apply")

    assert not remove_source.target.exists()
    assert "removed_while_copying" in reasons(report, "notices")


def test_links_and_unknown_names_are_listed_and_left(storage_root, made, tool, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_bytes(b"keep")
    stranger = storage_root / "work" / "_message_audio" / "stranger.bin"
    stranger.write_bytes(b"?")
    link = storage_root / "work" / "_message_texts" / "linked"
    link.symlink_to(outside, target_is_directory=True)

    assert tool("--apply")[0] == 0
    code, report = tool("--delete-old")

    assert code == 0 and reasons(report, "notices") == ["link_left_alone", "unknown_name"]
    assert stranger.read_bytes() == b"?" and link.is_symlink() and (outside / "keep.txt").is_file()
    assert not (storage_root / "records" / "message_texts" / "linked").exists()


def test_a_project_with_its_own_storage_root(tmp_path, project, admin_user, tool, monkeypatch):
    from flowgate.workspace.project.repository import projects

    own = tmp_path / "own"
    own.mkdir()
    monkeypatch.delenv("FLOWGATE_STORAGE_DIR")
    projects.upsert_settings(project["project_id"], {"storage_root_override": str(own)})
    flow = seed.flows.create_flow(project)
    conversation = seed.conversations.create_conversation(flow, admin_user, title="Own root")
    records = made_records.seed_records(flow, conversation, admin_user)
    content = made_records.read_records(records)
    made_records.make_older(own)

    assert tool("--apply")[0] == 0 and tool("--delete-old")[0] == 0

    assert not (own / "work").exists() and (own / "records" / "message_images").is_dir()
    assert made_records.read_records(records) == content


def test_a_server_older_than_the_code_refuses_changes(store, storage_root, made, tool):
    from flowgate.delivery.gate.repository import git_concurrency
    from flowgate.infra.db.connection import now_iso

    git_concurrency.insert_instance("inst_older", "another-node", 1, None, "2000-01-01T00:00:00+09:00")
    store._execute("UPDATE server_instance SET heartbeat_at = ? WHERE instance_id = ?", [now_iso(), "inst_older"])
    before = made_records.files_under(storage_root)

    for argument in ("--apply", "--delete-old"):
        code, report = tool(argument)
        assert code == 2 and report["ok"] is False and report["servers"][0]["instance_id"] == "inst_older"

    assert made_records.files_under(storage_root) == before
    store._execute("UPDATE server_instance SET started_at = ? WHERE instance_id = ?",
                   ["2999-01-01T00:00:00+09:00", "inst_older"])
    assert tool("--apply")[0] == 0


def test_delete_old_is_refused_while_a_server_may_still_open_a_path_it_chose(storage_root, made, tool):
    from flowgate.delivery.gate.repository import git_concurrency
    from flowgate.infra.db.connection import now_iso

    git_concurrency.insert_instance("inst_current", "another-node", 1, None, "2999-01-01T00:00:00+09:00")
    chosen = made_records.chosen_paths(made)
    assert all(path.is_relative_to(storage_root / "work") for path in chosen.values())

    assert tool("--apply")[0] == 0
    code, report = tool("--delete-old")

    assert code == 2 and report["servers"][0]["instance_id"] == "inst_current"
    assert {name: path.read_bytes() for name, path in chosen.items()} == {
        name: made["content"][name] for name in chosen}

    git_concurrency.mark_instance_stopped("inst_current", now_iso())
    assert tool("--delete-old")[0] == 0 and not (storage_root / "work").exists()
    assert made_records.read_records(made) == made["content"]


def test_a_failed_copy_leaves_its_stored_path_until_a_later_run_copies_it(storage_root, made, tool, during_copy):
    def fail(source, target, copy):
        raise OSError("no space left")

    during_copy(fail)       # the first copy is the image

    code, report = tool("--apply")

    assert code == 1
    assert reasons(report) == ["copy_failed (OSError)", "stored_path_kept (the copy is not verified)"]
    assert [path.split("/")[1] for path in made_records.stored_paths() if path.startswith("work/")] == [
        "_message_images"]
    assert made_records.read_records(made) == made["content"]

    code, report = tool("--apply")

    assert code == 0 and report["rows"]["message_images.file_path"] == {"to_update": 1, "updated": 1}
    assert [path for path in made_records.stored_paths() if not path.startswith("records/")] == []
    assert made_records.read_records(made) == made["content"]


def test_a_stored_path_follows_a_copy_whose_older_file_is_gone(store, storage_root, made, tool):
    assert tool("--apply")[0] == 0
    store._execute("UPDATE message_texts SET file_path = REPLACE(file_path, 'records/', 'work/_')")
    next((storage_root / "work" / "_message_texts").rglob("txt_*")).unlink()

    code, report = tool("--apply")

    assert code == 0 and report["rows"]["message_texts.file_path"] == {"to_update": 1, "updated": 1}
    assert made_records.read_records(made) == made["content"]


def test_the_command_opens_the_database_without_starting_the_server(db_path, storage_root, conversation,
                                                                    admin_user, tmp_path):
    workspace_conversation.upload_image(conversation, admin_user)
    made_records.make_older(storage_root)
    stored = made_records.stored_paths()
    tool_file = Path(testdb.SERVER_DIR) / "_tools" / "records_migrate.py"
    code = ("import runpy, sys\n"
            f"sys.argv = [{str(tool_file)!r}]\n"
            "try:\n"
            f"    runpy.run_path({str(tool_file)!r}, run_name='__main__')\n"
            "finally:\n"
            "    print('config imported:', 'config' in sys.modules, file=sys.stderr)\n")
    env = {**os.environ, "DB_TYPE": "sqlite3", "DB_PATH": str(db_path), "FLOWGATE_STORAGE_DIR": str(storage_root)}
    env.pop("TESTING")

    done = subprocess.run([sys.executable, "-c", code], cwd=tmp_path, env=env, capture_output=True,
                          text=True, encoding="utf-8", timeout=30)

    assert done.returncode == 0, done.stderr
    assert "config imported: False" in done.stderr
    assert json.loads(done.stdout)["files"]["message_images"]["to_copy"] == 1
    assert made_records.stored_paths() == stored and not (storage_root / "records" / "message_images").exists()
