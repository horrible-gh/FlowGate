"""System > settings key/value store and the server information."""
import pytest

from testkit import seed


def by_key(response):
    return {row["setting_key"]: row for row in response.json()["settings"]}


def pair(client):
    rows = by_key(client.get("/api/v1/system/settings"))
    return rows["scratch_ttl_value"]["setting_value"], rows["scratch_ttl_unit"]["setting_value"]


def test_the_list_includes_the_settings_that_always_have_a_value_and_their_defaults(client):
    response = client.get("/api/v1/system/settings")

    assert response.status_code == 200
    rows = by_key(response)
    for key in ("storage_root", "ai_repeat_count_max", "attach_upload_max_mb", "scratch_ttl_value", "scratch_ttl_unit"):
        assert key in rows and rows[key]["setting_value"] != ""
    assert (rows["ai_repeat_count_max"]["setting_value"], rows["ai_repeat_count_max"]["value_type"]) == ("3", "integer")
    assert (rows["attach_upload_max_mb"]["setting_value"], rows["attach_upload_max_mb"]["value_type"]) == ("20", "integer")
    assert (rows["test_image_format"]["setting_value"], rows["test_image_format"]["value_type"]) == ("png256_webp", "string")
    assert "attach_read_max_mb" not in rows
    assert (rows["scratch_ttl_value"]["setting_value"], rows["scratch_ttl_unit"]["setting_value"]) == ("7", "day")


def test_saved_settings_are_listed_with_their_type_and_who_saved_them(client, admin_user):
    saved = client.patch("/api/v1/system/settings", json={"updates": {"log_retention_days": "30", "file_log": "true"}})

    assert saved.status_code == 200
    assert {row["setting_key"] for row in saved.json()["updated"]} == {"log_retention_days", "file_log"}
    rows = by_key(client.get("/api/v1/system/settings"))
    assert rows["log_retention_days"]["setting_value"] == "30" and rows["log_retention_days"]["value_type"] == "integer"
    assert rows["file_log"]["value_type"] == "boolean" and rows["file_log"]["updated_by"] == admin_user["user_id"]


def test_a_later_save_replaces_the_value(client):
    client.patch("/api/v1/system/settings", json={"updates": {"mail_from": "a@example.test"}})
    client.patch("/api/v1/system/settings", json={"updates": {"mail_from": "b@example.test"}})

    assert by_key(client.get("/api/v1/system/settings"))["mail_from"]["setting_value"] == "b@example.test"


def test_a_null_value_is_stored_as_empty(client):
    client.patch("/api/v1/system/settings", json={"updates": {"mail_from": "a@example.test"}})
    client.patch("/api/v1/system/settings", json={"updates": {"mail_from": None}})

    assert by_key(client.get("/api/v1/system/settings"))["mail_from"]["setting_value"] == ""


def test_a_key_outside_the_allowlist_is_refused_and_nothing_is_saved(client):
    client.patch("/api/v1/system/settings", json={"updates": {"log_level": "info"}})
    before = client.get("/api/v1/system/settings").json()

    response = client.patch("/api/v1/system/settings", json={"updates": {"log_level": "debug", "secret_key": "x"}})

    assert response.status_code == 422
    assert "secret_key" in response.json()["detail"]
    assert client.get("/api/v1/system/settings").json() == before


def test_a_body_without_updates_or_with_a_value_that_is_not_text_is_refused(client):
    assert client.patch("/api/v1/system/settings", json={}).status_code == 422
    assert client.patch("/api/v1/system/settings", json={"updates": {"log_level": 5}}).status_code == 422
    assert client.patch("/api/v1/system/settings", json={"updates": {"log_level": ["debug"]}}).status_code == 422


@pytest.mark.parametrize("mode", ["local", "remote"])
def test_both_source_modes_are_saved_and_applied(client, mode):
    from flowgate.account.settings.system import source_mode

    assert client.patch("/api/v1/system/settings", json={"updates": {"source_mode": mode}}).status_code == 200

    assert by_key(client.get("/api/v1/system/settings"))["source_mode"]["setting_value"] == mode
    assert source_mode.get_global_mode() == mode


def test_an_unknown_source_mode_is_refused_and_keeps_the_saved_one(client):
    from flowgate.account.settings.system import source_mode

    client.patch("/api/v1/system/settings", json={"updates": {"source_mode": "local"}})

    response = client.patch("/api/v1/system/settings", json={"updates": {"source_mode": "cloud"}})

    assert response.status_code == 422
    assert response.json()["detail"] == "mode must be one of: local, remote"
    assert source_mode.get_global_mode() == "local"


