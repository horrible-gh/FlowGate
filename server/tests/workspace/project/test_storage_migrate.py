"""Moving a project's storage folder: the stages of POST /projects/{id}/storage/migrate."""

def write_tree(root, files):
    for relative, text in files.items():
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")


def store_project_at(client, pid, root):
    response = client.patch(f"/api/v1/projects/{pid}/settings", json={"storage_root_override": str(root)})
    assert response.status_code == 200, response.text


def stored_root(client, pid):
    return client.get(f"/api/v1/projects/{pid}/settings").json()["storage_root_override"]


def migrate(client, pid, new_root):
    return client.post(f"/api/v1/projects/{pid}/storage/migrate", json={"new_root": str(new_root), "confirm": True})


def test_migration_copies_verifies_and_removes_the_old_files(client, project, tmp_path):
    pid, old, new = project["project_id"], tmp_path / "old-root", tmp_path / "new-root"
    files = {"inbox/a.txt": "alpha", "outbox/sub/b.txt": "beta", "reject/c.txt": "gamma"}
    write_tree(old, files)
    store_project_at(client, pid, old)

    response = migrate(client, pid, new)

    body = response.json()
    assert response.status_code == 200
    assert body["ok"] is True and body["stage"] == "delete"
    assert body["old_root"] == str(old) and body["new_root"] == str(new.resolve())
    assert body["migrate"]["files"] == {"copied_dirs": 3, "copied_files": 3}
    assert body["verify"] == {"ok": True, "failures": [],
                              "checks": [{"name": "files", "total": 3, "matched": 3, "failures": [], "ok": True}]}
    assert body["delete"]["ok"] is True and body["delete"]["deleted_files"] == 3 and body["delete"]["errors"] == []
    for relative, text in files.items():
        assert (new / relative).read_text(encoding="utf-8") == text
        assert not (old / relative).exists()
    assert stored_root(client, pid) == str(new.resolve())


def test_migration_to_the_folder_already_in_use_changes_nothing(client, project, tmp_path):
    pid, old = project["project_id"], tmp_path / "old-root"
    write_tree(old, {"inbox/a.txt": "alpha"})
    store_project_at(client, pid, old)

    response = migrate(client, pid, old)

    assert response.status_code == 200
    assert response.json()["ok"] is True and response.json()["stage"] == "noop"
    assert (old / "inbox" / "a.txt").read_text(encoding="utf-8") == "alpha"
    assert stored_root(client, pid) == str(old.resolve())


def test_migration_from_a_missing_folder_stops_at_the_migrate_stage_and_keeps_the_setting(client, project, tmp_path):
    pid, gone, new = project["project_id"], tmp_path / "gone", tmp_path / "new-root"
    store_project_at(client, pid, gone)

    response = migrate(client, pid, new)

    body = response.json()
    assert response.status_code == 200
    assert body["ok"] is False and body["stage"] == "migrate"
    assert "src missing" in body["migrate"]["files"]["error"]
    assert stored_root(client, pid) == str(gone)


def test_migration_to_a_folder_that_cannot_be_made_is_a_server_error_and_keeps_the_files(client, project, tmp_path):
    pid, old, blocker = project["project_id"], tmp_path / "old-root", tmp_path / "plain-file"
    write_tree(old, {"inbox/a.txt": "alpha"})
    blocker.write_text("not a folder", encoding="utf-8")
    store_project_at(client, pid, old)

    response = migrate(client, pid, blocker / "child")

    assert response.status_code == 500
    assert (old / "inbox" / "a.txt").read_text(encoding="utf-8") == "alpha"
    assert stored_root(client, pid) == str(old)


def test_storage_root_reports_the_project_override_that_was_stored(client, project, tmp_path):
    pid = project["project_id"]
    store_project_at(client, pid, tmp_path / "custom")

    body = client.get(f"/api/v1/projects/{pid}/storage-root").json()

    assert {"project_id", "configured_value", "project_override", "effective_value", "effective_source",
            "env_override"} <= set(body)
    assert body["project_id"] == pid and body["project_override"] == str(tmp_path / "custom")


def test_migration_that_fails_verification_keeps_the_old_files_and_the_setting_and_cleans_the_target(
        client, project, tmp_path, corrupted_storage_copy):
    pid, old, new = project["project_id"], tmp_path / "old-root", tmp_path / "new-root"
    write_tree(old, {"inbox/a.txt": "alpha", "outbox/b.txt": "beta"})
    store_project_at(client, pid, old)

    response = migrate(client, pid, new)

    body = response.json()
    assert response.status_code == 200
    assert body["ok"] is False and body["stage"] == "verify" and "delete" not in body
    assert body["verify"]["ok"] is False and body["verify"]["failures"] == ["hash mismatch: inbox/a.txt"]
    assert "source preserved" in body["message"]
    assert (old / "inbox" / "a.txt").read_text(encoding="utf-8") == "alpha"
    assert (old / "outbox" / "b.txt").read_text(encoding="utf-8") == "beta"
    assert not (new / "inbox").exists() and not (new / "outbox").exists()
    assert stored_root(client, pid) == str(old)


def test_migration_retried_after_a_failed_verification_moves_the_files(client, project, tmp_path,
                                                                       corrupted_storage_copy):
    pid, old, new = project["project_id"], tmp_path / "old-root", tmp_path / "new-root"
    write_tree(old, {"inbox/a.txt": "alpha"})
    store_project_at(client, pid, old)
    failed = migrate(client, pid, new)
    corrupted_storage_copy.stop()

    retried = migrate(client, pid, new)

    assert failed.json()["ok"] is False and failed.json()["stage"] == "verify"
    assert retried.json()["ok"] is True and retried.json()["stage"] == "delete"
    assert (new / "inbox" / "a.txt").read_text(encoding="utf-8") == "alpha"
    assert not (old / "inbox" / "a.txt").exists()
    assert stored_root(client, pid) == str(new.resolve())
