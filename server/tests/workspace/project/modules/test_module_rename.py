"""Changing the identifier of a module that has Flows and documents: ids, stored paths, files and refusals."""
import io
import json
import os
import threading
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

from testkit import db, git, seed
from testkit.seed import workspace_conversation as chats
from testkit.seed import workspace_project as workflows
from testkit.seed.graph_test_cards import make_graph

OLD, NEW = "old", "fresh"
FOREIGN_KEYS = ("SELECT t.relname AS tbl, c.conname AS name, c.condeferrable, c.condeferred FROM pg_constraint c "
                "JOIN pg_class t ON t.oid = c.conrelid WHERE c.contype = 'f' ORDER BY 1, 2")


def rename(client, project, new=NEW, module=OLD):
    return client.patch(f"/api/v1/projects/{project['project_id']}/modules/{module}", json={"name": new})


def module_names(client, project):
    items = client.get("/api/v1/modules", params={"project_id": project["project_id"]}).json()["items"]
    return [item["name"] for item in items]


def group_number(flow):
    return flow["group_id"].rsplit(".", 1)[-1]


def storage_folder(storage_root, project, module):
    return storage_root / "documents" / project["project_id"] / "main" / module


def flow_with_a_document(project, admin_user, storage_root, module=OLD):
    """A Flow of ``module`` with one requirement whose file sits where the storage layout puts it."""
    flow = seed.flows.create_flow(project, module=module)
    doc_id = f"{flow['group_id']}.0001-R"
    folder = storage_folder(storage_root, project, module) / group_number(flow)
    folder.mkdir(parents=True)
    front = (f"---\nproject: {project['project_id']}\nmodule: {module}\ngroup: {group_number(flow)}\n"
             f"group_id: {flow['group_id']}\ntype: R\ndoc_number: 0001-R\n---\n")
    (folder / "0001-R_requirement.md").write_text(front + f"see {doc_id}\n", encoding="utf-8")
    relative = f"documents/{project['project_id']}/main/{module}/{group_number(flow)}/0001-R_requirement.md"
    document = seed.documents.create_document(flow, admin_user, type_code="R", seq=1, file_path=relative)
    return flow, document


def test_rename_of_a_module_with_a_flow_changes_the_ids_and_the_stored_path(client, admin_user, project, storage_root):
    from flowgate.workspace.document.repository import documents
    from flowgate.workspace.project.repository import groups

    flow, document = flow_with_a_document(project, admin_user, storage_root)
    new_group = flow["group_id"].replace(f".{OLD}.", f".{NEW}.")
    new_doc = document["doc_id"].replace(f".{OLD}.", f".{NEW}.")

    response = rename(client, project)

    assert response.status_code == 200, response.text
    assert response.json()["renamed_groups"] == {flow["group_id"]: new_group}
    assert new_group != flow["group_id"]
    assert groups.get_by_id(flow["group_id"]) is None and groups.get_by_id(new_group)["module"] == NEW
    assert documents.get_by_id(document["doc_id"]) is None
    moved = documents.get_by_id(new_doc)
    assert moved["module"] == NEW and moved["group_id"] == new_group
    assert moved["file_path"] == f"documents/{project['project_id']}/main/{NEW}/{group_number(flow)}/0001-R_requirement.md"
    names = module_names(client, project)
    assert NEW in names and OLD not in names


def test_rename_moves_the_files_and_rewrites_the_ids_inside_them(client, admin_user, project, storage_root):
    flow, document = flow_with_a_document(project, admin_user, storage_root)
    new_group = flow["group_id"].replace(f".{OLD}.", f".{NEW}.")

    assert rename(client, project).status_code == 200

    assert not storage_folder(storage_root, project, OLD).exists()
    text = (storage_folder(storage_root, project, NEW) / group_number(flow) / "0001-R_requirement.md").read_text(
        encoding="utf-8")
    assert f"module: {NEW}\n" in text and f"group_id: {new_group}\n" in text
    assert f"see {new_group}.0001-R" in text