def test_a_null_source_mode_falls_back_to_remote(client):
    from flowgate.account.settings.system import source_mode

    client.patch("/api/v1/system/settings", json={"updates": {"source_mode": "local"}})
    client.patch("/api/v1/system/settings", json={"updates": {"source_mode": None}})

    assert source_mode.get_global_mode() == "remote"


@pytest.mark.parametrize("value", ["1", "30"])
def test_the_repeat_count_limit_accepts_its_bounds(client, value):
    response = client.patch("/api/v1/system/settings", json={"updates": {"ai_repeat_count_max": value}})

    assert response.status_code == 200 and response.json()["updated"][0]["setting_value"] == value
    assert by_key(client.get("/api/v1/system/settings"))["ai_repeat_count_max"]["setting_value"] == value


@pytest.mark.parametrize("value", ["0", "31", "x", "", "2.5", None])
def test_the_repeat_count_limit_outside_its_bounds_has_a_stable_code_and_keeps_the_saved_one(client, value):
    client.patch("/api/v1/system/settings", json={"updates": {"ai_repeat_count_max": "5"}})

    response = client.patch("/api/v1/system/settings", json={"updates": {"ai_repeat_count_max": value}})

    assert response.status_code == 422
    assert response.json()["detail"] == {"code": "ai_repeat_count_out_of_range", "params": {"min": 1, "max": 30}}
    assert by_key(client.get("/api/v1/system/settings"))["ai_repeat_count_max"]["setting_value"] == "5"


@pytest.mark.parametrize("value, stored", [
    ("08", "8"), ("1", "1"), ("100", "100"), ("5", "5"), ("50", "50"),
    ("999", "100"), ("101", "100"),
    ("0", "1"), ("-3", "1"), ("abc", "1"), ("", "1"), ("2.5", "1"), (None, "1"),
    # Only plain decimal digits count: "1_0" and non-ASCII digits are not integers here.
    ("1_0", "1"), ("٣", "1"),
    # Longer than int() accepts (4300 digits): still corrected by sign, never "1" for a big one.
    pytest.param("9" * 5000, "100", id="5000-nines"),
    pytest.param("0" * 5000 + "7", "7", id="5000-zeros-then-7"),
    pytest.param("-" + "9" * 5000, "1", id="minus-5000-nines"),
])
def test_the_attachment_upload_limit_is_corrected_and_stored_never_refused(client, value, stored):
    from flowgate.workspace.document.attachments import upload_limit

    response = client.patch("/api/v1/system/settings", json={"updates": {"attach_upload_max_mb": value}})

    assert response.status_code == 200
    assert response.json()["updated"][0]["setting_value"] == stored
    row = by_key(client.get("/api/v1/system/settings"))["attach_upload_max_mb"]
    assert (row["setting_value"], row["value_type"]) == (stored, "integer")
    assert upload_limit.get_max_bytes() == int(stored) * 1048576


@pytest.mark.parametrize("raw", ["0", "101", "abc", ""])
def test_a_bad_stored_attachment_upload_limit_reads_as_the_default(client, raw):
    from flowgate.account.settings.repository import system_settings
    from flowgate.workspace.document.attachments import upload_limit

    system_settings.set_value("attach_upload_max_mb", raw, "integer")

    assert by_key(client.get("/api/v1/system/settings"))["attach_upload_max_mb"]["setting_value"] == "20"
    assert upload_limit.get_max_mb() == 20


@pytest.mark.parametrize("value", ["png256_webp", "webp", "png256", "original"])
def test_every_test_image_format_is_saved_and_applies_at_once(client, value):
    from flowgate.account.settings.system import evidence_image_format

    response = client.patch("/api/v1/system/settings", json={"updates": {"test_image_format": value}})

    assert response.status_code == 200 and response.json()["updated"][0]["setting_value"] == value
    assert by_key(client.get("/api/v1/system/settings"))["test_image_format"]["setting_value"] == value
    assert evidence_image_format.get_format() == value


@pytest.mark.parametrize("value", ["jpeg", "WEBP", "", None])
def test_an_unknown_test_image_format_is_refused_and_keeps_the_saved_one(client, value):
    client.patch("/api/v1/system/settings", json={"updates": {"test_image_format": "webp"}})

    response = client.patch("/api/v1/system/settings", json={"updates": {"test_image_format": value}})

    assert response.status_code == 422 and "test_image_format" in response.json()["detail"]
    assert by_key(client.get("/api/v1/system/settings"))["test_image_format"]["setting_value"] == "webp"


