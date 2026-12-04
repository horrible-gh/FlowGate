"""flowgate.v02test.0119: names of the Self-check deny list can be unblocked on System > AI run.

- The list is unchanged (96 names, now in groups); nothing is unblocked by default.
- An unblocked name passes the Self-check resolution and the Case command check at once.
- Shells, privilege tools and programs that run another program can never be unblocked: the
  save is refused, and such a name in the stored row is ignored.
- A name that is not on the list is refused too (it was never blocked by name).
- The chat command policies keep their own lists.
"""
from __future__ import annotations

import os
import stat

import pytest

from flowgate.account.settings.system import runtime_service, runtime_values
from flowgate.delivery.report.self_check import policy
from flowgate.delivery.verify.runs import basis


class _Rows:
    def __init__(self):
        self.rows: dict[str, str] = {}

    def list_settings(self):
        return [{"setting_key": k, "setting_value": v} for k, v in self.rows.items()]

    def set_value(self, key, value, value_type="string", description=None, updated_by=None):
        self.rows[key] = value
        return {"setting_key": key, "setting_value": value}

    def delete(self, key):
        self.rows.pop(key, None)


@pytest.fixture()
def rows(monkeypatch):
    stand_in = _Rows()
    for name in ("list_settings", "set_value", "delete"):
        monkeypatch.setattr(runtime_values._db, name, getattr(stand_in, name))
    monkeypatch.setattr(runtime_service._connection, "get_store", lambda: object())
    runtime_values.use_store_in_tests(True)
    yield stand_in
    runtime_values.use_store_in_tests(False)


def _program(folder, name):
    """An executable file called ``name`` (the only thing resolution needs)."""
    path = folder / (name + (".exe" if os.name == "nt" else ""))
    path.write_bytes(b"")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


def test_the_deny_list_is_the_same_96_names_in_groups():
    names = [name for group in policy.DENY_GROUPS.values() for name in group]
    assert len(names) == len(set(names)) == len(policy.DENIED) == 96
    assert {"bash", "git", "curl", "rm", "sudo", "npx", "make", "xargs", "msiexec"} <= policy.DENIED
    assert len(policy.LOCKED) == 20 and len(policy.UNBLOCKABLE) == 76
    assert policy.LOCKED == set(policy.DENY_GROUPS["shell"]) | set(policy.DENY_GROUPS["privilege"]) \
        | set(policy.DENY_GROUPS["launch"])


def test_nothing_is_unblocked_by_default(rows):
    assert policy.unblocked() == frozenset()
    assert policy.denied_now() == policy.DENIED
    item = {i["key"]: i for i in runtime_service.describe()["items"]}["selfcheck_unblocked"]
    assert (item["kind"], item["value"], item["default"]) == ("names", "", "")
    assert [g["id"] for g in item["groups"]] == list(policy.DENY_GROUPS)
    assert sum(len(g["names"]) for g in item["groups"]) == 96
    assert [g["id"] for g in item["groups"] if g["locked"]] == ["shell", "privilege", "launch"]
    assert item["fetch_and_run"] == ["npx", "pnpx", "pipx", "uvx", "corepack", "bunx"]


def test_an_unblocked_name_passes_self_check_and_the_case_command_at_once(rows, tmp_path):
    _program(tmp_path, "make")
    path_value = str(tmp_path)
    with pytest.raises(policy.PolicyError) as refused:
        policy.resolve_command("make", ["test"], tmp_path, path_value)
    assert refused.value.code == "selfcheck_program_denied"
    with pytest.raises(ValueError, match="selfcheck_program_denied"):
        basis.run_command("make test", ".")

    runtime_service.save({"selfcheck_unblocked": ["Make", " npx "]})
    assert rows.rows == {"selfcheck_unblocked": "make,npx"}           # lower case, sorted
    assert policy.unblocked() == {"make", "npx"}
    assert policy.resolve_command("make", ["test"], tmp_path, path_value).name == "make"
    assert basis.run_command("make test", ".") == {"program": "make", "args": ["test"], "cwd": "."}
    # everything else on the list stays refused, and so do git helpers
    for line in ("git status", "curl http://example.com", "bash run.sh", "git-lfs pull"):
        with pytest.raises(ValueError, match="selfcheck_program_denied"):
            basis.run_command(line, ".")
    # the argument rules are not part of the list
    with pytest.raises(ValueError, match="selfcheck_shell_operator"):
        basis.run_command("make test && make lint", ".")

    runtime_service.save({"selfcheck_unblocked": "npx"})               # the text form: make is blocked again
    with pytest.raises(ValueError, match="selfcheck_program_denied"):
        basis.run_command("make test", ".")
    runtime_service.save({"selfcheck_unblocked": None})
    assert policy.denied_now() == policy.DENIED


@pytest.mark.parametrize("name", ["bash", "sudo", "xargs", "env", "powershell"])
def test_a_locked_name_is_never_unblocked(rows, tmp_path, name):
    with pytest.raises(runtime_values.InvalidValue) as refused:
        runtime_service.save({"selfcheck_unblocked": ["make", name]})
    assert (refused.value.code, refused.value.params) == ("name_locked", {"name": name})
    assert rows.rows == {}                                             # nothing of that save is stored
    # a row written around the screen opens nothing either
    rows.rows["selfcheck_unblocked"] = f"{name},make,not-a-listed-name"
    runtime_values.invalidate()
    assert policy.unblocked() == {"make"}
    _program(tmp_path, name)
    with pytest.raises(policy.PolicyError) as denied:
        policy.resolve_command(name, [], tmp_path, str(tmp_path))
    assert denied.value.code == "selfcheck_program_denied"


def test_a_name_that_is_not_on_the_list_or_not_a_name_is_refused(rows):
    with pytest.raises(runtime_values.InvalidValue) as refused:
        runtime_service.save({"selfcheck_unblocked": ["pytest"]})
    assert (refused.value.code, refused.value.params) == ("name_not_blocked", {"name": "pytest"})
    for bad in (5, True, ["make", 3]):
        with pytest.raises(runtime_values.InvalidValue) as refused:
            runtime_service.save({"selfcheck_unblocked": bad})
        assert refused.value.code == "not_names"
    assert rows.rows == {}


def test_a_program_that_resolves_to_a_still_blocked_one_stays_refused(rows, tmp_path):
    if os.name == "nt":
        pytest.skip("symlinked launchers are a POSIX case")
    real = _program(tmp_path, "git")
    (tmp_path / "make").symlink_to(real)
    runtime_service.save({"selfcheck_unblocked": ["make"]})
    with pytest.raises(policy.PolicyError) as refused:
        policy.resolve_command("make", [], tmp_path, str(tmp_path))
    assert refused.value.code == "selfcheck_program_denied"


def test_the_chat_command_lists_do_not_follow_the_setting(rows):
    from flowgate.interaction.chat.runtime import command_policy as runtime_policy
    from flowgate.interaction.chat.session import command_policy as session_policy

    before = (runtime_policy.DENIED, session_policy.DENIED)
    runtime_service.save({"selfcheck_unblocked": sorted(policy.UNBLOCKABLE)})
    assert policy.denied_now() == policy.LOCKED
    assert (runtime_policy.DENIED, session_policy.DENIED) == before
