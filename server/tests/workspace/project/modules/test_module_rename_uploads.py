"""Uploads and removals of message media while the module identifier changes, and when their commit fails."""
import threading

import pytest

from testkit.fakes import module_rename as faults
from testkit.fakes.module_rename import upload_of  # noqa: F401  (fixture)
from testkit.seed.module_rename import MEDIA, OLD, assert_served, chat_flow, flow_media, rename, renamed

RENAMED_MEANWHILE = {"images": (404, "message_image_flow_not_found"), "texts": (404, "message_text_flow_not_found"),
                     "audio": (404, "message_audio_forbidden")}
FLOW_BUSY = {"images": (409, "message_image_flow_busy"), "texts": (409, "message_text_flow_busy"),
             "audio": (409, "message_audio_flow_busy")}


def in_thread(call):
    outcome = {}

    def run():
        try:
            outcome["value"] = call()
        except Exception as exc:  # noqa: BLE001 -- the test judges it
            outcome["error"] = exc

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread, outcome


def refusal(outcome):
    error = outcome.get("error")
    return getattr(error, "status", getattr(error, "status_code", None)), getattr(error, "code", repr(outcome))


def left_over(storage_root, store, flow):
    """The files under the message folders and the rows of the Flow, old and new id."""
    files = [str(p) for place in ("records/message_*", "work/_message_*", "runtime/message_uploads")
             for p in storage_root.glob(f"{place}/**/*") if p.is_file()]
    rows = [row for table in ("message_images", "message_texts", "message_audio")
            for row in store._fetch_all(f"SELECT flow_id FROM {table} WHERE flow_id IN (?, ?)",
                                        [flow["group_id"], renamed(flow)])]
    return files, rows


@pytest.mark.parametrize("kind", MEDIA)
def test_u1_rename_while_an_upload_writes_its_temporary_file(client, admin_user, project, storage_root, store,
                                                             upload_of, monkeypatch, kind):
    flow, conversation = chat_flow(project, admin_user)
    half_written, go_on = faults.hold_upload_half_written(monkeypatch)
    size = len(upload_of.data[kind])
    thread, outcome = in_thread(lambda: upload_of(kind, conversation, admin_user))
    assert half_written.wait(10), outcome
    staged = [p.stat().st_size for p in (storage_root / "runtime" / "message_uploads").rglob("*") if p.is_file()]
    response = rename(client, project)
    still_writing = thread.is_alive()
    go_on.set()
    thread.join(10)

    assert staged == [size // 2] and still_writing
    assert response.status_code == 200, response.text
    assert refusal(outcome) == RENAMED_MEANWHILE[kind]
    assert not flow_media(storage_root, project, kind, flow["group_id"]).exists()
    assert left_over(storage_root, store, flow) == ([], [])


@pytest.mark.parametrize("kind", MEDIA)
def test_u2_rename_while_an_upload_is_inside_the_flow_guard(client, admin_user, project, storage_root, store,
                                                            upload_of, monkeypatch, kind):
    flow, conversation = chat_flow(project, admin_user)
    inside, go_on = faults.hold_upload_inside_the_guard(monkeypatch)
    faults.short_rename_lock_wait(monkeypatch)
    data = upload_of.data[kind]
    thread, outcome = in_thread(lambda: client.post(f"/api/v1/flows/{flow['group_id']}/message-{kind}",
                                                    files={"file": ("upload", data)}))
    assert inside.wait(10), outcome
    # The rename request has both of its earlier writes to make: the module has no row yet and the session's
    # activity is due again.
    stamped = faults.session_activity_is_due(monkeypatch)
    registered = "SELECT name FROM project_modules WHERE project_id = ? AND name = ?"
    assert store._fetch_one(registered, [project["project_id"], OLD]) is None
    refused = rename(client, project)
    held_all_along = thread.is_alive()
    go_on.set()
    thread.join(10)

    assert refused.status_code == 409 and refused.json()["code"] == "module_rename_busy", refused.text
    assert refused.json()["details"]["busy"][0]["reason"] == "flow_lock_timeout"
    assert held_all_along and stamped and store._fetch_one(registered, [project["project_id"], OLD])
    assert not flow_media(storage_root, project, kind, renamed(flow)).exists()
    uploaded = outcome["value"]
    assert uploaded.status_code == 200, uploaded.text
    media = kind.rstrip("s")
    media_id = uploaded.json()[media][f"{media}_id"]

    again = rename(client, project)
    assert again.status_code == 200, again.text
    assert_served(client, renamed(flow), {kind: (media_id, data)})


@pytest.mark.parametrize("kind", MEDIA)
def test_a_failed_commit_keeps_the_rows_and_files_together(client, admin_user, project, storage_root, store,
                                                           upload_of, monkeypatch, kind):
    from flowgate.workspace.conversation.media import audio, image, text

    service = {"images": image, "texts": text, "audio": audio}[kind]
    flow, conversation = chat_flow(project, admin_user)
    with monkeypatch.context() as failing:
        faults.commit_fails(failing)
        with pytest.raises(RuntimeError, match="commit failed"):
            upload_of(kind, conversation, admin_user)
    assert left_over(storage_root, store, flow) == ([], [])

    stored = upload_of(kind, conversation, admin_user)
    with monkeypatch.context() as failing:
        faults.commit_fails(failing)
        with pytest.raises(RuntimeError, match="commit failed"):
            service.remove(flow["group_id"], stored.id, admin_user)
    assert_served(client, flow["group_id"], {kind: (stored.id, stored.data)})

    service.remove(flow["group_id"], stored.id, admin_user)
    assert left_over(storage_root, store, flow) == ([], [])


@pytest.mark.parametrize("kind", MEDIA)
def test_u3_upload_that_cannot_take_the_flow_lock(client, admin_user, project, storage_root, store, upload_of,
                                                  monkeypatch, kind):
    from flowgate.flow.graph.canvas import flow_guard

    flow, conversation = chat_flow(project, admin_user)
    faults.short_flow_lock_wait(monkeypatch)
    lock = flow_guard._flow_lock(flow["group_id"])
    assert lock.acquire(timeout=1)
    try:
        thread, outcome = in_thread(lambda: upload_of(kind, conversation, admin_user))
        thread.join(10)
    finally:
        lock.release()

    assert refusal(outcome) == FLOW_BUSY[kind]
    assert left_over(storage_root, store, flow) == ([], [])
