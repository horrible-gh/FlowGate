"""The hourly sweep of AI run and token temp folders, the ordinary ones and those no ordinary rule takes."""
import json
import os
import secrets
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from flowgate.account.identity.repository import tokens as db_tokens
from flowgate.account.identity.tokens import scratch as token_scratch
from flowgate.ai.invoke import service as ai_invoke_service  # noqa: F401 -- the run scratch code answers through it
from flowgate.ai.invoke.engine import run_scratch
from flowgate.ai.invoke.repository import ai_invoke_runs, ai_run_identity
from flowgate.app import lifecycle
from testkit import seed
from testkit.fakes.storage import broken_run_scratch, own_project_storage, tracked_run  # noqa: F401 (fixtures)
from testkit.fakes.storage import unreadable_leases  # noqa: F401 (fixture)
from testkit.seed.ai_invoke import hold_lease


@pytest.fixture
def project(admin_user):
    return seed.projects.create_project(admin_user)


@pytest.fixture
def flow(project):
    return seed.flows.create_flow(project)


@pytest.fixture
def document(flow, admin_user):
    return seed.documents.create_document(flow, admin_user)


class OnePass:
    """A stop signal that lets the periodic sweep run once."""

    def __init__(self):
        self.waits = []

    def wait(self, interval):
        self.waits.append(interval)
        return len(self.waits) > 1

    def is_set(self):
        return False


def sweep_once():
    stop = OnePass()
    lifecycle._sweep_periodically(stop, lifecycle.SWEEP_INTERVAL_SEC)
    assert stop.waits == [3600, 3600]


