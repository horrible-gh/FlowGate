"""flowgate.v02test.0121 (F121-3): a found program runs from the path PATH found it at.

- ``resolve_command()`` returns the path ``shutil.which()`` found (absolute, links not followed)
  as the executable, so a venv ``python3`` (a link to the base interpreter) runs as the venv's
  interpreter and sees the venv's packages.
- The deny list still checks the requested name, the found file's name and the real file's name
  at the end of the links; the real file must still be a file. That real file is recorded as
  ``ResolvedCommand.target``.
- A queued Self-check run starts only if the stored path still leads to the recorded real file
  (``policy.confirm_target``): a link retargeted while the run waited is refused, never run.
- The spawn itself runs the checked file (``executor.ExecTarget``: same device and inode, pinned in
  the process that starts the target) with the found path as ``argv[0]``. A link retargeted after
  the pre-run check is not followed; a target replaced or removed after it is refused at the spawn.
- The chat command policies reuse the same resolution.
"""
from __future__ import annotations

import os
import stat
import subprocess
import sys
import threading
import venv
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from flowgate.delivery.report.self_check import policy

pytestmark = pytest.mark.skipif(os.name == "nt", reason="venv interpreters are links on POSIX only")


@pytest.fixture()
def wt(tmp_path):
    root = tmp_path / "wt"
    root.mkdir()
    return root


