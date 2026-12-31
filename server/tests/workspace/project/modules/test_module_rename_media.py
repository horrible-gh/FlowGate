"""Changing a module identifier takes the images, pasted texts and audio of its Flows along, byte for byte."""
import pytest

from testkit.fakes import module_rename as faults
from testkit.seed import records as made_records
from testkit.seed import workspace_conversation as chats
from testkit.seed.module_rename import (
    MEDIA, OLD, assert_served, chat_flow, flow_media, media_url, rename, renamed, send_all_three,
    worktree_git_cannot_move)


@pytest.mark.parametrize("place", ["records", "work"])
def test_images_texts_and_audio_open_under_the_new_identifier(client, admin_user, project, storage_root, place):
    flow, conversation = chat_flow(project, admin_user)
    sent = send_all_three(conversation, admin_user)
    if place == "work":
        made_records.make_older(storage_root)

    response = rename(client, project)

    assert response.status_code == 200, response.text
    assert_served(client, renamed(flow), sent)
    for kind in MEDIA:
        assert not flow_media(storage_root, project, kind, flow["group_id"], place).exists(), kind
        assert flow_media(storage_root, project, kind, renamed(flow), place).is_dir(), kind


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
    flow, conversation = chat_flow(project, admin_user)
    sent = send_all_three(conversation, admin_user)
    old = flow_media(storage_root, project, "images", flow["group_id"])
    outside = tmp_path / "outside"
    outside.write_bytes(b"secret")
    (old / "a_link").symlink_to(outside)
    faults.after_the_copy(monkeypatch, lambda: (old / "late").write_bytes(b"late"))

    assert rename(client, project).status_code == 200

    assert sorted(p.name for p in old.iterdir()) == ["a_link", "late"]
    assert (old / "late").read_bytes() == b"late" and outside.read_bytes() == b"secret"
    new = flow_media(storage_root, project, "images", renamed(flow))
    assert [p.name for p in new.iterdir()] == [sent["images"][0]]
    assert_served(client, renamed(flow), sent)