def ago(days: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds")


def age(folder: Path, days: float = 3) -> Path:
    """Make every entry of ``folder`` look last changed ``days`` ago."""
    stamp = time.time() - days * 86400
    for path in (*folder.rglob("*"), folder):
        os.utime(path, (stamp, stamp), follow_symlinks=False)
    return folder


def run_folder(storage_root, name: str, run_id: str | None = None) -> Path:
    folder = storage_root / "runtime" / "ai" / "run" / name / (run_id or ai_run_identity.allocate())
    (folder / "tmp").mkdir(parents=True)
    (folder / "tmp" / "note.txt").write_text("left", encoding="utf-8")
    return folder


def token_folder(root: Path) -> Path:
    folder = root / f"tok_{datetime.now(timezone.utc):%Y%m%d}_{secrets.token_hex(16)}"
    folder.mkdir(parents=True)
    (folder / "draft.md").write_text("left", encoding="utf-8")
    return folder


def finished_scratch(document: dict, user: dict, finished_days: float, **changed) -> Path:
    """The scratch of a run with a stored record; ``changed`` overrides manifest fields."""
    project_id, group_id = document["project_id"], document["group_id"]
    run_id, nonce = ai_run_identity.allocate(), str(uuid.uuid4())
    ai_run_identity.claim({"run_id": run_id, "execution_nonce": nonce, "project_id": project_id,
                           "group_id": group_id, "started_at": ago(finished_days)})
    folder = run_scratch._create_scratch(project_id, run_id, nonce)
    manifest_path = folder / run_scratch.SCRATCH_MANIFEST_NAME
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest_path.write_text(json.dumps({**manifest, **changed}), encoding="utf-8")
    ai_invoke_runs.upsert({
        "run_id": run_id, "group_id": group_id, "project_id": project_id, "doc_ref": document["doc_id"],
        "mode": "single", "outcome": "none", "issued_to": user["user_id"], "execution_nonce": nonce,
        "started_at": ago(finished_days), "finished_at": ago(finished_days), "created_at": ago(finished_days),
        "updated_at": ago(finished_days)})
    return folder


def token_row(document: dict, user: dict, folder: Path, *, ended: float) -> None:
    """A token of ``folder`` that ended ``ended`` days ago (negative: still usable), its manifest naming an
    earlier place of the storage."""
    token_id, project_id = folder.name, document["project_id"]
    (folder / token_scratch.MANIFEST_NAME).write_text(json.dumps({
        "schema": 1, "owner": "flowgate.token", "project_id": project_id, "token_id": token_id,
        "scratch_path": "/an/earlier/storage/" + token_id, "created_at": ago(10),
        "policy": {"retention_source": "system_settings"}}), encoding="utf-8")
    db_tokens.create({"token_id": token_id, "hash": secrets.token_hex(32), "pepper_id": "test",
                      "project": project_id, "group_id": document["group_id"], "doc_ref": document["doc_id"],
                      "action_scope": "edit", "issued_to": user["user_id"], "created_at": ago(10),
                      "expires_at": ago(ended),
                      "scratch_dir": f"runtime/ai/token/{folder.parent.name}/{token_id}"})


def name_of(project: dict) -> str:
    return run_scratch._sanitize_project_name(project["project_name"])


def test_folders_go_a_day_after_their_run_ended_also_in_a_moved_storage(document, admin_user, storage_root):
    old = finished_scratch(document, admin_user, 2)
    moved = finished_scratch(document, admin_user, 2, scratch_path="/an/earlier/storage", completed_at=ago(2))
    recent = finished_scratch(document, admin_user, 0.5)
    moved_recent = age(finished_scratch(document, admin_user, 0.5, scratch_path="/an/earlier/storage"))

    sweep_once()

    assert not old.exists() and not moved.exists()
    assert recent.is_dir() and moved_recent.is_dir()


def test_folders_without_a_confirmed_owner_go_a_day_after_their_newest_change(project, storage_root):
    old = age(run_folder(storage_root, name_of(project)))
    touched = age(run_folder(storage_root, name_of(project)))
    (touched / "tmp" / "note.txt").write_text("changed now", encoding="utf-8")
    deleted_project = age(run_folder(storage_root, "no-such-project"))
    token_root = storage_root / "runtime" / "ai" / "token" / "no-such-project"
    old_token = age(token_folder(token_root))
    fresh_token = token_folder(token_root)
    records = age(token_folder(storage_root / "work" / "_records"))

    sweep_once()

    assert not old.exists() and not deleted_project.exists() and not old_token.exists()
    assert touched.is_dir() and fresh_token.is_dir() and records.is_dir()


def test_a_storage_of_a_projects_own_loses_the_token_folders_of_unlisted_projects(
        project, document, admin_user, own_project_storage):  # noqa: F811
    own = own_project_storage(project["project_id"])
    earlier_name = age(token_folder(own / "runtime" / "ai" / "token" / "renamed-since"))
    earlier_place = age(token_folder(own / "work" / "deleted-project"))
    current = token_folder(own / "runtime" / "ai" / "token" / name_of(project))
    token_row(document, admin_user, current, ended=2)
    usable = token_folder(current.parent)
    token_row(document, admin_user, usable, ended=-1)
    age(usable)
    fresh = token_folder(earlier_name.parent)
    records = age(token_folder(own / "work" / "_records"))

    sweep_once()

    assert not earlier_name.exists() and not earlier_place.exists() and not current.exists()
    assert usable.is_dir() and fresh.is_dir() and records.is_dir()


def test_one_failing_project_does_not_stop_the_others(admin_user, storage_root,
                                                      broken_run_scratch):  # noqa: F811
    broken, healthy = (seed.projects.create_project(admin_user) for _project in range(2))
    kept = age(run_folder(storage_root, name_of(broken), "aiv2_20260101_000001"))
    gone = age(run_folder(storage_root, name_of(healthy), "aiv2_20260101_000002"))
    orphan = age(run_folder(storage_root, "no-such-project"))
    broken_run_scratch(broken["project_id"])

    sweep_once()

    assert not gone.exists() and not orphan.exists()
    assert not kept.exists()        # still judged by the same rules, as a folder no project's sweep visited


def test_folders_in_use_stay_however_old(flow, project, document, admin_user, storage_root,
                                         tracked_run):  # noqa: F811
    name = name_of(project)
    leased = age(run_folder(storage_root, name))
    hold_lease(flow, admin_user, run_id=leased.name)
    running = age(run_folder(storage_root, name))
    tracked_run(running.name, running)
    token_root = storage_root / "runtime" / "ai" / "token" / name
    usable = token_folder(token_root)
    token_row(document, admin_user, usable, ended=-1)
    ended = token_folder(token_root)
    token_row(document, admin_user, ended, ended=2)
    just_ended = age(token_folder(token_root))
    token_row(document, admin_user, just_ended, ended=0.5)
    age(usable)

    sweep_once()

    assert leased.is_dir() and running.is_dir() and usable.is_dir() and just_ended.is_dir()
    assert not ended.exists()


def test_nothing_goes_when_the_use_cannot_be_checked(project, storage_root, unreadable_leases):  # noqa: F811
    folder = age(run_folder(storage_root, name_of(project)))
    unreadable_leases()

    sweep_once()

    assert folder.is_dir()


def test_a_link_and_what_it_points_at_stay(project, storage_root, tmp_path):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "keep.txt").write_text("keep", encoding="utf-8")
    age(elsewhere)
    root = storage_root / "runtime" / "ai" / "run" / name_of(project)
    root.mkdir(parents=True)
    link = root / "aiv2_20260101_000001"
    link.symlink_to(elsewhere, target_is_directory=True)

    sweep_once()

    assert link.is_symlink() and (elsewhere / "keep.txt").is_file()


def test_the_periodic_sweep_runs_on_one_daemon_thread_and_stops_without_waiting():
    thread = lifecycle.start_periodic_sweeps()
    try:
        assert thread.daemon and thread.name == "periodic-scratch-sweep"
        assert lifecycle.start_periodic_sweeps() is thread
    finally:
        lifecycle.stop_periodic_sweeps()
    thread.join(5)
    assert not thread.is_alive()
