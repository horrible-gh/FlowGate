"""Records are written under ``records/``; reads and removals reach the older ``work/_*`` place too."""
import pytest

from testkit import seed
from testkit.seed import records as made_records
from testkit.seed import workspace_conversation, workspace_document_requests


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
def made(flow, conversation, admin_user):
    return made_records.seed_records(flow, conversation, admin_user)


def test_new_records_are_written_under_records_only(storage_root, made):
    kinds = {name.split("/")[0] for name in made_records.files_under(storage_root / "records")}

    assert kinds == {"message_images", "message_audio", "message_texts", "attachment_requests",
                     "commit_reflections"}
    assert made_records.files_under(storage_root / "work") == {}
    assert [path for path in made_records.stored_paths() if not path.startswith("records/")] == []


def test_records_in_the_older_place_are_read_and_removed(storage_root, made):
    before = made_records.read_records(made)
    made_records.make_older(storage_root)

    assert made_records.read_records(made) == before
    made_records.remove_records(made)

    left = made_records.files_under(storage_root / "work")
    assert {name.split("/")[0] for name in left} == {"_commit_reflections"}


def test_removal_takes_both_copies(storage_root, made):
    made_records.make_older(storage_root)
    for name, data in made_records.files_under(storage_root / "work").items():
        copy = storage_root / "records" / name.lstrip("_")
        copy.parent.mkdir(parents=True, exist_ok=True)
        copy.write_bytes(data)

    made_records.remove_records(made)

    for folder in (storage_root / "work", storage_root / "records"):
        assert {name.split("/")[0].lstrip("_") for name in made_records.files_under(folder)} == {
            "commit_reflections"}


def test_a_content_or_journal_entry_in_the_older_place_is_not_journaled_again(storage_root, made):
    from flowgate.delivery.report.reflection import store as reflections

    made_records.make_older(storage_root)
    reflections.journal_unrecorded(
        project_id=made["flow"]["project_id"], group_id=made["flow"]["group_id"],
        node_key=made_records.JOURNAL_CARD, commit_sha=made_records.JOURNAL_COMMIT, commit_kind="work",
        doc_id=None, attempt_id=None, error_code="store_failed")
    reflections.put_blob(made["flow"]["project_id"], made_records.BLOB)

    written = made_records.files_under(storage_root / "records")
    assert [name for name in written if name.endswith(".json")] == []
    assert [data for data in written.values() if data == made_records.BLOB] == [made_records.BLOB]


@pytest.mark.parametrize("stored", [
    "work/_message_images/other", "records/message_images/other", "work/_message_audio/x", "../outside",
])
@pytest.mark.parametrize("kind", ["image", "text"])
def test_any_other_stored_path_is_still_refused(store, conversation, admin_user, flow, kind, stored):
    from flowgate.workspace.conversation.media import image, text
    from flowgate.workspace.document.attachments.requests.service import RequestError

    if kind == "image":
        record = workspace_conversation.upload_image(conversation, admin_user)["image_id"]
        store._execute("UPDATE message_images SET file_path = ?", [stored])
        media = image
    else:
        record = workspace_conversation.upload_text(conversation, admin_user, "text")["text_id"]
        store._execute("UPDATE message_texts SET file_path = ?", [stored])
        media = text

    with pytest.raises(RequestError) as refused:
        media.content(flow["group_id"], record, admin_user)

    assert refused.value.status == 403


@pytest.mark.parametrize("named", ["records", "work/_"])
def test_a_kept_backup_survives_the_orphan_sweep_and_expires_from_both_places(store, storage_root, flow,
                                                                              conversation, named):
    from flowgate.workspace.document.attachments.requests import service

    row = workspace_document_requests.create_request(flow)
    project_id, request_id = row["project_id"], row["request_id"]
    copies = [folder / "previous" for folder in service.staging_copies(project_id, request_id)]
    for backup in copies:
        backup.parent.mkdir(parents=True, exist_ok=True)
        backup.write_bytes(b"previous bytes")
    stored = f"{named}{'/' if named == 'records' else ''}attachment_requests/{project_id}/{request_id}/previous"
    store._execute(
        "UPDATE attachment_upload_requests SET status = 'approved', backup_path = ?, backup_expires_at = ?"
        " WHERE request_id = ?", [stored, "2000-01-01T00:00:00+09:00", request_id])

    service.sweep_orphans(project_id, now_ts=copies[0].stat().st_mtime + 10 * service.ORPHAN_GRACE_SEC)

    assert [backup.read_bytes() for backup in copies] == [b"previous bytes"] * 2
    service.expire_due()
    assert [backup.exists() for backup in copies] == [False, False]
    assert service.db.get(request_id)["backup_path"] is None


@pytest.mark.parametrize("place", ["records", "older"])
def test_images_of_an_archived_flow_still_open(storage_root, flow, conversation, admin_user, place):
    from flowgate.workspace.conversation.media import image

    record = workspace_conversation.upload_image(conversation, admin_user)["image_id"]
    if place == "older":
        made_records.make_older(storage_root)
    workspace_document_requests.close_flow(flow, "archived")

    assert image.content(flow["group_id"], record, admin_user)[1].is_file()
