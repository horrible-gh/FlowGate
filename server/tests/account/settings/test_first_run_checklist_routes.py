"""The administrator's checklist is persistent system state, with required and optional items."""
import pytest

from db_migration.revisions import read_revisions

NEWEST = read_revisions().heads[0]


def items(body):
    return {item["key"]: item["status"] for item in body["items"]}


def test_checklist_choices_persist_and_can_be_reopened(client):
    response = client.get("/api/v1/system/first-run-checklist")
    assert response.status_code == 200
    before = response.json()
    assert before["show_on_login"] is True
    assert before["ai_required_done"] is False
    assert items(before)["ai"] == "needed"
    assert {c["key"] for c in before["checks"]} == {"db", "migrations", "ai", "storage", "autostart"}

    changed = client.patch("/api/v1/system/first-run-checklist", json={
        "dismissed": True, "skip": {"permission": True, "totp": True}, "acknowledge": ["voice"],
    })
    assert changed.status_code == 200
    body = changed.json()
    assert body["dismissed"] is True and body["show_on_login"] is False
    assert items(body)["permission"] == items(body)["totp"] == "skipped"
    assert items(body)["voice"] == "done"
    again = client.get("/api/v1/system/first-run-checklist").json()
    assert items(again) == items(body)
    assert again["dismissed"] is True

    reopened = client.patch("/api/v1/system/first-run-checklist", json={
        "dismissed": False, "permission_confirm": "on", "skip": {"totp": False},
    })
    assert reopened.status_code == 200
    body = reopened.json()
    assert body["show_on_login"] is True and body["dismissed"] is False
    assert body["permission_confirm"] == "on"
    assert items(body)["permission"] == items(body)["voice"] == "done"
    assert items(body)["totp"] == "needed"


def schema_check(client):
    checks = client.get("/api/v1/system/first-run-checklist").json()["checks"]
    return {check["key"]: check["ok"] for check in checks}["migrations"]


@pytest.mark.parametrize("versions,ok", [((NEWEST,), True), (("another",), False), ((NEWEST, "another"), False)])
def test_schema_check_passes_only_when_the_one_version_is_the_newest(client, store, versions, ok):
    store._execute("DROP TABLE alembic_version")
    assert schema_check(client) is None

    rows = " UNION ALL ".join(f"SELECT '{version}' AS version_num" for version in versions)
    store._execute(f"CREATE TABLE alembic_version AS {rows}")

    assert schema_check(client) is ok


def test_required_ai_cannot_be_skipped_and_rejected_patch_writes_nothing(client):
    before = client.get("/api/v1/system/first-run-checklist").json()
    rejected = client.patch("/api/v1/system/first-run-checklist", json={
        "dismissed": True, "skip": {"permission": True, "ai": True},
    })
    assert rejected.status_code == 422
    assert rejected.json()["detail"]["code"] == "ai_required"
    after = client.get("/api/v1/system/first-run-checklist").json()
    assert after["dismissed"] == before["dismissed"]
    assert items(after) == items(before)


def test_only_a_confirmed_provider_answer_completes_required_ai(client, probe_process):
    form = {"exec_type": "cli", "kind": "custom", "cli_command": "echo hi", "prompt": "Say hello"}
    probe_process.finish(exit_code=0, stdout="")
    result = client.post("/api/v1/system/ai-settings/test-provider", json=form)
    assert result.json()["status"] == "command_failed"
    assert client.get("/api/v1/system/first-run-checklist").json()["ai_required_done"] is False

    probe_process.finish(exit_code=0, stdout="hello")
    result = client.post("/api/v1/system/ai-settings/test-provider", json=form)
    assert result.json()["status"] == "ok"
    body = client.get("/api/v1/system/first-run-checklist").json()
    assert body["ai_required_done"] is True
    assert items(body)["ai"] == "done"


def test_checklist_requires_system_settings_permission(user_client, anon_client):
    for caller, status in ((user_client, 403), (anon_client, 401)):
        assert caller.get("/api/v1/system/first-run-checklist").status_code == status
        assert caller.patch("/api/v1/system/first-run-checklist", json={"dismissed": True}).status_code == status
