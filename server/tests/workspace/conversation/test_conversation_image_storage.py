"""Message images of a Flow: a folder that leads outside the storage root is refused (403 message_image_storage_outside_root)."""
from testkit.seed import workspace_conversation as chats

PNG = chats.png_bytes(3, 2)


def code(response):
    return response.json()["error"]["code"]


def outside(tmp_path):
    return tmp_path / "elsewhere"


def test_upload_is_refused_and_writes_nothing_beyond_the_link(client, flow, conversation, admin_user, tmp_path):
    chats.redirect_image_folder(chats.upload_image(conversation, admin_user), outside(tmp_path))

    response = client.post(f"/api/v1/flows/{flow['group_id']}/message-images",
                           files={"file": ("shot.png", PNG, "image/png")})

    assert response.status_code == 403 and code(response) == "message_image_storage_outside_root"
    assert response.json()["ok"] is False
    assert len(list((outside(tmp_path) / "images").iterdir())) == 1


def test_reading_the_image_is_refused(client, flow, conversation, admin_user, tmp_path):
    image = chats.upload_image(conversation, admin_user)
    chats.redirect_image_folder(image, outside(tmp_path))

    response = client.get(f"/api/v1/flows/{flow['group_id']}/message-images/{image['image_id']}/content")

    assert response.status_code == 403 and code(response) == "message_image_storage_outside_root"


def test_removing_the_image_is_refused_and_keeps_the_file(client, flow, conversation, admin_user, tmp_path):
    image = chats.upload_image(conversation, admin_user)
    chats.redirect_image_folder(image, outside(tmp_path))

    response = client.delete(f"/api/v1/flows/{flow['group_id']}/message-images/{image['image_id']}")

    assert response.status_code == 403 and code(response) == "message_image_storage_outside_root"
    assert (outside(tmp_path) / "images" / image["image_id"]).is_file()


def test_the_workers_download_of_a_linked_image_is_refused(worker_client, conversation, admin_user, tmp_path):
    image, _ = chats.add_image_turn(conversation, admin_user)
    chats.redirect_image_folder(image, outside(tmp_path))

    response = worker_client.get(f"/api/v1/conversation/{conversation['doc_id']}/images/{image['image_id']}/content")

    assert response.status_code == 403 and code(response) == "message_image_storage_outside_root"
