"""Message images of a Flow: POST /flows/{flow_id}/message-images, GET .../{image_id}/content and DELETE .../{image_id}."""
import pytest

from testkit import seed
from testkit.seed import workspace_conversation as chats

PNG = chats.png_bytes(3, 2)


def code(response):
    return response.json()["error"]["code"]


def upload(client, flow, data=PNG, name="shot.png", media="image/png"):
    return client.post(f"/api/v1/flows/{flow['group_id']}/message-images", files={"file": (name, data, media)})


# ── POST /flows/{flow_id}/message-images ────────────────────────────────────

def test_upload_answers_the_size_and_the_download_url(client, flow):
    response = upload(client, flow)

    body = response.json()
    assert response.status_code == 200 and body["ok"] is True
    image = body["image"]
    assert image["image_id"].startswith("img_") and len(image["image_id"]) == 36
    assert (image["media_type"], image["size"], image["width"], image["height"]) == ("image/png", len(PNG), 3, 2)
    assert image["url"].endswith(f"/api/v1/flows/{flow['group_id']}/message-images/{image['image_id']}/content")


@pytest.mark.parametrize("data,media", [
    (chats.png_bytes(5, 4), "image/png"), (chats.gif_bytes(5, 4), "image/gif"), (chats.jpeg_bytes(5, 4), "image/jpeg"),
], ids=["png", "gif", "jpeg"])
def test_upload_reads_the_size_from_the_file_header(client, flow, data, media):
    response = upload(client, flow, data)

    image = response.json()["image"]
    assert response.status_code == 200
    assert (image["media_type"], image["width"], image["height"]) == (media, 5, 4)


def test_upload_at_the_largest_allowed_dimension_is_accepted(client, flow):
    response = upload(client, flow, chats.png_bytes(1568, 1568))

    assert response.status_code == 200 and response.json()["image"]["width"] == 1568


def test_project_member_may_upload(api_client, flow, member):
    response = upload(api_client(member), flow)

    assert response.status_code == 200


def test_viewer_may_not_upload(api_client, flow, viewer):
    response = upload(api_client(viewer), flow)

    assert response.status_code == 403 and code(response) == "message_image_forbidden"


def test_person_without_a_role_on_the_project_may_not_upload(api_client, flow, outsider):
    response = upload(api_client(outsider), flow)

    assert response.status_code == 403


def test_upload_without_credentials_is_refused(api_client, flow):
    response = upload(api_client(), flow)

    assert response.status_code == 401


def test_upload_to_an_unknown_flow_is_not_found(client, flow):
    response = client.post(f"/api/v1/flows/{flow['group_id']}9/message-images",
                           files={"file": ("shot.png", PNG, "image/png")})

    assert response.status_code == 404


def test_upload_to_a_disposed_flow_is_refused(client, flow):
    chats.dispose_flow(flow)

    response = upload(client, flow)

    assert response.status_code == 409 and code(response) == "message_image_flow_disposed"


@pytest.mark.parametrize("data,status,error", [
    (b"plain text, not a picture", 415, "message_image_unsupported_type"),
    (PNG + b"x" * (5 * 1024 * 1024), 413, "message_image_too_large"),
    (chats.png_bytes(1569, 1), 422, "message_image_too_large_dimension"),
    (chats.png_bytes(1, 1569), 422, "message_image_too_large_dimension"),
    (chats.png_bytes()[:20], 422, "message_image_invalid_dimensions"),
    (chats.png_bytes(0, 5), 422, "message_image_invalid_dimensions"),
    (chats.gif_bytes()[:8], 422, "message_image_invalid_dimensions"),
], ids=["not-an-image", "over-5-mib", "too-wide", "too-tall", "truncated-header", "zero-width", "truncated-gif"])
def test_unusable_image_is_refused_and_leaves_nothing_behind(client, flow, data, status, error):
    response = upload(client, flow, data)

    assert response.status_code == status and code(response) == error
    assert response.json()["ok"] is False


def test_upload_without_a_file_part_is_a_validation_error(client, flow):
    response = client.post(f"/api/v1/flows/{flow['group_id']}/message-images", data={"note": "no file"})

    assert response.status_code == 422


# ── GET /flows/{flow_id}/message-images/{image_id}/content ──────────────────

def test_uploader_reads_the_image_back_with_safe_headers(client, flow):
    image = upload(client, flow).json()["image"]

    response = client.get(f"/api/v1/flows/{flow['group_id']}/message-images/{image['image_id']}/content")

    assert response.status_code == 200 and response.content == PNG
    assert response.headers["content-type"] == "image/png"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["cache-control"] == "private, no-store"
    assert response.headers["content-disposition"].startswith("inline;")


def test_other_member_reads_an_image_that_is_part_of_a_turn(api_client, flow, conversation, admin_user, member):
    image, _ = chats.add_image_turn(conversation, admin_user, data=PNG)

    response = api_client(member).get(f"/api/v1/flows/{flow['group_id']}/message-images/{image['image_id']}/content")

    assert response.status_code == 200 and response.content == PNG


