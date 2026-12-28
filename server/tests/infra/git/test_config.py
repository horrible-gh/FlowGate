import os
import subprocess
import sys
from pathlib import Path

import pytest

import config as server_settings  # noqa: F401  (importing it exports FLOWGATE_* values: load it before the env guard looks)
import flowgate
from flowgate.infra import db  # noqa: F401  (loaded first: git.config imported first is a circular import)
from flowgate.infra.git import config, credentials
from testkit import seed

URL = "https://git.example.test/team/repo.git"


@pytest.fixture
def project(store):
    return seed.projects.create_project(seed.users.create_admin())


def save(project, **body):
    return config.save_config(project["project_id"], {"repo_url": URL, **body})


def refuse(project, **body):
    with pytest.raises(credentials.GitServiceError) as refused:
        save(project, **body)
    return refused.value


def test_project_without_a_config_is_not_configured(project):
    assert config.get_config_view(project["project_id"]) == {"ok": True, "configured": False, "config": None}
    assert config.base_branch_for(project["project_id"]) is None


def test_saving_for_an_unknown_project_is_not_found(store):
    with pytest.raises(credentials.GitServiceError) as missing:
        config.save_config("no-such-project", {"repo_url": URL})
    assert (missing.value.status, missing.value.code) == (404, "not_found")


def test_saved_config_is_read_back_with_the_defaults(project):
    saved = save(project)
    assert saved["configured"] is True
    view = config.get_config_view(project["project_id"])["config"]
    assert view == saved["config"]
    assert view["repo_url"] == URL and view["provider"] == "generic" and view["base_branch"] == "main"
    assert view["default_finalize_action"] == "wait" and view["tr_scope_stage"] == "observe"
    assert view["enabled"] is False and view["has_secret"] is False and view["secret_masked"] is None
    assert view["author_name"] is None and view["author_email"] is None and view["translate_url"] is None


@pytest.mark.parametrize("url", ["", "ftp://host/repo.git", "/srv/git/repo.git", "host:repo.git", "https://"])
def test_repo_url_of_another_shape_is_refused(project, url):
    error = refuse(project, repo_url=url)
    assert (error.status, error.code) == (422, "invalid_request")


def test_repo_url_with_embedded_credentials_is_refused(project):
    error = refuse(project, repo_url="https://user:token@git.example.test/repo.git")
    assert error.status == 422 and "credentials" in error.message


@pytest.mark.parametrize("url", ["git@git.example.test:team/repo.git", "ssh://git@git.example.test/team/repo.git",
                                 "file:///srv/git/repo.git"])
def test_ssh_and_file_urls_are_accepted(project, url):
    assert save(project, repo_url=url)["config"]["repo_url"] == url


@pytest.mark.parametrize("field, value", [
    ("provider", "bitbucket"),
    ("default_finalize_action", "squash"),
    ("tr_scope_stage", "block-everything"),
])
def test_value_outside_the_allowed_set_is_refused(project, field, value):
    error = refuse(project, **{field: value})
    assert (error.status, error.code) == (422, "invalid_request") and field in error.message


def test_omitted_finalize_action_is_kept_and_a_sent_one_replaces_it(project):
    assert save(project, default_finalize_action="merge")["config"]["default_finalize_action"] == "merge"
    assert save(project, base_branch="develop")["config"]["default_finalize_action"] == "merge"
    assert save(project, default_finalize_action="push")["config"]["default_finalize_action"] == "push"
    assert save(project, default_finalize_action=None)["config"]["default_finalize_action"] == "wait"


@pytest.mark.parametrize("provider", config.PROVIDER_VALUES)
def test_every_provider_is_accepted(project, provider):
    assert save(project, provider=provider)["config"]["provider"] == provider


def test_secret_is_stored_encrypted_and_shown_masked(project):
    view = save(project, secret="ghp_abcdefghijklmnop")["config"]
    assert view["has_secret"] is True and view["secret_masked"] == "ghp_************mnop"
    assert "ghp_abcdefghijklmnop" not in str(view)


def test_omitted_secret_is_kept_and_an_empty_one_clears_it(project):
    save(project, secret="ghp_abcdefghijklmnop")
    assert save(project)["config"]["has_secret"] is True
    assert save(project, secret="")["config"]["has_secret"] is False


def test_translate_url_follows_the_keep_and_clear_protocol(project):
    assert save(project, translate_url=" https://t.example.test/x ")["config"]["translate_url"] == "https://t.example.test/x"
    assert save(project)["config"]["translate_url"] == "https://t.example.test/x"
    assert save(project, translate_url="")["config"]["translate_url"] is None