def _program(folder: Path, name: str, body: bytes = b"") -> Path:
    """An executable file called ``name`` (the only thing resolution needs)."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_bytes(body)
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


def _venv_link(root: Path, target: Path, name: str = "python3") -> Path:
    folder = root / ".venv" / "bin"
    folder.mkdir(parents=True, exist_ok=True)
    link = folder / name
    link.symlink_to(target)
    return link


def _retarget(link: Path, target: Path) -> None:
    link.unlink()
    link.symlink_to(target)


def _venv_python(root: Path) -> str:
    return str(root.resolve() / ".venv" / "bin" / "python3")


def test_a_venv_link_runs_from_the_venv_path(wt, tmp_path):
    base = _program(tmp_path / "base", "python3.99")
    _venv_link(wt, base)
    path_value, _ = policy.controlled_path(wt, str(base.parent))
    resolved = policy.resolve_command("python3", ["-m", "pytest"], wt, path_value, denied=policy.DENIED)
    assert resolved.executable == _venv_python(wt)
    assert resolved.executable != str(base.resolve())
    assert Path(resolved.executable).is_symlink()
    assert (resolved.name, resolved.origin, resolved.argv_prefix) == ("python3", "project_local", ())
    assert resolved.target == str(base.resolve())             # the checked real file is recorded
    info = os.lstat(base)
    assert resolved.target_id == (info.st_dev, info.st_ino)    # ... and which file it was


def test_a_plain_host_program_keeps_its_path_and_origin(wt, tmp_path):
    host = _program(tmp_path / "host", "pytest")
    path_value, _ = policy.controlled_path(wt, str(host.parent))
    resolved = policy.resolve_command("pytest", ["-q"], wt, path_value, denied=policy.DENIED)
    assert resolved.executable == str(host.resolve())
    assert resolved.origin == "host_path"
    assert resolved.target == resolved.executable


def test_the_found_path_is_made_absolute(tmp_path, monkeypatch):
    _program(tmp_path / "tools", "pytest")
    monkeypatch.chdir(tmp_path)
    resolved = policy.resolve_command("pytest", [], tmp_path, "tools", denied=policy.DENIED)
    assert resolved.executable == str(tmp_path.resolve() / "tools" / "pytest")
    assert Path(resolved.executable).is_absolute()


@pytest.mark.parametrize("target", ["bash", "git", "curl", "sudo"])
def test_a_link_to_a_denied_program_is_still_refused(wt, tmp_path, target):
    _venv_link(wt, _program(tmp_path / "real", target))
    path_value, _ = policy.controlled_path(wt, "")
    with pytest.raises(policy.PolicyError) as refused:
        policy.resolve_command("python3", [], wt, path_value, denied=policy.DENIED)
    assert refused.value.code == "selfcheck_program_denied"


def test_a_link_to_a_git_helper_follows_deny_git_helpers(wt, tmp_path):
    _venv_link(wt, _program(tmp_path / "real", "git-lfs"))
    path_value, _ = policy.controlled_path(wt, "")
    with pytest.raises(policy.PolicyError) as refused:
        policy.resolve_command("python3", [], wt, path_value, denied=policy.DENIED)
    assert refused.value.code == "selfcheck_program_denied"
    allowed = policy.resolve_command("python3", [], wt, path_value, denied=policy.DENIED,
                                     deny_git_helpers=False)
    assert allowed.executable == _venv_python(wt)


def test_a_dangling_link_is_not_found(wt, tmp_path):
    folder = wt / ".venv" / "bin"
    folder.mkdir(parents=True)
    (folder / "python3").symlink_to(tmp_path / "missing")
    path_value, _ = policy.controlled_path(wt, "")
    with pytest.raises(policy.PolicyError) as refused:
        policy.resolve_command("python3", [], wt, path_value, denied=policy.DENIED)
    assert refused.value.code == "selfcheck_executable_not_found"


# ── the stored path runs only while it leads to the checked real file ──

def _checked_venv_link(wt, tmp_path):
    link = _venv_link(wt, _program(tmp_path / "base", "python3.99"))
    path_value, _ = policy.controlled_path(wt, "")
    return link, policy.resolve_command("python3", [], wt, path_value, denied=policy.DENIED)


def test_an_unchanged_link_is_confirmed(wt, tmp_path):
    _, resolved = _checked_venv_link(wt, tmp_path)
    policy.confirm_target(resolved, denied=policy.DENIED)      # no error: runs from the venv path


@pytest.mark.parametrize("target", ["bash", "git", "curl", "sudo", "git-lfs"])
def test_a_link_retargeted_to_a_denied_program_after_the_check_is_refused(wt, tmp_path, target):
    link, resolved = _checked_venv_link(wt, tmp_path)
    _retarget(link, _program(tmp_path / "later", target))
    with pytest.raises(policy.PolicyError) as refused:
        policy.confirm_target(resolved, denied=policy.DENIED)
    assert refused.value.code == "selfcheck_program_denied"


def test_a_link_retargeted_to_another_program_after_the_check_is_refused(wt, tmp_path):
    link, resolved = _checked_venv_link(wt, tmp_path)
    _retarget(link, _program(tmp_path / "later", "python3.98"))
    with pytest.raises(policy.PolicyError) as refused:
        policy.confirm_target(resolved, denied=policy.DENIED)
    assert refused.value.code == "selfcheck_executable_not_found"


def test_a_link_removed_or_left_dangling_after_the_check_is_refused(wt, tmp_path):
    link, resolved = _checked_venv_link(wt, tmp_path)
    _retarget(link, tmp_path / "missing")
    with pytest.raises(policy.PolicyError) as refused:
        policy.confirm_target(resolved, denied=policy.DENIED)
    assert refused.value.code == "selfcheck_executable_not_found"
    link.unlink()
    with pytest.raises(policy.PolicyError) as refused:
        policy.confirm_target(resolved, denied=policy.DENIED)
    assert refused.value.code == "selfcheck_executable_not_found"


def test_a_target_replaced_in_place_after_the_check_is_refused(wt, tmp_path):
    _, resolved = _checked_venv_link(wt, tmp_path)
    real = Path(resolved.target)
    real.unlink()
    _program(real.parent, real.name, b"#!/bin/sh\n")            # same path and name, another file
    with pytest.raises(policy.PolicyError) as refused:
        policy.confirm_target(resolved, denied=policy.DENIED)
    assert refused.value.code == "selfcheck_executable_not_found"


# ── the spawn runs the checked file itself (executor + the real POSIX supervisor) ──

def _spawn(argv: list[str], command, path_value: str, cwd: Path, pinned: bool = True):
    from flowgate.delivery.report.self_check import executor
    extra = {"target": executor.ExecTarget(command.target, *command.target_id)} if pinned else {}
    control, _ = executor.spawn(argv, cwd, {"PATH": path_value}, 30, "scr_0121fp_spawn", **extra)
    try:
        return executor.wait(control, 30, threading.Event())
    finally:
        control.close()


def _checked_script(wt: Path, tmp_path: Path):
    """A venv link to a program of this test, resolved and checked. The program prints a line and
    leaves ``ran`` behind; ``a_bash`` is a refused name that leaves ``bash_ran`` behind."""
    ran, bash_ran = tmp_path / "checked-ran", tmp_path / "bash-ran"
    real = _program(tmp_path / "base", "fg-python", f"#!/bin/sh\necho checked-out\necho x > '{ran}'\n".encode())
    a_bash = _program(tmp_path / "later", "bash", f"#!/bin/sh\necho x > '{bash_ran}'\n".encode())
    link = _venv_link(wt, real)
    path_value, _ = policy.controlled_path(wt, "")
    resolved = policy.resolve_command("python3", [], wt, path_value, denied=policy.DENIED)
    policy.confirm_target(resolved, denied=policy.DENIED)     # the pre-run check passes
    return SimpleNamespace(real=real, a_bash=a_bash, link=link, path_value=path_value, resolved=resolved,
                           ran=ran, bash_ran=bash_ran)


def test_the_spawn_runs_the_checked_file_not_a_link_retargeted_after_the_check(wt, tmp_path):
    c = _checked_script(wt, tmp_path)
    _retarget(c.link, c.a_bash)                                # after the check, before the spawn
    done = _spawn([c.resolved.executable], c.resolved, c.path_value, wt)
    assert (done.exit_code, done.stdout_tail.splitlines()) == (0, ["checked-out"]), done
    assert c.ran.exists() and not c.bash_ran.exists()
    # what the pin prevents: spawning the path follows the new link
    _spawn([c.resolved.executable], c.resolved, c.path_value, wt, pinned=False)
    assert c.bash_ran.exists()


def _swap_for_bash(c):
    c.real.unlink()
    c.real.symlink_to(c.a_bash)


def _replace(c):
    c.real.unlink()
    _program(c.real.parent, c.real.name, f"#!/bin/sh\necho x > '{c.bash_ran}'\n".encode())


@pytest.mark.parametrize("change, code", [
    (_swap_for_bash, "selfcheck_program_denied"),
    (_replace, "selfcheck_executable_not_found"),
    (lambda c: c.real.unlink(), "selfcheck_executable_not_found"),
], ids=["link-to-bash-in-its-place", "replaced-in-place", "removed"])
def test_a_target_changed_after_the_check_is_refused_at_the_spawn(wt, tmp_path, change, code):
    from flowgate.delivery.report.self_check import executor
    c = _checked_script(wt, tmp_path)
    change(c)
    with pytest.raises(executor.TargetChanged) as refused:
        _spawn([c.resolved.executable], c.resolved, c.path_value, wt)
    # the supervisor existed (its record goes to the tree proof); no target was started
    assert refused.value.created and refused.value.ownership.get("supervisor_pid")
    assert "target_pid" not in refused.value.ownership
    assert not c.ran.exists() and not c.bash_ran.exists()
    with pytest.raises(policy.PolicyError) as now:             # the code the run is failed with
        policy.confirm_target(c.resolved, denied=policy.DENIED)
    assert now.value.code == code


def test_open_target_needs_the_checked_inode(wt, tmp_path):
    from flowgate.delivery.report.self_check import executor
    c = _checked_script(wt, tmp_path)
    dev, ino = c.resolved.target_id
    os.close(executor.open_target({"path": c.resolved.target, "dev": dev, "ino": ino}))
    with pytest.raises(executor.TargetChanged) as refused:
        executor.open_target({"path": c.resolved.target, "dev": dev, "ino": ino + 1})
    assert refused.value.created is False
    with pytest.raises(executor.TargetChanged):                # a link is not followed
        executor.open_target({"path": str(c.link), "dev": dev, "ino": ino})


# ── a real venv: the found path is the venv's interpreter with the venv's packages ──

VENV_ONLY_MODULE = "fg_venv_only_0121"
PROBE = (
    "import sys\n"
    "print(sys.prefix)\n"
    "print(sys.prefix != sys.base_prefix)\n"
    "try:\n"
    f"    import {VENV_ONLY_MODULE} as venv_only\n"
    "except ImportError:\n"
    "    print('<not importable>')\n"
    "else:\n"
    "    print(venv_only.MARK)\n"
)


def test_a_real_venv_interpreter_uses_the_venv(tmp_path):
    wt = tmp_path / "work tree with spaces"                   # a normal path may hold spaces
    wt.mkdir()
    venv_dir = wt / ".venv"
    venv.create(venv_dir, with_pip=False, symlinks=True, clear=True)
    if not (venv_dir / "bin" / "python3").is_symlink():
        pytest.skip("this Python did not make a linked venv interpreter")
    # a package installed in the venv only (not in the base interpreter)
    site_packages = sorted((venv_dir / "lib").glob("python*/site-packages"))
    assert len(site_packages) == 1, site_packages
    (site_packages[0] / f"{VENV_ONLY_MODULE}.py").write_text("MARK = 'venv-only package'\n", encoding="utf-8")
    probe = tmp_path / "probe.py"
    probe.write_text(PROBE, encoding="utf-8")

    path_value, _ = policy.controlled_path(wt, os.path.dirname(sys.executable))
    resolved = policy.resolve_command("python3", ["-m", "pytest"], wt, path_value, denied=policy.DENIED)
    assert resolved.executable == _venv_python(wt)

    def lines_of(executable: str) -> list[str]:
        out = subprocess.run([executable, "-I", str(probe)], capture_output=True, text=True, timeout=30,
                             env={"PATH": path_value})
        assert out.returncode == 0, out.stderr
        return out.stdout.splitlines()                         # one value per line, spaces kept

    expected = [str(wt.resolve() / ".venv"), "True", "venv-only package"]
    assert lines_of(resolved.executable) == expected
    # the old behaviour (the real file at the end of the link) left the venv and its packages
    assert lines_of(str(Path(resolved.executable).resolve()))[1:] == ["False", "<not importable>"]
    # the Self-check spawn: the pinned real file started with the venv path as argv[0] is the venv's
    done = _spawn([resolved.executable, "-I", str(probe)], resolved, path_value, tmp_path)
    assert (done.exit_code, done.stdout_tail.splitlines()) == (0, expected), done


def test_the_chat_command_policies_run_the_venv_path(wt, tmp_path):
    from flowgate.interaction.chat.runtime import command_policy as runtime_policy
    from flowgate.interaction.chat.session import command_policy as session_policy

    _venv_link(wt, _program(tmp_path / "base", "python3.99"))
    command = runtime_policy.ChatCommand("python3", ("-m", "pytest"), ".", 60, "test_build", False)
    resolved, cwd, _ = runtime_policy.resolve(command, wt)
    assert (resolved.executable, cwd) == (_venv_python(wt), wt.resolve())
    command = session_policy.ChatCommand("python3", ("-m", "pytest"), ".", 60, "test_build", False)
    resolved, _, _ = session_policy.resolve(command, wt)
    assert resolved.executable == _venv_python(wt)


# ── the queue path: request -> wait -> run, with the real resolution and the real queue ──
# Real: a migrated SQLite store, a git worktree, service._admit -> queue.enqueue (snapshot),
# queue.dispatch_once -> queue.execute -> service._finish (executor). Replaced as in the queue
# suite (test_tr_self_check_queue_0053): the project switch, the worktree resolver, the host cap,
# the instance identity, the SSE broadcast and the locks (a queue run takes none).

QP, QG, QDOC = "p_0121fp", "g_0121fp_1", "d_0121fp_a"


@pytest.fixture(scope="module")
def queue_db_path(migrated_sqlite_db):
    return migrated_sqlite_db("test_selfcheck_found_path_0121.db")


@pytest.fixture
def queue_store(queue_db_path, monkeypatch):
    from sqloader.sqlite3 import SQLiteWrapper
    from flowgate.infra.db import connection
    from flowgate.delivery.report.repository import tr_self_check_runs as runs_db

    real = object.__new__(connection.FlowGateStore)
    real._db, real._sq = SQLiteWrapper(queue_db_path), None
    for module in (connection, runs_db):
        monkeypatch.setattr(module, "get_store", lambda real=real: real)
    now = datetime.now(timezone.utc).isoformat()
    real._execute("DELETE FROM tr_self_check_runs")
    real._execute("INSERT INTO projects (project_id, project_name, is_active, created_at, updated_at) "
                  "VALUES (?, ?, 1, ?, ?) ON CONFLICT(project_id) DO NOTHING", [QP, "P " + QP, now, now])
    real._execute("INSERT INTO groups (group_id, project_id, module, title, status, created_at, updated_at) "
                  "VALUES (?, ?, 'default', 'G', 'OPEN', ?, ?) ON CONFLICT(group_id) DO NOTHING",
                  [QG, QP, now, now])
    real._execute("INSERT INTO documents (doc_id, project_id, group_id, module, type_code, seq, title,"
                  " status, branch, revision_no, rejection_history, created_at, updated_at) VALUES"
                  " (?, ?, ?, 'default', 'TR', 1, 't', 'draft', 'main', 1, '[]', ?, ?)"
                  " ON CONFLICT(doc_id) DO NOTHING", [QDOC, QP, QG, now, now])
    try:
        yield real
    finally:
        try:
            real._db.close()
        except Exception:
            pass


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)


@pytest.fixture
def queued(queue_store, tmp_path, monkeypatch):
    """A git worktree whose ``.venv/bin/python3`` links to this test's interpreter, and the
    admission + queue around the real store."""
    from flowgate.delivery.report.repository import tr_self_check_runs as runs_db
    from flowgate.delivery.report.self_check import queue
    from flowgate.delivery.report.self_check import service
    from flowgate.infra.git.locks import instance_registry

    root = tmp_path / "worktree"
    root.mkdir()
    _git(root, "init", "-q")
    _git(root, "config", "user.email", "t@example.invalid")
    _git(root, "config", "user.name", "t")
    (root / ".gitignore").write_text(".venv/\n", encoding="utf-8")
    (root / "check.py").write_text("print('check ran')\n", encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "init")
    link = _venv_link(root, Path(sys.executable).resolve())
    marker = tmp_path / "retargeted-program-ran"

    monkeypatch.setenv(queue.SNAPSHOT_DIR_ENV, str(tmp_path / "snapshots"))
    monkeypatch.setattr(policy, "unblocked", lambda: frozenset())
    monkeypatch.setattr(service.db_projects, "tr_self_check_enabled", lambda _p: True)
    monkeypatch.setattr(service, "_worktree", lambda _target: root)
    monkeypatch.setattr(service.policy, "host_capacity", lambda host=None: (2, 0))
    monkeypatch.setattr(service, "_emit", lambda row: None)
    monkeypatch.setattr(service.lock_manager, "acquire",
                        lambda *a, **k: SimpleNamespace(ok=False, kind="busy"))
    monkeypatch.setattr(service.lock_manager, "acquire_group",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("G")))
    monkeypatch.setattr(instance_registry, "node_key", lambda: "node-0121fp")
    monkeypatch.setattr(instance_registry, "current_instance_id", lambda: "inst_0121fp")

    def admit():
        target = {"project_id": QP, "group_id": QG, "tr_doc_id": QDOC}
        row = service._admit(target, {"program": "python3", "args": ["check.py"]}, None)
        assert row["status"] == "queued", row
        return row["self_check_run_id"]

    def a_program(name: str) -> Path:
        """A program that leaves ``marker`` behind if it is ever run."""
        return _program(tmp_path / "later", name, f"#!/bin/sh\necho ran > '{marker}'\n".encode())

    def run(run_id: str) -> dict:
        assert queue.dispatch_once() is True
        return runs_db.get_run(run_id)

    checked_marker = tmp_path / "checked-program-ran"

    def use_checked_program() -> Path:
        """Point the venv link at a program of this test (prints a line, leaves ``checked_marker``)."""
        real = _program(tmp_path / "base", "fg-python",
                        f"#!/bin/sh\necho 'checked program ran'\necho ran > '{checked_marker}'\n".encode())
        _retarget(link, real)
        return real

    def before_spawn(change) -> dict:
        """Run ``change`` after the queue's pre-run check (queue.execute -> policy.confirm_target),
        right before the real ``executor.spawn``. Returns the keyword arguments the spawn got."""
        from flowgate.delivery.report.self_check import executor
        real_spawn, seen = executor.spawn, {}

        def spawn(*args, **kwargs):
            seen.update(kwargs)
            change()
            return real_spawn(*args, **kwargs)

        monkeypatch.setattr(executor, "spawn", spawn)
        return seen

    return SimpleNamespace(root=root, link=link, marker=marker, admit=admit, a_program=a_program, run=run,
                           checked_marker=checked_marker, use_checked_program=use_checked_program,
                           before_spawn=before_spawn)


def test_a_queued_run_keeps_the_venv_path_while_its_link_is_unchanged(queued):
    run_id = queued.admit()
    done = queued.run(run_id)
    assert (done["status"], done["exit_code"]) == ("completed", 0), done
    assert "check ran" in done["stdout_tail"]
    assert done["resolved_executable_path"] == _venv_python(queued.root)    # the venv path, not the real file
    assert done["executable_origin"] == "project_local"


@pytest.mark.parametrize("target", ["bash", "curl", "sudo"])
def test_a_link_retargeted_to_a_denied_program_while_queued_is_refused_not_run(queued, target):
    run_id = queued.admit()
    _retarget(queued.link, queued.a_program(target))                       # while the run waits
    done = queued.run(run_id)
    assert (done["status"], done["error_code"]) == ("failed", "selfcheck_program_denied"), done
    assert not queued.marker.exists()                                       # the new target never ran


def test_a_link_retargeted_to_another_program_while_queued_is_refused_not_run(queued):
    run_id = queued.admit()
    _retarget(queued.link, queued.a_program("python3.98"))
    done = queued.run(run_id)
    assert (done["status"], done["error_code"]) == ("failed", "selfcheck_executable_not_found"), done
    assert not queued.marker.exists()


def test_a_link_removed_while_queued_is_refused(queued):
    run_id = queued.admit()
    queued.link.unlink()
    done = queued.run(run_id)
    assert (done["status"], done["error_code"]) == ("failed", "selfcheck_executable_not_found"), done


def test_a_target_replaced_in_place_while_queued_is_refused_not_run(queued):
    real = queued.use_checked_program()
    run_id = queued.admit()
    real.unlink()
    _program(real.parent, real.name, f"#!/bin/sh\necho ran > '{queued.marker}'\n".encode())
    done = queued.run(run_id)
    assert (done["status"], done["error_code"]) == ("failed", "selfcheck_executable_not_found"), done
    assert not queued.marker.exists()


# ── a change after the queue's pre-run check, right before the spawn (the execution boundary) ──

def test_a_link_retargeted_after_the_pre_run_check_does_not_change_what_runs(queued):
    from flowgate.delivery.report.self_check import executor
    queued.use_checked_program()
    run_id = queued.admit()
    seen = queued.before_spawn(lambda: _retarget(queued.link, queued.a_program("bash")))
    done = queued.run(run_id)
    assert isinstance(seen.get("target"), executor.ExecTarget)              # the spawn got the checked file
    assert (done["status"], done["exit_code"]) == ("completed", 0), done
    assert "checked program ran" in done["stdout_tail"]
    assert queued.checked_marker.exists() and not queued.marker.exists()    # the checked file ran, bash never
    assert done["resolved_executable_path"] == _venv_python(queued.root)


@pytest.mark.parametrize("change, code", [
    ("link_to_bash", "selfcheck_program_denied"),
    ("link_to_curl", "selfcheck_program_denied"),
    ("replaced", "selfcheck_executable_not_found"),
    ("removed", "selfcheck_executable_not_found"),
])
def test_a_target_changed_after_the_pre_run_check_is_refused_at_the_spawn(queued, change, code):
    real = queued.use_checked_program()
    run_id = queued.admit()

    def apply() -> None:
        real.unlink()
        if change.startswith("link_to_"):
            real.symlink_to(queued.a_program(change[len("link_to_"):]))
        elif change == "replaced":
            _program(real.parent, real.name, f"#!/bin/sh\necho ran > '{queued.marker}'\n".encode())

    queued.before_spawn(apply)
    done = queued.run(run_id)
    assert (done["status"], done["error_code"]) == ("failed", code), done
    assert done["recovery_state"] == "none", done                         # the empty tree was proved
    assert not queued.marker.exists() and not queued.checked_marker.exists()
