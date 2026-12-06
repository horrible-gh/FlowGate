"""Document type templates: registry, locale bodies and the body a new document starts from."""
import pytest

KO_BODY = "# Design\n\nKorean body text"
EN_BODY = "# Design\n\nEnglish body text"


def register(client, project_id, content=KO_BODY, locale="ko", type_code="D"):
    response = client.post(f"/api/v1/projects/{project_id}/templates",
                           json={"type_code": type_code, "locale": locale, "content": content})
    assert response.status_code == 201, response.text
    return response.json()


def test_register_template_creates_an_inactive_registry_row_with_the_first_body(client, project):
    created = register(client, project["project_id"])

    assert created["type_code"] == "D" and not created["is_active"]
    assert created["locales"] == ["ko"]
    listed = client.get(f"/api/v1/projects/{project['project_id']}/templates", params={"type_code": "D"}).json()
    assert [row["id"] for row in listed["templates"]] == [created["id"]]


def test_register_template_for_another_locale_reuses_the_registry_row(client, project):
    pid = project["project_id"]
    first = register(client, pid, locale="ko")

    second = register(client, pid, content=EN_BODY, locale="en")

    assert second["id"] == first["id"] and sorted(second["locales"]) == ["en", "ko"]


@pytest.mark.parametrize("payload", [
    {"type_code": "D", "locale": "fr", "content": KO_BODY},
    {"type_code": "D", "locale": "ko", "content": "   "},
    {"type_code": "D", "locale": "ko", "content": "x" * 600000},
    {"locale": "ko", "content": KO_BODY},
])
def test_register_template_with_invalid_input_is_refused(client, project, payload):
    response = client.post(f"/api/v1/projects/{project['project_id']}/templates", json=payload)

    assert response.status_code == 422


def test_template_list_is_limited_to_the_given_type(client, project):
    pid = project["project_id"]
    register(client, pid, type_code="D")
    register(client, pid, type_code="P")

    everything = client.get(f"/api/v1/projects/{pid}/templates").json()["templates"]
    only_p = client.get(f"/api/v1/projects/{pid}/templates", params={"type_code": "P"}).json()["templates"]

    assert {row["type_code"] for row in everything} == {"D", "P"}
    assert [row["type_code"] for row in only_p] == ["P"]


def test_template_contents_list_names_each_locale_without_the_body(client, project):
    pid = project["project_id"]
    template_id = register(client, pid)["id"]
    client.put(f"/api/v1/projects/{pid}/templates/{template_id}/contents/en", json={"content": EN_BODY})

    response = client.get(f"/api/v1/projects/{pid}/templates/{template_id}/contents")

    assert response.status_code == 200
    contents = response.json()["contents"]
    assert sorted(row["locale"] for row in contents) == ["en", "ko"]
    assert all("content" not in row for row in contents)


def test_put_content_creates_then_replaces_one_locale_body(client, project):
    pid = project["project_id"]
    template_id = register(client, pid)["id"]

    created = client.put(f"/api/v1/projects/{pid}/templates/{template_id}/contents/en", json={"content": EN_BODY})
    replaced = client.put(f"/api/v1/projects/{pid}/templates/{template_id}/contents/en", json={"content": "# New"})

    assert created.status_code == 200 and created.json()["created"] is True
    assert replaced.status_code == 200 and replaced.json()["created"] is False
    read = client.get(f"/api/v1/projects/{pid}/templates/{template_id}/contents/en")
    assert read.status_code == 200 and read.json()["content"] == "# New"


@pytest.mark.parametrize("locale, content", [("fr", KO_BODY), ("en", "  ")])
def test_put_content_with_invalid_input_is_refused(client, project, locale, content):
    pid = project["project_id"]
    template_id = register(client, pid)["id"]

    response = client.put(f"/api/v1/projects/{pid}/templates/{template_id}/contents/{locale}",
                          json={"content": content})

    assert response.status_code == 422


def test_content_routes_of_a_missing_template_are_not_found(client, project):
    pid = project["project_id"]

    listed = client.get(f"/api/v1/projects/{pid}/templates/987654/contents")
    read = client.get(f"/api/v1/projects/{pid}/templates/987654/contents/ko")
    put = client.put(f"/api/v1/projects/{pid}/templates/987654/contents/ko", json={"content": KO_BODY})
    deleted = client.delete(f"/api/v1/projects/{pid}/templates/987654/contents/ko")

    assert [listed.status_code, read.status_code, put.status_code, deleted.status_code] == [404] * 4


def test_read_content_of_a_locale_that_was_never_written_is_not_found(client, project):
    pid = project["project_id"]
    template_id = register(client, pid)["id"]

    response = client.get(f"/api/v1/projects/{pid}/templates/{template_id}/contents/ja")

    assert response.status_code == 404


def test_delete_content_keeps_the_ko_body_while_other_locales_exist(client, project):
    pid = project["project_id"]
    template_id = register(client, pid)["id"]
    client.put(f"/api/v1/projects/{pid}/templates/{template_id}/contents/en", json={"content": EN_BODY})

    refused = client.delete(f"/api/v1/projects/{pid}/templates/{template_id}/contents/ko")
    removed = client.delete(f"/api/v1/projects/{pid}/templates/{template_id}/contents/en")

    assert refused.status_code == 409
    assert removed.status_code == 200 and removed.json()["locale"] == "en"
    assert client.get(f"/api/v1/projects/{pid}/templates/{template_id}/contents/en").status_code == 404


