"""F121-2: the registered PATH folders come first in the controlled PATH (0121).

``policy.controlled_path`` builds the PATH for chat commands (session and runtime), TR
Self-check admission and the spec run's run_command. The System settings PATH folders
(``system_paths.list_dirs()``, saved order) now lead it, then the worktree's ``.venv`` /
``venv`` / ``node_modules/.bin``, then the host PATH; a folder is kept once, at its first place.
"""
from __future__ import annotations

import os
import stat
from pathlib import Path

import pytest

from flowgate.delivery.report.self_check import policy
from flowgate.workspace.project.repository import system_paths

BIN = "Scripts" if os.name == "nt" else "bin"
PROBE = "fgprobe0121"
posix_only = pytest.mark.skipif(os.name == "nt", reason="the probe executable is a POSIX script")


def _registered(monkeypatch, dirs):
    monkeypatch.setattr(system_paths, "list_dirs", lambda: list(dirs))


def _probe(folder: Path) -> Path:
    exe = folder / PROBE
    exe.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    exe.chmod(exe.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return exe


@pytest.fixture
def layout(tmp_path):
    tree = tmp_path / "tree"
    venv = tree / ".venv" / BIN
    venv.mkdir(parents=True)
    host = tmp_path / "host"
    host.mkdir()
    first = tmp_path / "registered_first"
    first.mkdir()
    second = tmp_path / "registered_second"
    second.mkdir()
    return tree, venv, host, first, second


# --- controlled_path itself ---------------------------------------------------------------

def test_registered_folders_lead_in_saved_order(monkeypatch, layout):
    tree, venv, host, first, second = layout
    _registered(monkeypatch, [str(second), str(first)])
    value, dirs = policy.controlled_path(tree, str(host))
    assert dirs == [second.resolve(), first.resolve(), venv.resolve(), host.resolve()]
    assert value == os.pathsep.join(map(str, dirs))


def test_registered_folder_outside_worktree_kept_invalid_ones_dropped(monkeypatch, layout, tmp_path):
    tree, venv, host, first, _ = layout
    a_file = tmp_path / "file.txt"
    a_file.write_text("x", encoding="utf-8")
    _registered(monkeypatch, ["", "relative/bin", str(tmp_path / "missing"), str(a_file),
                              "bad\0dir", str(first)])
    _, dirs = policy.controlled_path(tree, str(host))
    assert dirs == [first.resolve(), venv.resolve(), host.resolve()]


def test_duplicates_keep_only_the_first_place(monkeypatch, layout):
    tree, venv, host, first, _ = layout
    _registered(monkeypatch, [str(host), str(venv), str(host)])
    _, dirs = policy.controlled_path(tree, os.pathsep.join([str(first), str(host), str(venv)]))
    assert dirs == [host.resolve(), venv.resolve(), first.resolve()]


def test_lookup_failure_keeps_the_previous_path(monkeypatch, layout):
    tree, venv, host, *_ = layout

    def broken():
        raise RuntimeError("store not ready")

    monkeypatch.setattr(system_paths, "list_dirs", broken)
    _, dirs = policy.controlled_path(tree, str(host))
    assert dirs == [venv.resolve(), host.resolve()]


def test_nothing_registered_keeps_the_previous_path(monkeypatch, layout):
    tree, venv, host, *_ = layout
    _registered(monkeypatch, [])
    _, dirs = policy.controlled_path(tree, str(host))
    assert dirs == [venv.resolve(), host.resolve()]


def test_auto_found_venv_link_outside_worktree_is_still_refused(monkeypatch, tmp_path):
    tree = tmp_path / "tree"
    tree.mkdir()
    outside = tmp_path / "outside_venv"
    (outside / BIN).mkdir(parents=True)
    try:
        (tree / ".venv").symlink_to(outside, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable")
    registered = tmp_path / "registered"
    registered.mkdir()
    host = tmp_path / "host"
    host.mkdir()
    _registered(monkeypatch, [str(registered)])
    _, dirs = policy.controlled_path(tree, str(host))
    assert dirs == [registered.resolve(), host.resolve()]


def _link_to_split_name(tmp_path: Path, link_name: str) -> tuple[Path, Path]:
    """A link without ``os.pathsep`` whose target folder name holds one."""
    target = tmp_path / f"real{os.pathsep}bin"
    try:
        target.mkdir()
    except (OSError, ValueError):
        pytest.skip("a folder name with os.pathsep is unavailable")
    link = tmp_path / link_name
    try:
        link.symlink_to(target, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable")
    return link, target


def test_registered_link_to_split_name_stays_one_entry(monkeypatch, layout, tmp_path):
    tree, venv, host, *_ = layout
    link, target = _link_to_split_name(tmp_path, "registered_link")
    _registered(monkeypatch, [str(link)])
    value, dirs = policy.controlled_path(tree, os.pathsep.join([str(link), str(host)]))
    assert dirs == [link, venv.resolve(), host.resolve()]
    assert value.split(os.pathsep) == [str(link), str(venv.resolve()), str(host.resolve())]
    assert str(target) not in value


def test_host_link_to_split_name_stays_one_entry(monkeypatch, layout, tmp_path):
    tree, venv, host, *_ = layout
    link, _target = _link_to_split_name(tmp_path, "host_link")
    _registered(monkeypatch, [])
    value, dirs = policy.controlled_path(tree, os.pathsep.join([str(link), str(host)]))
    assert dirs == [venv.resolve(), link, host.resolve()]
    assert value.split(os.pathsep) == [str(venv.resolve()), str(link), str(host.resolve())]


@posix_only
def test_registered_link_to_split_name_finds_its_executable_first(monkeypatch, layout, tmp_path):
    tree, venv, host, *_ = layout
    link, target = _link_to_split_name(tmp_path, "registered_link")
    for folder in (target, venv, host):
        _probe(folder)
    _registered(monkeypatch, [str(link)])
    value, _ = policy.controlled_path(tree, str(host))
    resolved = policy.resolve_command(PROBE, [], tree, value, denied=frozenset())
    assert Path(resolved.executable).parent == target.resolve()


# --- the call sites -----------------------------------------------------------------------

@posix_only
@pytest.mark.parametrize("module_name", ["flowgate.interaction.chat.session.command_policy",
                                         "flowgate.interaction.chat.runtime.command_policy"])
def test_chat_command_resolve_puts_registered_first(monkeypatch, layout, module_name):
    import importlib
    chat = importlib.import_module(module_name)
    tree, venv, host, first, _ = layout
    for folder in (venv, host, first):
        _probe(folder)
    _registered(monkeypatch, [str(first)])
    monkeypatch.setenv("PATH", str(host))
    command = chat.ChatCommand(PROBE, (), ".", 30, "test", False)
    resolved, _cwd, path_value = chat.resolve(command, tree)
    assert path_value.split(os.pathsep)[0] == str(first.resolve())
    assert Path(resolved.executable).parent == first.resolve()


def _capture_resolution(monkeypatch, target_policy, seen):
    def fake_resolve(program, args, root, path_value, *rest, **kw):
        seen.append(path_value)
        raise target_policy.PolicyError("captured_for_test")

    monkeypatch.setattr(target_policy, "resolve_command", fake_resolve)


def test_self_check_admission_puts_registered_first(monkeypatch, layout):
    from flowgate.delivery.report.self_check import service, quota
    tree, venv, host, first, _ = layout
    _registered(monkeypatch, [str(first)])
    monkeypatch.setattr(service, "_HOST_PATH", str(host))
    monkeypatch.setattr(service.db_projects, "tr_self_check_enabled", lambda _p: True)
    monkeypatch.setattr(service, "_validate_request", lambda _r: (PROBE, [], ".", 30))
    monkeypatch.setattr(quota, "resolve", lambda *_a: {"run_timeout_sec": 60})
    monkeypatch.setattr(quota, "allowance", lambda _l: {"remaining": 1})
    monkeypatch.setattr(service, "_requested_share", lambda _r: 1)
    monkeypatch.setattr(service, "_worktree", lambda _t: tree)
    seen: list[str] = []
    _capture_resolution(monkeypatch, service.policy, seen)
    with pytest.raises(service.SelfCheckError):
        service._admit({"project_id": "p", "group_id": "g"}, {"program": PROBE}, None)
    assert seen and seen[0].split(os.pathsep) == [str(first.resolve()), str(venv.resolve()),
                                                  str(host.resolve())]


def test_spec_run_command_puts_registered_first(monkeypatch, layout, tmp_path):
    from flowgate.ai.invoke import spec_execution
    from flowgate.delivery.verify.runs import service as runner
    tree, venv, host, first, _ = layout
    _registered(monkeypatch, [str(first)])
    monkeypatch.setattr(runner, "_allocate_port", lambda: 0)
    monkeypatch.setattr(runner, "_execution_env", lambda *_a, **_k: {})
    monkeypatch.setattr(spec_execution.process_runner, "child_env", lambda *_a, **_k: {"PATH": str(host)})
    seen: list[str] = []
    _capture_resolution(monkeypatch, spec_execution.command_policy, seen)
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    result = spec_execution.ExistingRunnerAdapter.run_command(
        {"case_id": "c1"}, {"command": {"program": PROBE, "args": [], "cwd": "."}, "path": ""},
        tree, scratch, None, submitted_by="test", source_identity=None)
    assert result["status"] == "BLOCKED"
    assert seen and seen[0].split(os.pathsep) == [str(first.resolve()), str(venv.resolve()),
                                                  str(host.resolve())]