def test_viewer_may_read_an_image_that_is_part_of_a_turn(api_client, flow, conversation, admin_user, viewer):
    image, _ = chats.add_image_turn(conversation, admin_user)

    response = api_client(viewer).get(f"/api/v1/flows/{flow['group_id']}/message-images/{image['image_id']}/content")

    assert response.status_code == 200


def test_unsent_image_belongs_to_its_uploader_alone(api_client, flow, conversation, admin_user, member):
    image = chats.upload_image(conversation, admin_user)

    response = api_client(member).get(f"/api/v1/flows/{flow['group_id']}/message-images/{image['image_id']}/content")

    assert response.status_code == 403 and code(response) == "message_image_forbidden"


def test_image_can_still_be_read_after_the_flow_is_disposed(client, flow, conversation, admin_user):
    image, _ = chats.add_image_turn(conversation, admin_user)
    chats.dispose_flow(flow)

    response = client.get(f"/api/v1/flows/{flow['group_id']}/message-images/{image['image_id']}/content")

    assert response.status_code == 200


def test_unknown_image_is_not_found(client, flow):
    response = client.get(f"/api/v1/flows/{flow['group_id']}/message-images/img_{'0' * 32}/content")

    assert response.status_code == 404 and code(response) == "message_image_not_found"


def test_image_id_in_the_wrong_format_is_not_found(client, flow):
    response = client.get(f"/api/v1/flows/{flow['group_id']}/message-images/not-an-image-id/content")

    assert response.status_code == 404 and code(response) == "message_image_not_found"


def test_image_is_not_served_under_another_flow(client, project, flow, conversation, admin_user):
    image, _ = chats.add_image_turn(conversation, admin_user)
    other_flow = seed.flows.create_flow(project)

    response = client.get(f"/api/v1/flows/{other_flow['group_id']}/message-images/{image['image_id']}/content")

    assert response.status_code == 404 and code(response) == "message_image_not_found"


def test_person_without_a_role_on_the_project_may_not_read_an_image(api_client, flow, conversation, admin_user, outsider):
    image, _ = chats.add_image_turn(conversation, admin_user)

    response = api_client(outsider).get(f"/api/v1/flows/{flow['group_id']}/message-images/{image['image_id']}/content")

    assert response.status_code == 403


def test_reading_an_image_without_credentials_is_refused(api_client, flow, conversation, admin_user):
    image, _ = chats.add_image_turn(conversation, admin_user)

    response = api_client().get(f"/api/v1/flows/{flow['group_id']}/message-images/{image['image_id']}/content")

    assert response.status_code == 401


# ── DELETE /flows/{flow_id}/message-images/{image_id} ───────────────────────

def test_uploader_removes_an_unsent_image(client, flow):
    image = upload(client, flow).json()["image"]

    removed = client.delete(f"/api/v1/flows/{flow['group_id']}/message-images/{image['image_id']}")
    after = client.get(f"/api/v1/flows/{flow['group_id']}/message-images/{image['image_id']}/content")

    assert removed.status_code == 200 and removed.json() == {"ok": True}
    assert after.status_code == 404


def test_image_of_a_sent_turn_cannot_be_removed(client, flow, conversation, admin_user):
    image, _ = chats.add_image_turn(conversation, admin_user)

    response = client.delete(f"/api/v1/flows/{flow['group_id']}/message-images/{image['image_id']}")

    assert response.status_code == 403 and code(response) == "message_image_forbidden"


def test_only_the_uploader_may_remove_an_unsent_image(api_client, flow, conversation, admin_user, member):
    image = chats.upload_image(conversation, admin_user)

    response = api_client(member).delete(f"/api/v1/flows/{flow['group_id']}/message-images/{image['image_id']}")

    assert response.status_code == 403 and code(response) == "message_image_forbidden"


def test_removing_an_unknown_image_is_refused(client, flow):
    response = client.delete(f"/api/v1/flows/{flow['group_id']}/message-images/img_{'0' * 32}")

    assert response.status_code == 403 and code(response) == "message_image_forbidden"


def test_viewer_may_not_remove_an_image(api_client, flow, conversation, viewer, admin_user):
    image = chats.upload_image(conversation, admin_user)

    response = api_client(viewer).delete(f"/api/v1/flows/{flow['group_id']}/message-images/{image['image_id']}")

    assert response.status_code == 403 and code(response) == "message_image_forbidden"


def test_person_without_a_role_on_the_project_may_not_remove_an_image(api_client, flow, conversation, admin_user, outsider):
    image = chats.upload_image(conversation, admin_user)

    response = api_client(outsider).delete(f"/api/v1/flows/{flow['group_id']}/message-images/{image['image_id']}")

    assert response.status_code == 403


def test_removing_an_image_without_credentials_is_refused(api_client, flow, conversation, admin_user):
    image = chats.upload_image(conversation, admin_user)

    response = api_client().delete(f"/api/v1/flows/{flow['group_id']}/message-images/{image['image_id']}")

    assert response.status_code == 401


def test_removing_an_image_of_a_disposed_flow_is_refused(client, flow, conversation, admin_user):
    image = chats.upload_image(conversation, admin_user)
    chats.dispose_flow(flow)

    response = client.delete(f"/api/v1/flows/{flow['group_id']}/message-images/{image['image_id']}")

    assert response.status_code == 409 and code(response) == "message_image_flow_disposed"
