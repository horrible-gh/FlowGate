"""The user's question policy and the policy sections (qa, report, test)."""
import pytest

from testkit import seed

UNICODE_POLICY = "화면만 질문. 𠮷\n구현은 알아서."


def section_of(response, name):
    return next(section for section in response.json()["sections"] if section["section"] == name)


def test_a_new_user_reads_an_empty_question_policy(user_client):
    response = user_client.get("/api/v1/me/question-policy")

    assert response.status_code == 200 and response.json()["ok"] is True
    assert response.json()["body"] == "" and response.json()["updated_at"] is None


def test_a_saved_question_policy_is_read_back_exactly_and_can_be_cleared(user_client):
    saved = user_client.put("/api/v1/me/question-policy", json={"body": UNICODE_POLICY})

    assert saved.status_code == 200 and saved.json()["ok"] is True and saved.json()["body"] == UNICODE_POLICY
    assert user_client.get("/api/v1/me/question-policy").json()["body"] == UNICODE_POLICY
    cleared = user_client.put("/api/v1/me/question-policy", json={"body": ""})
    assert cleared.status_code == 200 and cleared.json()["body"] == ""
    assert user_client.get("/api/v1/me/question-policy").json()["body"] == ""


def test_a_question_policy_belongs_to_its_user(user_client, client):
    user_client.put("/api/v1/me/question-policy", json={"body": "Only mine."})

    assert client.get("/api/v1/me/question-policy").json()["body"] == ""
    assert user_client.get("/api/v1/me/question-policy").json()["body"] == "Only mine."


def test_a_question_policy_without_a_body_is_refused(user_client):
    assert user_client.put("/api/v1/me/question-policy", json={}).status_code == 422
    assert user_client.put("/api/v1/me/question-policy", json={"body": ["x"]}).status_code == 422


def test_a_question_policy_beyond_the_limit_is_refused_and_keeps_the_saved_one(user_client):
    user_client.put("/api/v1/me/question-policy", json={"body": UNICODE_POLICY})

    response = user_client.put("/api/v1/me/question-policy", json={"body": "a" * 4001})

    assert response.status_code == 422 and response.json()["detail"] == {"code": "question_policy_too_long"}
    assert user_client.get("/api/v1/me/question-policy").json()["body"] == UNICODE_POLICY
    assert user_client.put("/api/v1/me/question-policy", json={"body": "a" * 4000}).status_code == 200


def test_the_question_policy_requires_signing_in(anon_client, api_client):
    assert anon_client.get("/api/v1/me/question-policy").status_code == 401
    assert anon_client.put("/api/v1/me/question-policy", json={"body": "x"}).status_code == 401
    assert api_client(token="not-a-token").get("/api/v1/me/question-policy").status_code == 401


def test_the_sections_start_with_their_defaults_in_display_order(user_client):
    response = user_client.get("/api/v1/me/policy-sections")

    body = response.json()
    assert response.status_code == 200 and body["ok"] is True and body["max_chars"] == 4000
    assert [(s["section"], s["body"], s["enabled"], s["provider_id"]) for s in body["sections"]] == [
        ("qa", "", True, None), ("report", "", True, None), ("test", "", False, None)]


def test_a_section_is_saved_and_read_back(user_client):
    saved = user_client.put("/api/v1/me/policy-sections/report", json={"body": "Reports list changed files first.", "enabled": True})

    assert saved.status_code == 200 and saved.json()["ok"] is True
    assert (saved.json()["section"], saved.json()["body"], saved.json()["enabled"]) == ("report", "Reports list changed files first.", True)
    report = section_of(user_client.get("/api/v1/me/policy-sections"), "report")
    assert report["body"] == "Reports list changed files first." and report["enabled"] is True


