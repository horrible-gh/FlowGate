import pytest


@pytest.mark.parametrize("child", ["TR", "N", "nope"])
def test_design_template_child_that_is_not_a_template_is_not_found(token_client, child):
    response = token_client("P", scope="new").get(f"/api/v1/help/items/design_template/{child}")

    assert response.status_code == 404, response.text
    body = response.json()
    assert (body["ok"], body["http_status"]) == (False, 404)
    assert body["error_message"] == f"Unknown child '{child}' of help item 'design_template'"


def test_design_template_child_of_a_design_type_still_answers_after_a_refused_child(token_client):
    client = token_client("P", scope="new")

    refused = client.get("/api/v1/help/items/design_template/TR")
    answered = client.get("/api/v1/help/items/design_template/P")

    assert refused.status_code == 404, refused.text
    assert answered.status_code == 200, answered.text
    assert answered.json()["content"]["type_code"] == "P"
