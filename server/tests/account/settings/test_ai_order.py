"""GET/PUT /api/v1/me/ai-order: the display order over the system AI and the user's own AI."""
import pytest

from testkit import seed


def cli_row(name, **extra):
    return {"name": name, "exec_type": "cli", "kind": "custom", "cli_command": "echo review", **extra}


def reasons(response):
    detail = response.json()["detail"]
    assert detail["code"] == "validation_failed"
    return {(error.get("index"), error["field"], error["reason"]) for error in detail["errors"]}


def system_order(client):
    return [row["id"] for row in client.get("/api/v1/system/ai-settings").json()["providers"]]


def order_of(client):
    return client.get("/api/v1/me/ai-order").json()["order"]


@pytest.fixture
def system_ai(client):
    """Three system AI in fallback order; the third one is switched off."""
    rows = [cli_row("S1"), cli_row("S2"), cli_row("S3", enabled=False)]
    return [row["id"] for row in client.put("/api/v1/system/ai-settings", json={"providers": rows}).json()["providers"]]


@pytest.fixture
def my_ai(user_client, system_ai):
    return user_client.put("/api/v1/me/ai-providers", json={"providers": [cli_row("Mine")]}).json()["providers"][0]["id"]


@pytest.fixture
def admin_ai(client, system_ai):
    return client.put("/api/v1/me/ai-providers", json={"providers": [cli_row("Admin AI")]}).json()["providers"][0]["id"]


def test_the_default_order_is_the_system_list_and_then_the_own_list(user_client, system_ai, my_ai):
    response = user_client.get("/api/v1/me/ai-order")

    assert response.status_code == 200
    assert response.json() == {"ok": True, "order": [*system_ai, my_ai], "customized": False, "linked_to_fallback": False}


def test_an_own_ai_can_be_placed_above_a_system_ai_without_touching_the_fallback_order(user_client, client, system_ai, my_ai, api_client):
    s1, s2, s3 = system_ai

    saved = user_client.put("/api/v1/me/ai-order", json={"order": [my_ai, s2, s1]})

    assert saved.status_code == 200
    assert saved.json() == {"ok": True, "order": [my_ai, s2, s1, s3], "customized": True, "linked_to_fallback": False,
                            "system_order_changed": False}
    assert order_of(user_client) == [my_ai, s2, s1, s3]
    assert system_order(client) == system_ai
    other = api_client(seed.users.create_user())
    assert other.get("/api/v1/me/ai-order").json()["order"] == system_ai


def test_an_ai_added_later_goes_last_and_a_deleted_one_drops_out(user_client, client, system_ai, my_ai):
    s1, s2, s3 = system_ai
    user_client.put("/api/v1/me/ai-order", json={"order": [my_ai, s2, s1, s3]})
    rows = [{**cli_row("S1"), "id": s1}, {**cli_row("S3", enabled=False), "id": s3}, cli_row("S4")]

    saved = client.put("/api/v1/system/ai-settings", json={"providers": rows}).json()["providers"]

    assert order_of(user_client) == [my_ai, s1, s3, saved[2]["id"]]


def test_an_order_with_an_unknown_ai_is_refused_and_the_saved_order_stays(user_client, client, system_ai, my_ai):
    s1, s2, s3 = system_ai
    user_client.put("/api/v1/me/ai-order", json={"order": [my_ai, s1]})
    foreign = client.put("/api/v1/me/ai-providers", json={"providers": [cli_row("Admin AI")]}).json()["providers"][0]["id"]

    unknown = user_client.put("/api/v1/me/ai-order", json={"order": ["no-such-ai"]})
    somebody_elses = user_client.put("/api/v1/me/ai-order", json={"order": [s1, foreign]})

    assert unknown.status_code == 422 and reasons(unknown) == {(0, "order", "unknown_provider")}
    assert somebody_elses.status_code == 422 and reasons(somebody_elses) == {(1, "order", "unknown_provider")}
    assert order_of(user_client) == [my_ai, s1, s2, s3]



def test_an_order_with_a_repeated_ai_is_refused(user_client, system_ai, my_ai):
    response = user_client.put("/api/v1/me/ai-order", json={"order": [my_ai, my_ai]})

    assert response.status_code == 422 and reasons(response) == {(None, "order", "duplicate_id")}
    assert user_client.get("/api/v1/me/ai-order").json()["customized"] is False


def test_an_order_longer_than_twice_the_list_limit_is_refused(user_client):
    response = user_client.put("/api/v1/me/ai-order", json={"order": [f"id{number}" for number in range(601)]})

    assert response.status_code == 422
    assert response.json()["detail"]["errors"] == [{"field": "order", "reason": "too_many", "max": 600}]


def test_a_save_without_an_order_is_refused(user_client):
    response = user_client.put("/api/v1/me/ai-order", json={})

    assert response.status_code == 422 and reasons(response) == {(None, "order", "not_a_list")}


def test_an_order_of_the_wrong_type_is_refused_before_any_check(user_client):
    response = user_client.put("/api/v1/me/ai-order", json={"order": "S1"})

    assert response.status_code == 422 and isinstance(response.json()["detail"], list)


def test_an_administrator_reorder_of_the_system_ai_becomes_the_fallback_order(client, user_client, system_ai, admin_ai, my_ai):
    s1, s2, s3 = system_ai

    saved = client.put("/api/v1/me/ai-order", json={"order": [s2, admin_ai, s3, s1]})

    assert saved.status_code == 200
    assert saved.json() == {"ok": True, "order": [s2, admin_ai, s3, s1], "customized": True, "linked_to_fallback": True,
                            "system_order_changed": True}
    assert system_order(client) == [s2, s3, s1]
    assert order_of(user_client) == [s2, s3, s1, my_ai]


def test_an_administrator_move_that_keeps_the_system_order_leaves_the_fallback_alone(client, system_ai, admin_ai):
    s1, s2, s3 = system_ai

    saved = client.put("/api/v1/me/ai-order", json={"order": [s1, admin_ai, s2, s3]})

    assert saved.status_code == 200 and saved.json()["system_order_changed"] is False
    assert system_order(client) == system_ai


def test_the_administrator_always_sees_the_current_fallback_order(client, system_ai, admin_ai):
    s1, s2, s3 = system_ai
    client.put("/api/v1/me/ai-order", json={"order": [admin_ai, s1, s2, s3]})
    rows = [{**cli_row("S3", enabled=False), "id": s3}, {**cli_row("S1"), "id": s1}, {**cli_row("S2"), "id": s2}]

    client.put("/api/v1/system/ai-settings", json={"providers": rows})

    read = client.get("/api/v1/me/ai-order")
    assert read.json()["order"] == [admin_ai, s3, s1, s2] and read.json()["linked_to_fallback"] is True


def test_the_order_routes_require_signing_in(anon_client):
    assert anon_client.get("/api/v1/me/ai-order").status_code == 401
    assert anon_client.put("/api/v1/me/ai-order", json={"order": []}).status_code == 401