@pytest.mark.parametrize("folder", [0, 1], ids=["current", "archive"])
def test_test_report_original_stays_readable_after_the_rename(client, admin_user, project, storage_root,
                                                              report_originals, folder):
    flow = seed.flows.create_flow(project, module=OLD)
    doc_id = f"{flow['group_id']}.0001-TV"
    original = report_originals[folder] / f"{doc_id}.md"
    original.write_text(f"see {doc_id}\n", encoding="utf-8")
    seed.documents.create_document(flow, admin_user, type_code="TV", seq=1, file_path=str(original))
    new_doc = doc_id.replace(f".{OLD}.", f".{NEW}.")

    assert rename(client, project).status_code == 200

    response = client.get(f"/api/v1/documents/{new_doc}/content")
    assert response.status_code == 200 and response.json() == {"content": f"see {new_doc}\n"}
    assert [path.name for path in report_originals[folder].iterdir()] == [f"{new_doc}.md"]


def test_the_old_identifier_can_be_taken_by_another_module_after_the_rename(client, admin_user, project, storage_root):
    flow_with_a_document(project, admin_user, storage_root)
    other = seed.flows.create_flow(project, module="other")
    assert rename(client, project).status_code == 200

    response = rename(client, project, new=OLD, module="other")

    assert response.status_code == 200, response.text
    assert response.json()["renamed_groups"] == {other["group_id"]: other["group_id"].replace(".other.", f".{OLD}.")}


def test_rename_onto_an_existing_storage_folder_is_refused_and_changes_nothing(client, admin_user, project,
                                                                                storage_root):
    from flowgate.workspace.project.repository import groups

    flow, _document = flow_with_a_document(project, admin_user, storage_root)
    stray = storage_folder(storage_root, project, NEW)
    stray.mkdir(parents=True)
    (stray / "keep.txt").write_text("mine", encoding="utf-8")

    response = rename(client, project)

    body = response.json()
    assert response.status_code == 409 and body["ok"] is False and body["code"] == "module_rename_path_exists"
    assert [Path(path).resolve() for path in body["details"]["paths"]] == [stray.resolve()]
    assert (stray / "keep.txt").read_text(encoding="utf-8") == "mine"
    assert groups.get_by_id(flow["group_id"])["module"] == OLD
    assert (storage_folder(storage_root, project, OLD) / group_number(flow) / "0001-R_requirement.md").is_file()


def test_rename_onto_an_existing_worktree_folder_is_refused_and_names_the_branch(client, admin_user, project,
                                                                                 storage_root):
    from flowgate.infra.git.worktree.service import worktree_branch_name
    from flowgate.workspace.project.repository import groups

    flow, _document = flow_with_a_document(project, admin_user, storage_root)
    branch = worktree_branch_name(project["project_id"], NEW, flow["group_id"])
    worktree = storage_root / "src" / project["project_name"] / "flows" / NEW / group_number(flow) / "flow"
    worktree.mkdir(parents=True)

    response = rename(client, project)

    body = response.json()
    assert response.status_code == 409 and body["code"] == "module_rename_branch_exists"
    assert [(item["branch"], item["where"]) for item in body["details"]["branches"]] == [(branch, "worktree")]
    assert Path(body["details"]["branches"][0]["path"]).resolve() == worktree.resolve()
    assert groups.get_by_id(flow["group_id"])["module"] == OLD and not storage_folder(storage_root, project, NEW).exists()


def test_rename_onto_an_existing_local_branch_is_refused_and_names_the_branch(client, admin_user, project,
                                                                              storage_root):
    from flowgate.infra.git.worktree.service import worktree_branch_name

    flow, _document = flow_with_a_document(project, admin_user, storage_root)
    workflows.enable_git(project)
    base = storage_root / "src" / project["project_name"] / "branches" / "main"
    base.mkdir(parents=True)
    git.run(["init", "-b", "main", str(base)], base)
    git.run(["commit", "--allow-empty", "-m", "init"], base)
    branch = worktree_branch_name(project["project_id"], NEW, flow["group_id"])
    git.run(["branch", branch], base)

    response = rename(client, project)

    assert response.status_code == 409 and response.json()["code"] == "module_rename_branch_exists"
    assert response.json()["details"]["branches"] == [{"branch": branch, "where": "local"}]
    assert OLD in module_names(client, project)


def worktree_git_cannot_move(project, flow, storage_root):
    workflows.enable_git(project)
    (storage_root / "src" / project["project_name"] / "branches" / "main").mkdir(parents=True)
    worktree = storage_root / "src" / project["project_name"] / "flows" / OLD / group_number(flow) / "flow"
    worktree.mkdir(parents=True)
    (worktree / ".git").write_text("gitdir: /nowhere\n", encoding="utf-8")


