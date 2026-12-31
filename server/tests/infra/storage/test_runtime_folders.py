"""Temp folders under ``{storage}/runtime``: new ones are made there, the earlier ones are still swept and used."""
import json
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from flowgate.account.identity.repository import tokens as db_tokens
from flowgate.account.identity.tokens import scratch as token_scratch
from flowgate.account.identity.tokens import service as token_service
from flowgate.ai.invoke import service as ai_invoke_service  # noqa: F401 -- the run scratch code answers through it
from flowgate.ai.invoke.engine import run_scratch
from flowgate.ai.invoke.repository import ai_run_identity
from flowgate.delivery.verify.runs import run_steps
from flowgate.infra.git.worktree import manual
from flowgate.infra.storage import filesystem
from testkit import seed
from testkit.seed import tokens as token_seed


@pytest.fixture
def project(admin_user):
    return seed.projects.create_project(admin_user)


@pytest.fixture
def flow(project):
    return seed.flows.create_flow(project)


@pytest.fixture
def document(flow, admin_user):
    return seed.documents.create_document(flow, admin_user)


def ago(days: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds")


def claimed_run(project_id: str) -> tuple[str, str]:
    run_id, nonce = ai_run_identity.allocate(), str(uuid.uuid4())
    ai_run_identity.claim({"run_id": run_id, "execution_nonce": nonce, "project_id": project_id,
                           "group_id": f"{project_id}.none.0001", "started_at": ago(0)})
    return run_id, nonce


def earlier_run_scratch(project_id: str, completed_at, **changed) -> tuple[str, str, Path]:
    """The scratch of a run that was made in ``{storage}/scratch``."""
    run_id, nonce = claimed_run(project_id)
    scratch = run_scratch._scratch_chains(project_id)[1][-1] / run_id
    scratch.mkdir(parents=True)
    manifest = {**run_scratch._manifest_for(project_id, run_id, scratch, nonce), "completed_at": completed_at,
                **changed}
    run_scratch._atomic_write_manifest(scratch, manifest)
    return run_id, nonce, scratch


def earlier_token(document: dict, user: dict, *, created: float, expires: float) -> tuple[str, Path]:
    """A token whose directory was made in ``{storage}/work``; ``created`` and ``expires`` are days ago."""
    project_id = document["project_id"]
    token_id = f"tok_{datetime.now(timezone.utc):%Y%m%d}_{secrets.token_hex(16)}"
    folder = token_scratch._chains(project_id)[1][-1] / token_id
    folder.mkdir(parents=True)
    (folder / token_scratch.MANIFEST_NAME).write_text(json.dumps({
        "schema": 1, "owner": "flowgate.token", "project_id": project_id, "token_id": token_id,
        "scratch_path": str(folder.resolve()), "created_at": ago(created),
        "policy": {"retention_source": "system_settings"}}), encoding="utf-8")
    db_tokens.create({"token_id": token_id, "hash": secrets.token_hex(32), "pepper_id": "test",
                      "project": project_id, "group_id": document["group_id"], "doc_ref": document["doc_id"],
                      "action_scope": "edit", "issued_to": user["user_id"], "created_at": ago(created),
                      "expires_at": ago(expires),
                      "scratch_dir": f"work/{folder.parent.name}/{token_id}"})
    return token_id, folder


def test_run_scratch_is_made_and_deleted_under_runtime(project, storage_root):
    run_id, nonce = claimed_run(project["project_id"])

    scratch = run_scratch._create_scratch(project["project_id"], run_id, nonce)

    assert scratch.parent.parent == storage_root / "runtime" / "ai" / "run" and (scratch / "tmp").is_dir()
    assert run_scratch._delete_owned_scratch(project["project_id"], run_id, scratch, nonce) == (True, "deleted")
    assert not scratch.exists() and not (storage_root / "scratch").exists()


def test_earlier_run_scratch_goes_only_under_the_same_conditions(project, storage_root):
    project_id = project["project_id"]
    _, _, expired = earlier_run_scratch(project_id, ago(30))
    kept = [earlier_run_scratch(project_id, ago(0))[2],                          # retention
            earlier_run_scratch(project_id, None)[2],                            # no finished run
            earlier_run_scratch(project_id, ago(30), scratch_path="elsewhere")[2]]

    run_scratch._cleanup_retained_scratches(project_id)

    assert not expired.exists() and all(folder.is_dir() for folder in kept)


def test_a_run_started_in_the_earlier_place_still_works_and_the_emptied_folders_go(project, storage_root):
    project_id = project["project_id"]
    run_id, nonce, scratch = earlier_run_scratch(project_id, None)
    (storage_root / "scratch" / "_manual_git").mkdir()

    assert run_scratch._validate_scratch_manifest(project_id, run_id, scratch, nonce)[1] == "valid"
    assert run_scratch._mark_scratch_completed(project_id, run_id, scratch, ago(30), nonce) is True
    run_scratch._cleanup_retained_scratches(project_id)

    assert not (storage_root / "scratch").exists()


def test_a_pending_delete_record_of_the_earlier_place_is_finished(project, storage_root):
    project_id = project["project_id"]
    run_id, _, scratch = earlier_run_scratch(project_id, ago(30))
    manifest = json.loads((scratch / run_scratch.SCRATCH_MANIFEST_NAME).read_text(encoding="utf-8"))
    run_scratch._scratch_delete_record(project_id, run_id, scratch, manifest=manifest, reason="owned_delete",
                                       eligibility={"basis": "owned_manifest", "at": manifest["completed_at"]})

    run_scratch._cleanup_retained_scratches(project_id)

    assert not scratch.exists() and filesystem.list_journals("ai-run", project_id) == []


def test_a_new_token_directory_is_under_runtime(document, admin_user, storage_root):
    issued = token_seed.issue_worker_token(document, admin_user)

    scratch = Path(issued["scratch_dir"])
    assert scratch.parent.parent == (storage_root / "runtime" / "ai" / "token").resolve() and scratch.is_dir()
    assert db_tokens.get_by_id(issued["token_id"])["scratch_dir"].startswith("runtime/ai/token/")
    assert not (storage_root / "work").exists()


def test_a_token_of_the_earlier_place_still_works_and_hands_its_drafts_on(document, admin_user, storage_root):
    project_id = document["project_id"]
    token_id, folder = earlier_token(document, admin_user, created=0, expires=-1)
    (folder / "draft.md").write_text("draft", encoding="utf-8")
    issued = token_seed.issue_worker_token(document, admin_user)

    assert token_service.scratch_dir_path(project_id, token_id) == str(folder.resolve())
    carried = token_scratch.carry_over(
        project_id, target_token_id=issued["token_id"], target_scratch=Path(issued["scratch_dir"]), label="next",
        sources=[{"kind": "token_scratch", "id": token_id, "path": str(folder)}])
    token_scratch.sweep(project_id)

    assert carried["status"] == "copied" and (folder / "draft.md").is_file()


def test_the_sweep_leaves_what_it_left_before_in_the_earlier_token_folder(document, admin_user, storage_root):
    _, expired = earlier_token(document, admin_user, created=50, expires=40)
    _, live = earlier_token(document, admin_user, created=50, expires=-1)
    _, mismatched = earlier_token(document, admin_user, created=50, expires=40)
    (mismatched / token_scratch.MANIFEST_NAME).write_text("{}", encoding="utf-8")

    token_scratch.sweep(document["project_id"])

    assert not expired.exists() and live.is_dir() and mismatched.is_dir()


def test_only_the_emptied_work_folder_of_the_project_goes_and_its_row_is_purged(document, admin_user, storage_root):
    token_id, folder = earlier_token(document, admin_user, created=50, expires=40)
    records = storage_root / "work" / "_message_images"
    records.mkdir()

    token_scratch.sweep(document["project_id"])
    token_scratch.purge_expired_rows()

    assert not folder.parent.exists() and records.is_dir()
    assert db_tokens.get_by_id(token_id) is None


def test_only_an_empty_earlier_test_runs_folder_goes(project, storage_root):
    left = storage_root / "test_runs" / "notes"
    left.mkdir(parents=True)

    run_steps._remove_empty_earlier_test_runs([project["project_id"]])
    assert left.is_dir()
    left.rmdir()
    run_steps._remove_empty_earlier_test_runs([project["project_id"]])

    assert not (storage_root / "test_runs").exists()


def test_the_pathspec_folder_of_manual_git_is_a_server_temp_folder(store, storage_root, monkeypatch):
    monkeypatch.delenv("FLOWGATE_TEST_SCRATCH", raising=False)

    with manual._pathspec_folder() as folder:
        assert folder.parent.parent == storage_root / "runtime" / "server" and folder.name.startswith("manual-")

    assert not folder.exists() and not (storage_root / "scratch").exists()