def test_author_is_stored_as_a_pair(project):
    view = save(project, author_name=" Dev Name ", author_email="dev@example.test")["config"]
    assert (view["author_name"], view["author_email"]) == ("Dev Name", "dev@example.test")
    assert save(project)["config"]["author_name"] == "Dev Name"
    cleared = save(project, author_name="", author_email="")["config"]
    assert (cleared["author_name"], cleared["author_email"]) == (None, None)


@pytest.mark.parametrize("body", [
    {"author_name": "Only Name"},
    {"author_email": "only@example.test"},
    {"author_name": "A <b>", "author_email": "a@example.test"},
    {"author_name": "A", "author_email": "not-an-email"},
    {"author_name": "A", "author_email": "a b@example.test"},
    {"author_name": "x" * 101, "author_email": "a@example.test"},
    {"author_name": "A", "author_email": "a@" + "x" * 200},
])
def test_incomplete_or_unsafe_author_is_refused(project, body):
    error = refuse(project, **body)
    assert (error.status, error.code) == (422, "invalid_request")
    assert config.get_config_view(project["project_id"])["configured"] is False


def test_base_branch_applies_only_while_the_integration_is_enabled(project):
    save(project, base_branch="develop", enabled=False)
    assert config.base_branch_for(project["project_id"]) is None
    save(project, base_branch="develop", enabled=True)
    assert config.base_branch_for(project["project_id"]) == "develop"
    save(project, enabled=True)
    assert config.base_branch_for(project["project_id"]) == "main"


def test_base_branch_of_no_project_is_none(store):
    assert config.base_branch_for(None) is None
    assert config.base_branch_for("") is None


def test_base_source_root_follows_the_enabled_base_branch(project):
    name = project["project_name"]
    plain = config.base_src_root(project["project_id"], name, "dev")
    assert plain == config.base_src_root(None, name, "dev")
    save(project, base_branch="release", enabled=True)
    assert config.base_src_root(project["project_id"], name, "dev") == config.base_src_root(None, name, "release")
    assert config.base_src_root(project["project_id"], name, "dev") != plain


def test_deleted_config_is_gone(project):
    save(project, enabled=True)
    assert config.delete_config(project["project_id"])["ok"] is True
    assert config.get_config_view(project["project_id"])["configured"] is False
    assert config.base_branch_for(project["project_id"]) is None


def test_deleting_a_missing_config_deletes_nothing(project):
    assert not config.delete_config(project["project_id"])["deleted"]


def test_origin_is_pointed_at_the_configured_url(git_remote):
    seed_clone = git_remote().seed
    config.ensure_origin_matches_config(seed_clone, URL)
    assert git_remote_url(seed_clone) == URL


def test_matching_origin_is_left_alone(git_remote):
    remote = git_remote()
    before = git_remote_url(remote.seed)
    config.ensure_origin_matches_config(remote.seed, before)
    assert git_remote_url(remote.seed) == before


def test_missing_origin_is_added(git_remote):
    remote = git_remote()
    remote.git("remote", "remove", "origin")
    config.ensure_origin_matches_config(remote.seed, URL)
    assert git_remote_url(remote.seed) == URL


def test_blank_url_changes_nothing(git_remote):
    remote = git_remote()
    before = git_remote_url(remote.seed)
    config.ensure_origin_matches_config(remote.seed, "  ")
    assert git_remote_url(remote.seed) == before


def test_origin_sync_failure_is_reported(tmp_path):
    with pytest.raises(credentials.GitServiceError) as failed:
        config.ensure_origin_matches_config(tmp_path, URL)
    assert (failed.value.status, failed.value.code) == (500, "git_error")


def git_remote_url(checkout):
    from testkit import git
    return git.run(["remote", "get-url", "origin"], checkout)


class ReportedCircularImport(Exception):
    """Raised when importing the git module alone hits a circular import."""


@pytest.mark.parametrize("module", ["flowgate.infra.git.config", "flowgate.infra.git.locks.instance_registry"])
def test_git_module_can_be_imported_on_its_own(module):
    server = Path(flowgate.__file__).resolve().parents[1]
    proc = subprocess.run([sys.executable, "-c", f"import {module}"], cwd=server,
                          env=dict(os.environ), capture_output=True, text=True, timeout=60)
    if proc.returncode == 0:
        return
    if "partially initialized module" in proc.stderr and "circular import" in proc.stderr:
        raise ReportedCircularImport(proc.stderr.strip().splitlines()[-1])
    pytest.fail(f"import failed for a reason other than the reported circular import:\n{proc.stderr[-800:]}")