def test_rename_whose_git_worktree_move_fails_is_rolled_back_completely(client, admin_user, project, storage_root):
    from flowgate.infra.git.worktree.service import worktree_branch_name
    from flowgate.workspace.document.repository import documents
    from flowgate.workspace.project.repository import groups

    flow, document = flow_with_a_document(project, admin_user, storage_root)
    worktree_git_cannot_move(project, flow, storage_root)
    old_branch = worktree_branch_name(project["project_id"], OLD, flow["group_id"])

    response = rename(client, project)

    body = response.json()
    assert response.status_code == 500 and body["ok"] is False and body["code"] == "module_rename_git_failed"
    assert body["details"] == {"branch": old_branch}
    assert groups.get_by_id(flow["group_id"])["module"] == OLD
    assert documents.get_by_id(document["doc_id"])["module"] == OLD
    assert not storage_folder(storage_root, project, NEW).exists()
    assert (storage_folder(storage_root, project, OLD) / group_number(flow) / "0001-R_requirement.md").is_file()
    assert OLD in module_names(client, project) and NEW not in module_names(client, project)


def test_rename_leaves_the_version_of_the_database_alone(client, admin_user, project, storage_root, store):
    flow, _document = flow_with_a_document(project, admin_user, storage_root)
    store._execute("DROP TABLE IF EXISTS alembic_version")
    store._execute("CREATE TABLE alembic_version AS SELECT group_id AS version_num FROM groups")

    assert rename(client, project).status_code == 200

    assert store._fetch_all("SELECT version_num FROM alembic_version") == [{"version_num": flow["group_id"]}]


@pytest.fixture
def deferral(store):
    """``deferral()``: whether and when PostgreSQL may defer each foreign key, by table and name."""
    if db.db_kind() != "postgres":
        pytest.skip("only PostgreSQL keeps this setting in the foreign key")
    return lambda: {(row["tbl"], row["name"]): (row["condeferrable"], row["condeferred"])
                    for row in store._fetch_all(FOREIGN_KEYS)}


def test_rename_leaves_every_foreign_key_as_deferrable_as_it_was(client, admin_user, project, storage_root, store,
                                                                 deferral):
    flow_with_a_document(project, admin_user, storage_root)
    table, name = next(key for key in deferral() if key[0] == "documents")
    store._execute(f'ALTER TABLE "{table}" ALTER CONSTRAINT "{name}" DEFERRABLE')
    before = deferral()
    assert [key for key, setting in before.items() if setting != (False, False)] == [(table, name)]

    assert rename(client, project).status_code == 200

    assert deferral() == before


def test_rename_checks_the_foreign_keys_before_git_even_when_all_were_deferrable(client, admin_user, project,
                                                                                 storage_root, store, deferral):
    from flowgate.workspace.document.core.module_rename import rename_module
    from flowgate.workspace.project.repository import groups

    flow, _document = flow_with_a_document(project, admin_user, storage_root)
    worktree_git_cannot_move(project, flow, storage_root)
    workflows.add_row_of_a_missing_group(f"{project['project_id']}.{OLD}.9999", "needs_its_group")
    for table, name in deferral():
        store._execute(f'ALTER TABLE "{table}" ALTER CONSTRAINT "{name}" DEFERRABLE')
    before = deferral()
    assert set(before.values()) == {(True, False)}

    with pytest.raises(Exception, match="needs_its_group"):
        rename_module(project["project_id"], OLD, NEW)

    assert deferral() == before
    assert groups.get_by_id(flow["group_id"])["module"] == OLD


def test_rename_that_fails_in_the_database_raises_that_error_and_leaves_the_foreign_keys(client, admin_user, project,
                                                                                         storage_root, store, deferral):
    from flowgate.workspace.document.core.module_rename import rename_module
    from flowgate.workspace.project.repository import groups

    flow, _document = flow_with_a_document(project, admin_user, storage_root)
    store._execute(f"ALTER TABLE groups ADD CONSTRAINT refuses_the_name CHECK (module <> '{NEW}')")
    before = deferral()

    with pytest.raises(Exception, match="refuses_the_name"):
        rename_module(project["project_id"], OLD, NEW)

    assert deferral() == before
    assert groups.get_by_id(flow["group_id"])["module"] == OLD