def test_a_bad_stored_test_image_format_reads_as_the_default(client):
    from flowgate.account.settings.repository import system_settings
    from flowgate.account.settings.system import evidence_image_format

    system_settings.set_value("test_image_format", "jpeg", "string")

    assert by_key(client.get("/api/v1/system/settings"))["test_image_format"]["setting_value"] == "png256_webp"
    assert evidence_image_format.get_format() == "png256_webp"


def test_the_retired_attachment_read_limit_is_not_a_setting_any_more(client):
    from flowgate.account.settings.repository import system_settings
    from flowgate.account.settings.system import service

    system_settings.set_value("attach_read_max_mb", "8", "integer")  # a row left from before

    assert "attach_read_max_mb" not in by_key(client.get("/api/v1/system/settings"))
    assert service.get_one("attach_read_max_mb") is None
    response = client.patch("/api/v1/system/settings", json={"updates": {"attach_read_max_mb": "8"}})
    assert response.status_code == 422 and "attach_read_max_mb" in response.json()["detail"]


@pytest.mark.parametrize("value, unit", [("30", "minute"), ("6", "hour"), ("1", "day"), ("7", "day"), ("1", "minute")])
def test_the_scratch_retention_is_saved_as_a_pair_with_its_types(client, value, unit):
    response = client.patch("/api/v1/system/settings", json={"updates": {"scratch_ttl_value": value, "scratch_ttl_unit": unit}})

    assert response.status_code == 200
    assert {row["setting_key"]: (row["setting_value"], row["value_type"]) for row in response.json()["updated"]} == {
        "scratch_ttl_value": (value, "integer"), "scratch_ttl_unit": (unit, "string")}
    assert pair(client) == (value, unit)


@pytest.mark.parametrize("value, unit", [
    ("0", "hour"), ("-1", "hour"), ("1.5", "hour"), ("abc", "minute"), ("", "day"), (None, "day"),
    ("6", "week"), ("1", "DAY"), ("999999999999999999", "day"),
])
def test_an_invalid_scratch_retention_is_refused_and_keeps_both_saved_keys(client, value, unit):
    client.patch("/api/v1/system/settings", json={"updates": {"scratch_ttl_value": "6", "scratch_ttl_unit": "hour"}})

    response = client.patch("/api/v1/system/settings", json={"updates": {"scratch_ttl_value": value, "scratch_ttl_unit": unit}})

    assert response.status_code == 422
    assert pair(client) == ("6", "hour")


def test_saving_one_half_of_the_scratch_retention_uses_the_saved_other_half(client):
    client.patch("/api/v1/system/settings", json={"updates": {"scratch_ttl_value": "6", "scratch_ttl_unit": "hour"}})

    response = client.patch("/api/v1/system/settings", json={"updates": {"scratch_ttl_value": "30"}})

    assert response.status_code == 200 and pair(client) == ("30", "hour")


def test_an_invalid_half_of_the_scratch_retention_is_refused_against_the_saved_other_half(client):
    client.patch("/api/v1/system/settings", json={"updates": {"scratch_ttl_value": "30", "scratch_ttl_unit": "hour"}})

    response = client.patch("/api/v1/system/settings", json={"updates": {"scratch_ttl_unit": "week"}})

    assert response.status_code == 422 and pair(client) == ("30", "hour")


def test_a_failed_second_write_rolls_the_scratch_pair_back(client, flaky_settings):
    client.patch("/api/v1/system/settings", json={"updates": {"scratch_ttl_value": "6", "scratch_ttl_unit": "hour"}})
    flaky_settings.arm()

    response = client.patch("/api/v1/system/settings", json={"updates": {"scratch_ttl_value": "30", "scratch_ttl_unit": "minute"}})

    assert response.status_code == 500
    assert flaky_settings.calls == ["scratch_ttl_value", "scratch_ttl_unit"]
    assert pair(client) == ("6", "hour")


