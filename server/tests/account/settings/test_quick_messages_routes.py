"""GET/POST/PATCH/DELETE /api/v1/me/quick-messages: the signed-in account's own chat quick messages; another account's
row answers 404 like a missing one, and a PATCH checks the row before its body."""
import pytest

URL = "/api/v1/me/quick-messages"
INT32_MAX = 2**31 - 1


def add(client, **fields):
    body = {"title": "Greeting", "message": "Hello", **fields}
    response = client.post(URL, json=body)
    assert response.status_code == 201, response.json()
    return response.json()


def titles(client):
    return [row["title"] for row in client.get(URL).json()["data"]]


def test_a_new_account_has_no_quick_messages(user_client):
    response = user_client.get("/api/v1/me/quick-messages")

    assert response.status_code == 200
    assert response.json() == {"data": []}


def test_a_quick_message_is_saved_trimmed_and_once_by_default(user_client):
    body = {"title": "  Greeting  ", "message": "  Hello there \n"}

    response = user_client.post("/api/v1/me/quick-messages", json=body)

    assert response.status_code == 201
    created = response.json()
    assert (created["title"], created["message"]) == ("Greeting", "Hello there")
    assert (created["kind"], created["sort_order"]) == ("once", 0)
    assert created["id"] and created["updated_at"] and "user_id" not in created
    assert user_client.get("/api/v1/me/quick-messages").json()["data"] == [created]


def test_a_sticky_quick_message_keeps_its_kind_and_order(user_client):
    created = add(user_client, kind="sticky", sort_order=7)

    assert (created["kind"], created["sort_order"]) == ("sticky", 7)


def test_the_list_follows_the_sort_order(user_client):
    add(user_client, title="Third", sort_order=3)
    add(user_client, title="First", sort_order=1)
    add(user_client, title="Second", sort_order=2)

    assert titles(user_client) == ["First", "Second", "Third"]


@pytest.mark.parametrize("fields", [
    {"title": "   "}, {"title": "x" * 13}, {"title": None}, {"message": "  "}, {"message": None},
])
def test_a_title_or_message_that_is_blank_or_too_long_is_refused(user_client, fields):
    response = user_client.post("/api/v1/me/quick-messages", json={"title": "Greeting", "message": "Hello", **fields})

    assert response.status_code == 422
    assert titles(user_client) == []


@pytest.mark.parametrize("fields", [{"kind": "always"}, {"sort_order": INT32_MAX + 1}, {"sort_order": -INT32_MAX - 2}])
def test_a_kind_or_sort_order_the_store_cannot_keep_is_refused(user_client, fields):
    response = user_client.post("/api/v1/me/quick-messages", json={"title": "Greeting", "message": "Hello", **fields})

    assert response.status_code == 422
    assert titles(user_client) == []


def test_a_patch_changes_only_the_fields_it_sends(user_client):
    created = add(user_client, kind="sticky", sort_order=4)

    edit = {"title": " Thanks ", "message": " Thank you "}

    response = user_client.patch(f"/api/v1/me/quick-messages/{created['id']}", json=edit)

    assert response.status_code == 200
    assert response.json() == {**created, "title": "Thanks", "message": "Thank you",
                               "updated_at": response.json()["updated_at"]}
    assert user_client.get("/api/v1/me/quick-messages").json()["data"] == [response.json()]


def test_a_patch_can_change_the_kind_and_the_sort_order(user_client):
    created = add(user_client)

    response = user_client.patch(f"/api/v1/me/quick-messages/{created['id']}", json={"kind": "sticky", "sort_order": 9})

    assert response.status_code == 200
    assert (response.json()["kind"], response.json()["sort_order"]) == ("sticky", 9)


@pytest.mark.parametrize("fields", [{"title": None}, {"message": None}, {"kind": None}, {"sort_order": None}])
def test_a_patch_field_sent_as_null_is_refused(user_client, fields):
    created = add(user_client)

    response = user_client.patch(f"/api/v1/me/quick-messages/{created['id']}", json=fields)

    assert response.status_code == 422
    assert user_client.get("/api/v1/me/quick-messages").json()["data"] == [created]


@pytest.mark.parametrize("fields", [{"title": " "}, {"title": "x" * 13}, {"message": " "}, {"kind": "always"}])
def test_a_patch_with_a_bad_value_is_refused_and_changes_nothing(user_client, fields):
    created = add(user_client)

    response = user_client.patch(f"/api/v1/me/quick-messages/{created['id']}", json=fields)

    assert response.status_code == 422
    assert user_client.get("/api/v1/me/quick-messages").json()["data"] == [created]


def test_a_patch_body_error_keeps_the_usual_422_shape(user_client):
    created = add(user_client)

    response = user_client.patch(f"/api/v1/me/quick-messages/{created['id']}", json={"kind": "always"})

    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"][0] == "body"


def test_a_missing_row_is_404_before_the_body_is_checked(user_client):
    response = user_client.patch(f"/api/v1/me/quick-messages/999999", json={"kind": "always"})

    assert response.status_code == 404
    assert response.json()["detail"] == "Quick message not found"


@pytest.mark.parametrize("message_id", [0, -1, INT32_MAX + 1])
def test_an_id_no_row_can_have_is_404(user_client, message_id):
    patched = user_client.patch(f"/api/v1/me/quick-messages/{message_id}", json={"title": "Thanks"})
    deleted = user_client.delete(f"/api/v1/me/quick-messages/{message_id}")

    assert (patched.status_code, deleted.status_code) == (404, 404)


def test_another_account_cannot_see_edit_or_delete_a_quick_message(user_client, client):
    created = add(user_client)

    patched = client.patch(f"/api/v1/me/quick-messages/{created['id']}", json={"title": "Taken"})
    deleted = client.delete(f"/api/v1/me/quick-messages/{created['id']}")

    assert (patched.status_code, deleted.status_code) == (404, 404)
    assert client.get("/api/v1/me/quick-messages").json() == {"data": []}
    assert user_client.get("/api/v1/me/quick-messages").json()["data"] == [created]


def test_a_deleted_quick_message_is_gone(user_client):
    created = add(user_client)

    deleted = user_client.delete(f"/api/v1/me/quick-messages/{created['id']}")

    assert deleted.status_code == 200 and deleted.json() == {"detail": "deleted"}
    assert titles(user_client) == []
    assert user_client.delete(f"/api/v1/me/quick-messages/{created['id']}").status_code == 404


def test_quick_messages_need_a_signed_in_account(api_client):
    anonymous = api_client()

    assert anonymous.get("/api/v1/me/quick-messages").status_code == 401
    assert anonymous.post("/api/v1/me/quick-messages", json={"title": "A", "message": "B"}).status_code == 401
    assert anonymous.patch(f"/api/v1/me/quick-messages/1", json={"title": "Thanks"}).status_code == 401
    assert anonymous.delete(f"/api/v1/me/quick-messages/1").status_code == 401