# ── files of the messages of a Flow ──────────────────────────────────────────────

MEDIA = ["images", "texts", "audio"]
MEDIA_FOLDER = {"images": "_message_images", "texts": "_message_texts", "audio": "_message_audio"}
RENAMED_MEANWHILE = {"images": (404, "message_image_flow_not_found"), "texts": (404, "message_text_flow_not_found"),
                     "audio": (404, "message_audio_forbidden")}
FLOW_BUSY = {"images": (409, "message_image_flow_busy"), "texts": (409, "message_text_flow_busy"),
             "audio": (409, "message_audio_flow_busy")}


def renamed(flow):
    return flow["group_id"].replace(f".{OLD}.", f".{NEW}.")


def chat_flow(project, admin_user):
    flow = seed.flows.create_flow(project, module=OLD)
    return flow, seed.conversations.create_conversation(flow, admin_user, title="Planning chat")


def flow_media(storage_root, project, kind, flow_id):
    return storage_root / "work" / MEDIA_FOLDER[kind] / project["project_id"] / flow_id


def media_url(kind, flow_id, media_id):
    return f"/api/v1/flows/{flow_id}/message-{kind}/{media_id}/content"


def send_all_three(conversation, admin_user, text="pasted\r\ntext\n"):
    """One image, pasted text and audio of the Flow: ``{kind: (id, stored bytes)}``."""
    picture, sound = chats.png_bytes(2, 3), bytes(range(256))
    return {
        "images": (chats.upload_image(conversation, admin_user, picture)["image_id"], picture),
        "texts": (chats.upload_text(conversation, admin_user, text)["text_id"], text.encode("utf-8")),
        "audio": (chats.add_audio(conversation, admin_user, data=sound)["audio_id"], sound),
    }


def assert_served(client, flow_id, sent):
    for kind, (media_id, data) in sent.items():
        response = client.get(media_url(kind, flow_id, media_id))
        assert response.status_code == 200, (kind, response.text)
        assert response.content == data, kind


def test_images_texts_and_audio_open_under_the_new_identifier(client, admin_user, project, storage_root):
    flow, conversation = chat_flow(project, admin_user)
    sent = send_all_three(conversation, admin_user)

    response = rename(client, project)

    assert response.status_code == 200, response.text
    assert_served(client, renamed(flow), sent)
    for kind in MEDIA:
        assert not flow_media(storage_root, project, kind, flow["group_id"]).exists(), kind


def test_a_pasted_text_that_names_the_old_flow_is_not_changed(client, admin_user, project, storage_root):
    flow, conversation = chat_flow(project, admin_user)
    text = f'see {flow["group_id"]}.0001-R\n{{"module": "{OLD}", "project": "{project["project_id"]}"}}\n'
    text_id = chats.upload_text(conversation, admin_user, text)["text_id"]

    assert rename(client, project).status_code == 200

    assert client.get(media_url("texts", renamed(flow), text_id)).content == text.encode("utf-8")


def test_media_stays_where_it_was_when_the_rename_fails_after_the_copy(client, admin_user, project, storage_root):
    flow, conversation = chat_flow(project, admin_user)
    sent = send_all_three(conversation, admin_user)
    worktree_git_cannot_move(project, flow, storage_root)

    response = rename(client, project)

    assert response.status_code == 500 and response.json()["code"] == "module_rename_git_failed"
    assert_served(client, flow["group_id"], sent)
    for kind in MEDIA:
        assert not flow_media(storage_root, project, kind, renamed(flow)).exists(), kind


@pytest.mark.parametrize("occupied", MEDIA)
def test_rename_onto_an_existing_media_folder_is_refused(client, admin_user, project, storage_root, occupied):
    from flowgate.workspace.project.repository import groups

    flow, conversation = chat_flow(project, admin_user)
    sent = send_all_three(conversation, admin_user)
    stray = flow_media(storage_root, project, occupied, renamed(flow))
    stray.mkdir(parents=True)
    (stray / "keep").write_bytes(b"mine")

    response = rename(client, project)

    assert response.status_code == 409 and response.json()["code"] == "module_rename_path_exists"
    assert (stray / "keep").read_bytes() == b"mine" and [p.name for p in stray.iterdir()] == ["keep"]
    assert groups.get_by_id(flow["group_id"])["module"] == OLD
    assert_served(client, flow["group_id"], sent)
    for kind in set(MEDIA) - {occupied}:
        assert not flow_media(storage_root, project, kind, renamed(flow)).exists(), kind