def test_a_save_changes_only_its_own_rows_and_leaves_the_storage_files_alone(client, storage_root):
    for relative, data in (("documents/p1/0001-R.md", b"doc"), ("keys/secret.key", b"k" * 32)):
        target = storage_root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)

    def manifest():
        return sorted((str(path.relative_to(storage_root)), path.read_bytes()) for path in storage_root.rglob("*") if path.is_file())

    def values():
        return {key: row["setting_value"] for key, row in by_key(client.get("/api/v1/system/settings")).items()}

    before_values, before_files = values(), manifest()

    response = client.patch("/api/v1/system/settings", json={"updates": {
        "ai_repeat_count_max": "4", "scratch_ttl_value": "6", "scratch_ttl_unit": "hour"}})

    assert response.status_code == 200
    after_values = values()
    assert after_values["ai_repeat_count_max"] == "4"
    assert {key for key, value in after_values.items() if before_values.get(key) != value} <= {
        "ai_repeat_count_max", "scratch_ttl_value", "scratch_ttl_unit"}
    assert manifest() == before_files


def test_the_flow_work_folder_lists_its_default_and_a_saved_value_is_used_for_each_flow(client, storage_root):
    from flowgate.account.settings.system import service
    from flowgate.infra.storage import paths

    default = "${FLOWGATE_STORAGE_ROOT}/${FLOWGATE_FLOWS_BASE}/${FLOWGATE_GROUP}/${FLOWGATE_FLOW_NUMBER}/work"
    row = by_key(client.get("/api/v1/system/settings"))["flow_work_dir"]
    assert (row["setting_value"], row["value_type"]) == (default, "string")
    assert service.get_one("flow_work_dir")["setting_value"] == default
    assert paths.flow_work_dir("proj", "fg/flow/v02test/0186") == storage_root / "src/proj/flows/v02test/0186/work"

    saved = client.patch("/api/v1/system/settings", json={"updates": {"flow_work_dir": "/srv/fg/${FLOWGATE_FLOW_NUMBER}/work"}})

    assert saved.status_code == 200
    assert by_key(client.get("/api/v1/system/settings"))["flow_work_dir"]["setting_value"] == "/srv/fg/${FLOWGATE_FLOW_NUMBER}/work"
    assert paths.flow_work_dir("proj", "fg/flow/v02test/0186") == paths.flow_work_dir("proj", "fg/line/v02test/0186/02")
    assert str(paths.flow_work_dir("proj", "fg/line/v02test/0186/02")) == "/srv/fg/0186/work"


@pytest.mark.parametrize("blank", ["", "   ", None])
def test_a_blank_flow_work_folder_falls_back_to_the_default(client, storage_root, blank):
    from flowgate.infra.storage import paths

    client.patch("/api/v1/system/settings", json={"updates": {"flow_work_dir": "/srv/fg/work"}})
    client.patch("/api/v1/system/settings", json={"updates": {"flow_work_dir": blank}})

    row = by_key(client.get("/api/v1/system/settings"))["flow_work_dir"]
    assert row["setting_value"] == "${FLOWGATE_STORAGE_ROOT}/${FLOWGATE_FLOWS_BASE}/${FLOWGATE_GROUP}/${FLOWGATE_FLOW_NUMBER}/work"
    assert paths.flow_work_dir("proj", "fg/line/v02test/0186/01") == storage_root / "src/proj/flows/v02test/0186/work"


def test_server_information_reports_the_version_and_the_database(client):
    response = client.get("/api/v1/system/info")

    body = response.json()
    assert response.status_code == 200
    assert body["db_status"] == "ok" and isinstance(body["app_version"], str) and body["app_version"]
    assert {"build_id", "db_path", "server_time", "annotation_failures"} <= set(body)
    assert isinstance(body["annotation_failures"], dict)


@pytest.mark.parametrize("role_id", ["role_worker", "role_manager", "role_viewer"])
def test_a_user_without_the_system_right_cannot_read_or_change_the_settings(client, api_client, role_id):
    outsider = api_client(seed.users.create_user(role_id=role_id))
    before = client.get("/api/v1/system/settings").json()

    assert outsider.get("/api/v1/system/settings").status_code == 403
    assert outsider.patch("/api/v1/system/settings", json={"updates": {"log_level": "debug"}}).status_code == 403
    assert outsider.get("/api/v1/system/info").status_code == 403
    assert client.get("/api/v1/system/settings").json() == before


def test_signing_in_is_required(anon_client, api_client):
    garbage = api_client(token="not-a-token")

    assert anon_client.get("/api/v1/system/settings").status_code == 401
    assert anon_client.patch("/api/v1/system/settings", json={"updates": {"log_level": "debug"}}).status_code == 401
    assert anon_client.get("/api/v1/system/info").status_code == 401
    assert garbage.get("/api/v1/system/info").status_code == 401
