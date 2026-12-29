"""The commit message style of a project in its settings: read by everyone who may read them, saved apart from the other
settings, and counted only when it is chosen and written."""
import json

import pytest

from flowgate.shared import ai_run_ports
from testkit import seed


@pytest.fixture
def bare_project(project, store):
    """A project without a settings row, as one made before the row was written with it."""
    store._execute("DELETE FROM project_settings WHERE project_id = ?", [project["project_id"]])
    return project


def commit_fields(answer) -> tuple:
    assert answer.status_code == 200, answer.text
    return answer.json()["commit_message_mode"], answer.json()["commit_message_style"]


def test_the_commit_message_style_is_the_projects_and_its_text_stays_while_the_default_is_chosen(
        client, admin_user, project):
    path, style = f"/api/v1/projects/{project['project_id']}/settings", "가" * 998 + "\n끝"
    other = seed.projects.create_project(admin_user)

    before = client.get(path)
    saved = client.patch(path, json={"commit_message_mode": "custom", "commit_message_style": style})
    default = client.patch(path, json={"commit_message_mode": "default"})
    again = client.patch(path, json={"commit_message_mode": "custom"})

    assert commit_fields(before) == ("default", "")
    assert [commit_fields(answer) for answer in (saved, default, again, client.get(path))] == [
        ("custom", style), ("default", style), ("custom", style), ("custom", style)]
    assert commit_fields(client.get(f"/api/v1/projects/{other['project_id']}/settings")) == ("default", "")


def test_a_project_without_a_row_has_the_default_style_and_keeps_its_self_check_when_one_is_saved(client, bare_project):
    path = f"/api/v1/projects/{bare_project['project_id']}/settings"

    assert commit_fields(client.get(path)) == ("default", "")
    assert commit_fields(client.patch(path, json={"commit_message_style": "Korean"})) == ("default", "Korean")
    assert client.get(path).json()["tr_self_check_enabled"] is True


def test_the_style_and_the_other_settings_are_saved_without_changing_each_other(client, project):
    path = f"/api/v1/projects/{project['project_id']}/settings"
    others = {"digits_group": 5, "source_mode_override": "remote", "tr_self_check_enabled": False}

    def rest(answer) -> dict:
        return {name: value for name, value in answer.json().items() if name not in (
            "commit_message_mode", "commit_message_style", "updated_at")}

    before = client.patch(path, json=others)
    styled = client.patch(path, json={"commit_message_mode": "custom", "commit_message_style": "Korean"})
    assert rest(styled) == rest(before) and {name: styled.json()[name] for name in others} == others

    client.patch(path, json={"tr_self_check_enabled": True})
    client.put(f"/api/v1/settings/project/{project['project_id']}/mode", json={"override": None})
    after = client.get(path)
    assert commit_fields(after) == ("custom", "Korean")
    assert after.json()["tr_self_check_enabled"] is True and after.json()["source_mode_override"] is None

    both = client.patch(path, json={"digits_group": 6, "commit_message_mode": "default"})
    assert commit_fields(both) == ("default", "Korean") and both.json()["digits_group"] == 6


@pytest.mark.parametrize("bad", [
    pytest.param({"commit_message_mode": "free"}, id="mode-unknown"),
    pytest.param({"commit_message_mode": None}, id="mode-null"),
    pytest.param({"commit_message_mode": ["custom"]}, id="mode-list"),
    pytest.param({"commit_message_style": None}, id="style-null"),
    pytest.param({"commit_message_style": 5}, id="style-number"),
    pytest.param({"commit_message_style": "x" * 1001}, id="style-too-long"),
    pytest.param({"commit_message_style": "a\x07b"}, id="style-control-character"),
    pytest.param({"commit_message_style": "half \ud800"}, id="style-half-character"),
])
def test_a_bad_commit_message_field_is_a_422_that_saves_nothing(client, project, bad):
    path = f"/api/v1/projects/{project['project_id']}/settings"
    before = client.get(path).json()
    good = {"commit_message_mode": "custom", "commit_message_style": "Korean", "digits_group": 7}

    # written as ASCII, so half a character can be sent
    response = client.patch(path, content=json.dumps({**good, **bad}), headers={"Content-Type": "application/json"})

    assert response.status_code == 422 and next(iter(bad)) in response.text, response.text
    assert client.get(path).json() == before


def test_a_reader_of_the_project_sees_the_style_and_cannot_change_it(client, api_client, project):
    path = f"/api/v1/projects/{project['project_id']}/settings"
    client.patch(path, json={"commit_message_mode": "custom", "commit_message_style": "Korean"})
    reader = api_client(seed.users.create_user(role_id="role_viewer", project_roles=[
        {"project_id": project["project_id"], "role_id": "role_viewer"}]))

    refused = reader.patch(path, json={"commit_message_mode": "default"})

    assert refused.status_code == 403
    assert commit_fields(reader.get(path)) == ("custom", "Korean")


@pytest.mark.parametrize("mode, text, counts", [
    ("custom", " Korean, please \n", "Korean, please"), ("custom", " \n ", ""), ("default", "Korean, please", "")])
def test_a_style_counts_only_when_it_is_chosen_and_written(client, project, mode, text, counts):
    client.patch(f"/api/v1/projects/{project['project_id']}/settings",
                 json={"commit_message_mode": mode, "commit_message_style": text})

    assert ai_run_ports.project_commit_style(project["project_id"]) == counts
    assert ai_run_ports.project_commit_style("ghost-project") == ai_run_ports.project_commit_style(None) == ""