def test_a_file_that_was_not_copied_is_not_removed(client, admin_user, project, storage_root, tmp_path, monkeypatch):
    from flowgate.workspace.document.core import module_rename

    flow, conversation = chat_flow(project, admin_user)
    sent = send_all_three(conversation, admin_user)
    old = flow_media(storage_root, project, "images", flow["group_id"])
    outside = tmp_path / "outside"
    outside.write_bytes(b"secret")
    (old / "a_link").symlink_to(outside)
    real = module_rename._rewrite_attempt_markers          # runs right after the files were copied

    def a_file_arrives(*args, **kwargs):
        (old / "late").write_bytes(b"late")
        return real(*args, **kwargs)

    monkeypatch.setattr(module_rename, "_rewrite_attempt_markers", a_file_arrives)

    assert rename(client, project).status_code == 200

    assert sorted(p.name for p in old.iterdir()) == ["a_link", "late"]
    assert (old / "late").read_bytes() == b"late" and outside.read_bytes() == b"secret"
    new = flow_media(storage_root, project, "images", renamed(flow))
    assert [p.name for p in new.iterdir()] == [sent["images"][0]]
    assert_served(client, renamed(flow), sent)


# ── uploads while the identifier changes ─────────────────────────────────────────

@pytest.fixture
def upload_of(monkeypatch, tmp_path):
    """``upload_of(kind, conversation, user)``: one upload through the server's function; the voice engine is faked."""
    from flowgate.workspace.conversation.media import audio, image, text

    def convert(directory, data, temporary, m4a=False):
        out = temporary / "out.m4a"
        out.write_bytes(data)
        return out

    monkeypatch.setattr(audio.manager, "transcribe",
                        lambda *args, **kwargs: {"text": "spoken", "service": "fake", "elapsed_ms": 1})
    monkeypatch.setattr(audio.manager, "service_dir", lambda service: tmp_path)
    monkeypatch.setattr(audio, "convert", convert)
    calls = {"images": (image, "image", "image_id", chats.png_bytes()),
             "texts": (text, "text", "text_id", b"pasted"),
             "audio": (audio, "audio", "audio_id", b"sound")}

    def upload(kind, conversation, user):
        service, key, id_key, data = calls[kind]
        answer = service.upload(conversation["group_id"], SimpleNamespace(file=io.BytesIO(data)), user)
        return SimpleNamespace(id=answer[key][id_key], data=data)

    upload.data = {kind: call[3] for kind, call in calls.items()}
    return upload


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
    files = [str(p) for p in (storage_root / "work").glob("_message_*/**/*") if p.is_file()]
    rows = [row for table in ("message_images", "message_texts", "message_audio")
            for row in store._fetch_all(f"SELECT flow_id FROM {table} WHERE flow_id IN (?, ?)",
                                        [flow["group_id"], renamed(flow)])]
    return files, rows