def test_a_field_that_is_left_out_keeps_its_saved_value_and_null_goes_back_to_the_default(user_client):
    shared = seed.providers.register_provider()
    user_client.put("/api/v1/me/policy-sections/test", json={"body": "Tests name the rule.", "provider_id": shared["id"]})

    user_client.put("/api/v1/me/policy-sections/test", json={"enabled": True})
    kept = section_of(user_client.get("/api/v1/me/policy-sections"), "test")
    assert (kept["body"], kept["enabled"], kept["provider_id"]) == ("Tests name the rule.", True, shared["id"])

    user_client.put("/api/v1/me/policy-sections/test", json={"enabled": None, "provider_id": None})
    reset = section_of(user_client.get("/api/v1/me/policy-sections"), "test")
    assert (reset["body"], reset["enabled"], reset["provider_id"]) == ("Tests name the rule.", False, None)


def test_the_question_policy_is_the_qa_section_and_each_save_keeps_the_other_fields(user_client):
    shared = seed.providers.register_provider()
    user_client.put("/api/v1/me/question-policy", json={"body": "First text."})

    user_client.put("/api/v1/me/policy-sections/qa", json={"enabled": False, "provider_id": shared["id"]})
    after_settings = section_of(user_client.get("/api/v1/me/policy-sections"), "qa")
    assert (after_settings["body"], after_settings["enabled"], after_settings["provider_id"]) == ("First text.", False, shared["id"])

    user_client.put("/api/v1/me/question-policy", json={"body": "Second text."})
    after_text = section_of(user_client.get("/api/v1/me/policy-sections"), "qa")
    assert (after_text["body"], after_text["enabled"], after_text["provider_id"]) == ("Second text.", False, shared["id"])
    assert user_client.get("/api/v1/me/question-policy").json()["body"] == "Second text."


def test_sections_belong_to_their_user(user_client, client):
    user_client.put("/api/v1/me/policy-sections/report", json={"body": "Only mine.", "enabled": False})

    assert section_of(client.get("/api/v1/me/policy-sections"), "report")["body"] == ""
    assert section_of(client.get("/api/v1/me/policy-sections"), "report")["enabled"] is True


@pytest.mark.parametrize("path, payload", [
    ("/api/v1/me/policy-sections/summary", {"body": "x"}),
    ("/api/v1/me/policy-sections/qa", {"body": "x" * 4001}),
    ("/api/v1/me/policy-sections/qa", {"enabled": "maybe"}),
    ("/api/v1/me/policy-sections/qa", {"provider_id": "p" * 192}),
])
def test_an_invalid_section_or_value_is_refused_and_saves_nothing(user_client, path, payload):
    response = user_client.put(path, json=payload)

    assert response.status_code == 422
    assert [(s["body"], s["enabled"], s["provider_id"]) for s in user_client.get("/api/v1/me/policy-sections").json()["sections"]] == [
        ("", True, None), ("", True, None), ("", False, None)]


def test_a_policy_ai_that_the_user_cannot_pick_is_refused(user_client):
    response = user_client.put("/api/v1/me/policy-sections/qa", json={"provider_id": "no-such-ai"})

    assert response.status_code == 409 and response.json()["detail"] == {"code": "provider_unavailable"}
    assert section_of(user_client.get("/api/v1/me/policy-sections"), "qa")["provider_id"] is None


def test_a_system_ai_can_run_the_policy_check(user_client):
    shared = seed.providers.register_provider()

    response = user_client.put("/api/v1/me/policy-sections/qa", json={"provider_id": shared["id"]})

    assert response.status_code == 200 and response.json()["provider_id"] == shared["id"]
    assert section_of(user_client.get("/api/v1/me/policy-sections"), "qa")["provider_id"] == shared["id"]


def test_the_sections_require_signing_in(anon_client, api_client):
    assert anon_client.get("/api/v1/me/policy-sections").status_code == 401
    assert anon_client.put("/api/v1/me/policy-sections/qa", json={"body": "x"}).status_code == 401
    assert api_client(token="not-a-token").get("/api/v1/me/policy-sections").status_code == 401