def test_delete_content_of_a_locale_without_a_body_is_not_found(client, project):
    pid = project["project_id"]
    template_id = register(client, pid)["id"]

    response = client.delete(f"/api/v1/projects/{pid}/templates/{template_id}/contents/ja")

    assert response.status_code == 404


def test_patch_template_activates_and_deactivates_the_registry_row(client, project):
    pid = project["project_id"]
    template_id = register(client, pid)["id"]

    activated = client.patch(f"/api/v1/projects/{pid}/templates/{template_id}", json={"is_active": 1})
    deactivated = client.patch(f"/api/v1/projects/{pid}/templates/{template_id}", json={"is_active": 0})

    assert activated.status_code == 200 and activated.json()["is_active"]
    assert deactivated.status_code == 200 and not deactivated.json()["is_active"]


@pytest.mark.parametrize("payload", [{"is_active": "yes"}, {"is_active": [1]}])
def test_patch_template_with_an_invalid_body_is_refused_and_keeps_the_row_inactive(client, project, payload):
    pid = project["project_id"]
    template_id = register(client, pid)["id"]

    response = client.patch(f"/api/v1/projects/{pid}/templates/{template_id}", json=payload)

    assert response.status_code == 422
    row = next(row for row in client.get(f"/api/v1/projects/{pid}/templates").json()["templates"] if row["id"] == template_id)
    assert not row["is_active"]


def test_patch_template_of_a_missing_template_is_not_found(client, project):
    response = client.patch(f"/api/v1/projects/{project['project_id']}/templates/987654", json={"is_active": 1})

    assert response.status_code == 404


def test_delete_template_removes_the_registry_row(client, project):
    pid = project["project_id"]
    template_id = register(client, pid)["id"]

    first = client.delete(f"/api/v1/projects/{pid}/templates/{template_id}")
    second = client.delete(f"/api/v1/projects/{pid}/templates/{template_id}")

    assert first.status_code == 200 and first.json() == {"detail": "deleted"}
    assert second.status_code == 404
    assert client.get(f"/api/v1/projects/{pid}/templates").json()["templates"] == []


def test_active_template_resolves_the_project_body_for_the_requested_locale(client, project):
    pid = project["project_id"]
    template_id = register(client, pid)["id"]
    client.put(f"/api/v1/projects/{pid}/templates/{template_id}/contents/en", json={"content": EN_BODY})
    client.patch(f"/api/v1/projects/{pid}/templates/{template_id}", json={"is_active": 1})

    english = client.get(f"/api/v1/projects/{pid}/templates/active/D", headers={"x-locale": "en"})
    japanese = client.get(f"/api/v1/projects/{pid}/templates/active/D", headers={"x-locale": "ja"})

    assert english.status_code == 200
    assert english.json()["content"] == EN_BODY and english.json()["resolution"] == "exact"
    assert english.json()["scope"] == "project"
    assert japanese.json()["content"] == KO_BODY and japanese.json()["resolution"] == "fallback-ko"
    assert japanese.json()["resolved_locale"] == "ko"


def test_active_template_without_a_project_body_uses_the_global_one(client, project):
    response = client.get(f"/api/v1/projects/{project['project_id']}/templates/active/D")

    assert response.status_code == 200
    assert response.json()["scope"] == "global" and response.json()["resolution"].startswith("global")
    assert response.json()["content"]


def test_active_template_meta_lists_the_available_locales(client, project):
    pid = project["project_id"]
    template_id = register(client, pid)["id"]
    client.patch(f"/api/v1/projects/{pid}/templates/{template_id}", json={"is_active": 1})

    response = client.get(f"/api/v1/projects/{pid}/templates/active/D/meta", headers={"x-locale": "en"})

    assert response.status_code == 200
    assert response.json()["available_locales"] == ["ko"] and response.json()["resolution"] == "fallback-ko"


def test_active_template_of_an_unknown_type_is_not_found(client, project):
    pid = project["project_id"]

    body = client.get(f"/api/v1/projects/{pid}/templates/active/NOPE")
    meta = client.get(f"/api/v1/projects/{pid}/templates/active/NOPE/meta")

    assert [body.status_code, meta.status_code] == [404, 404]


def test_templates_are_refused_without_a_role_on_the_project(api_client, client, outsider, project):
    outsider_client = api_client(outsider)
    pid = project["project_id"]
    template_id = register(client, pid)["id"]

    listed = outsider_client.get(f"/api/v1/projects/{pid}/templates")
    created = outsider_client.post(f"/api/v1/projects/{pid}/templates",
                                   json={"type_code": "D", "locale": "ko", "content": KO_BODY})
    contents = outsider_client.get(f"/api/v1/projects/{pid}/templates/{template_id}/contents")
    one = outsider_client.get(f"/api/v1/projects/{pid}/templates/{template_id}/contents/ko")
    put = outsider_client.put(f"/api/v1/projects/{pid}/templates/{template_id}/contents/ko", json={"content": "x"})
    removed = outsider_client.delete(f"/api/v1/projects/{pid}/templates/{template_id}/contents/ko")
    patched = outsider_client.patch(f"/api/v1/projects/{pid}/templates/{template_id}", json={"is_active": 1})
    deleted = outsider_client.delete(f"/api/v1/projects/{pid}/templates/{template_id}")
    active = outsider_client.get(f"/api/v1/projects/{pid}/templates/active/D")
    meta = outsider_client.get(f"/api/v1/projects/{pid}/templates/active/D/meta")

    codes = [r.status_code for r in (listed, created, contents, one, put, removed, patched, deleted, active, meta)]
    assert codes == [403] * 10