@pytest.mark.parametrize("kind", MEDIA)
def test_u1_rename_while_an_upload_writes_its_temporary_file(client, admin_user, project, storage_root, store,
                                                             upload_of, monkeypatch, kind):
    from flowgate.workspace.conversation.media import folders

    flow, conversation = chat_flow(project, admin_user)
    half_written, go_on = threading.Event(), threading.Event()
    size = len(upload_of.data[kind])

    class PausedWrite:
        """The stream of the staged file: half of the bytes reach the disk, the rest wait for ``go_on``."""

        def __init__(self, stream):
            self.stream = stream

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            self.stream.close()

        def write(self, data):
            self.stream.write(data[:len(data) // 2])
            self.stream.flush()
            half_written.set()
            assert go_on.wait(10)
            self.stream.write(data[len(data) // 2:])

    def fdopen(fd, mode):
        return PausedWrite(os.fdopen(fd, mode))

    monkeypatch.setattr(folders, "os", SimpleNamespace(**{**vars(os), "fdopen": fdopen}))     # this module only
    thread, outcome = in_thread(lambda: upload_of(kind, conversation, admin_user))
    assert half_written.wait(10), outcome
    staged = [p.stat().st_size for p in (storage_root / "work" / "_message_upload_tmp").rglob("*") if p.is_file()]
    response = rename(client, project)
    still_writing = thread.is_alive()
    go_on.set()
    thread.join(10)

    assert staged == [size // 2] and still_writing
    assert response.status_code == 200, response.text
    assert refusal(outcome) == RENAMED_MEANWHILE[kind]
    assert not flow_media(storage_root, project, kind, flow["group_id"]).exists()
    assert left_over(storage_root, store, flow) == ([], [])


def hold_upload_inside_the_guard(monkeypatch):
    """``(inside, go_on)``: an upload stops as it moves its staged file into place, under the Flow guard."""
    inside, go_on = threading.Event(), threading.Event()
    real = os.replace

    def held(src, dst, *args, **kwargs):
        if "_message_upload_tmp" in str(src):
            inside.set()
            assert go_on.wait(10)
        return real(src, dst, *args, **kwargs)

    monkeypatch.setattr(os, "replace", held)
    return inside, go_on


@pytest.mark.parametrize("kind", MEDIA)
def test_u2_rename_while_an_upload_is_inside_the_flow_guard(client, admin_user, project, storage_root, store,
                                                            upload_of, monkeypatch, kind):
    from flowgate.account.identity.auth import middleware, session_store
    from flowgate.workspace.document.core import module_rename

    flow, conversation = chat_flow(project, admin_user)
    inside, go_on = hold_upload_inside_the_guard(monkeypatch)
    monkeypatch.setattr(module_rename, "lock_wait_sec", lambda: 0.5)
    data = upload_of.data[kind]
    thread, outcome = in_thread(lambda: client.post(f"/api/v1/flows/{flow['group_id']}/message-{kind}",
                                                    files={"file": ("upload", data)}))
    assert inside.wait(10), outcome
    # The rename request has both of its earlier writes to make: the module has no row yet and the session's
    # activity is due again.
    stamped, real_touch = [], session_store.touch_session
    monkeypatch.setattr(session_store, "touch_session", lambda sid: (real_touch(sid), stamped.append(sid)))
    middleware._activity_seen.clear()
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


def commit_fails(monkeypatch):
    """Every transaction opened from here on rolls back where it would commit."""
    from flowgate.infra.db.connection import get_store

    store_class = type(get_store())
    real = store_class._transaction_frame

    @contextmanager
    def frame(self):
        with real(self):
            yield self
            raise RuntimeError("commit failed")

    monkeypatch.setattr(store_class, "_transaction_frame", frame)


@pytest.mark.parametrize("kind", MEDIA)
def test_a_failed_commit_keeps_the_rows_and_files_together(client, admin_user, project, storage_root, store,
                                                           upload_of, monkeypatch, kind):
    from flowgate.workspace.conversation.media import audio, image, text

    service = {"images": image, "texts": text, "audio": audio}[kind]
    flow, conversation = chat_flow(project, admin_user)
    with monkeypatch.context() as failing:
        commit_fails(failing)
        with pytest.raises(RuntimeError, match="commit failed"):
            upload_of(kind, conversation, admin_user)
    assert left_over(storage_root, store, flow) == ([], [])

    stored = upload_of(kind, conversation, admin_user)
    with monkeypatch.context() as failing:
        commit_fails(failing)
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
    monkeypatch.setattr(flow_guard, "FLOW_LOCK_WAIT_SEC", 0.2)
    lock = flow_guard._flow_lock(flow["group_id"])
    assert lock.acquire(timeout=1)
    try:
        thread, outcome = in_thread(lambda: upload_of(kind, conversation, admin_user))
        thread.join(10)
    finally:
        lock.release()

    assert refusal(outcome) == FLOW_BUSY[kind]
    assert left_over(storage_root, store, flow) == ([], [])


# ── the workspace of a card when the project keeps its storage elsewhere ─────────

@pytest.fixture
def split_storage(client, project, storage_root, tmp_path, monkeypatch):
    """The default storage is ``storage_root`` (the saved system setting, no environment variable) and the project
    keeps its own storage in another folder."""
    from flowgate.account.settings.repository import system_settings
    from flowgate.infra.storage import paths
    from flowgate.workspace.project.repository import projects

    system_settings.set_value("storage_root", str(storage_root))       # before the variable goes: never ./storage
    monkeypatch.delenv("FLOWGATE_STORAGE_DIR", raising=False)
    other = tmp_path / "project-storage"
    other.mkdir()
    pid = project["project_id"]
    projects.upsert_settings(pid, {**(projects.get_settings(pid) or {}), "storage_root_override": str(other)})
    assert paths.get_storage_root() == storage_root
    assert paths.get_storage_root(pid) == other
    return other


@pytest.fixture
def card_workspace(split_storage, project, admin_user, store, git_remote):
    """A Flow of the module with an active card attempt whose workspace is prepared, its run waiting."""
    from flowgate.flow.graph.run.execution import workspace
    from flowgate.infra.git import config
    from flowgate.infra.git.worktree import service

    pid = project["project_id"]
    flow = seed.flows.create_flow(project, module=OLD)
    graph = make_graph(flow, admin_user, store)
    config.save_config(pid, {"repo_url": git_remote().bare.as_uri(), "provider": "generic",
                             "base_branch": "main", "enabled": True})
    assert service.ensure_worktree(pid, OLD, flow["group_id"]) == "ok"
    attempt_id = graph.attempt("ts", input_commit=None, prepared=False)
    graph.run_status("running")
    workspace.prepare_attempt(attempt_id, project_id=pid, group_id=flow["group_id"])
    store._execute("UPDATE graph_runs SET status = 'idle', idle_reason = 'waiting' WHERE run_id = ?", [graph.run_id])
    directory = workspace.location(workspace.attempt(attempt_id), pid)[0]
    return SimpleNamespace(flow=flow, attempt_id=attempt_id, marker=directory / "owner.json",
                           root=workspace.source_root(attempt_id))


def test_a_card_workspace_is_still_used_after_the_rename_of_a_project_with_its_own_storage(
        client, project, storage_root, card_workspace):
    from flowgate.flow.graph.run.execution import workspace

    flow = card_workspace.flow

    response = rename(client, project)

    assert response.status_code == 200, response.text
    owner = json.loads(card_workspace.marker.read_text(encoding="utf-8"))
    assert owner["group_id"] == renamed(flow)
    tree = storage_root / "src" / project["project_name"] / "flows" / NEW / group_number(flow) / "flow"
    assert Path(owner["repository"]) == tree.resolve() and tree.is_dir()
    assert workspace.source_root(card_workspace.attempt_id) == card_workspace.root


def test_a_failed_rename_puts_the_owner_marker_back(project, card_workspace, monkeypatch):
    from flowgate.workspace.document.core import module_rename

    original = card_workspace.marker.read_bytes()
    seen = {}

    def database_fails(store, rw):
        seen.update(json.loads(card_workspace.marker.read_text(encoding="utf-8")))
        raise RuntimeError("database write failed")

    monkeypatch.setattr(module_rename, "rewrite_database", database_fails)

    with pytest.raises(RuntimeError, match="database write failed"):
        module_rename.rename_module(project["project_id"], OLD, NEW)

    assert seen["group_id"] == renamed(card_workspace.flow)          # it was rewritten before the failure
    assert card_workspace.marker.read_bytes() == original


def test_an_owner_marker_keeps_a_repository_that_did_not_move(project, storage_root, tmp_path):
    from flowgate.infra.storage import paths
    from flowgate.workspace.document.core import module_rename
    from flowgate.workspace.project.repository.module_rename import KeyRewriter

    flow = seed.flows.create_flow(project, module=OLD)
    name = paths.project_dir_name(project["project_id"])
    rw = KeyRewriter(project["project_id"], OLD, NEW, name)
    elsewhere = str(tmp_path / flow["group_id"] / "repository")       # the old Flow id in it, no worktree of the rename
    assert rw.text(elsewhere) != elsewhere
    marker = paths.get_storage_root() / "graph_attempts" / name / "attempt" / "owner.json"
    marker.parent.mkdir(parents=True)
    marker.write_text(json.dumps({"group_id": flow["group_id"], "repository": elsewhere}), encoding="utf-8")

    module_rename._rewrite_attempt_markers(project["project_id"], rw, [flow["group_id"]], [], [])

    assert json.loads(marker.read_text(encoding="utf-8")) == {"group_id": renamed(flow), "repository": elsewhere}
