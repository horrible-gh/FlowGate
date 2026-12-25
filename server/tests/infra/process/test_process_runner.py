import os
import subprocess
import sys
from pathlib import Path

import pytest

from flowgate.infra.process import process_runner

posix_only = pytest.mark.skipif(os.name == "nt", reason="POSIX process groups")
PY = f'"{sys.executable}"'
# A child that blocks until the runner stops it: no fixed wait, the test controls its life.
HOLD = "import threading; threading.Event().wait()"


def test_default_policy_drops_only_server_secrets(store):
    base = {"PATH": "/bin", "MY_TOOL_HOME": "/opt/x", "SECRET_KEY": "s", "FLOWGATE_TOKEN_PEPPER_V1": "p",
            "DB_PASSWORD": "d", "flowgate_storage_dir": "/s"}
    env = process_runner.child_env(None, base=base)
    assert env == {"PATH": "/bin", "MY_TOOL_HOME": "/opt/x"}


def test_cli_policy_passes_only_the_named_variables(store):
    base = {"PATH": "/bin", "HOME": "/home/u", "LC_ALL": "C", "ANTHROPIC_API_KEY": "k", "MY_TOOL_HOME": "/opt/x",
            "GITHUB_ACTIONS": "true", "SECRET_KEY": "s"}
    env = process_runner.child_env(None, policy=process_runner.CHILD_ENV_POLICY_CLI, base=base)
    assert env == {"PATH": "/bin", "HOME": "/home/u", "LC_ALL": "C", "ANTHROPIC_API_KEY": "k"}


def test_cli_passthrough_admits_named_variables_but_never_a_secret(store):
    base = {"FLOWGATE_CLI_ENV_PASSTHROUGH": "my_tool_home, SECRET_KEY, FLOWGATE_TOKEN_PEPPER_V1",
            "MY_TOOL_HOME": "/opt/x", "SECRET_KEY": "s", "FLOWGATE_TOKEN_PEPPER_V1": "p", "OTHER": "o"}
    env = process_runner.child_env(None, policy=process_runner.CHILD_ENV_POLICY_CLI, base=base)
    assert env == {"MY_TOOL_HOME": "/opt/x"}


def test_cli_policy_puts_the_folder_of_installed_packages_behind_python_path(store):
    cli = process_runner.CHILD_ENV_POLICY_CLI
    base = {"PATH": "/bin", "FLOWGATE_TOOLS_PYTHONPATH": "/data/tools/python"}

    assert process_runner.child_env(None, policy=cli, base=base) == {"PATH": "/bin", "PYTHONPATH": "/data/tools/python"}
    own = process_runner.child_env({"PYTHONPATH": "/work/lib"}, policy=cli, base=base)
    assert own["PYTHONPATH"].split(os.pathsep) == ["/work/lib", "/data/tools/python"]
    assert process_runner.child_env(None, policy=cli, base={**base, "FLOWGATE_TOOLS_PYTHONPATH": ""}) == {"PATH": "/bin"}


@pytest.mark.parametrize("own_file", ["sitecustomize.py", "sitecustomize/__init__.py"])
def test_cli_policy_puts_the_folder_in_front_of_another_sitecustomize_only(store, tmp_path, own_file):
    plain, other = tmp_path / "plain", tmp_path / "other"
    plain.mkdir()
    (other / own_file).parent.mkdir(parents=True)
    (other / own_file).write_text("", encoding="utf-8")
    base = {"FLOWGATE_TOOLS_PYTHONPATH": "/data/tools/python"}

    def entries(*own):
        extra = {"PYTHONPATH": os.pathsep.join(map(str, own))}
        env = process_runner.child_env(extra, policy=process_runner.CHILD_ENV_POLICY_CLI, base=base)
        return env["PYTHONPATH"].split(os.pathsep)

    assert entries(plain, other) == [str(plain), "/data/tools/python", str(other)]
    assert entries(plain, "lib") == [str(plain), "/data/tools/python", "lib"]
    assert entries(plain) == [str(plain), "/data/tools/python"]


def test_default_policy_never_shows_the_folder_of_installed_packages(store):
    base = {"PYTHONPATH": "/work/lib", "FLOWGATE_TOOLS_PYTHONPATH": "/data/tools/python"}

    assert process_runner.child_env(None, base=base) == {"PYTHONPATH": "/work/lib"}


def test_explicit_values_are_kept_unfiltered(store):
    base = {"PATH": "/bin", "Lang": "C"}
    extra = {"FLOWGATE_TOKEN": "t", "lang": "ko"}
    env = process_runner.child_env(extra, base=base)
    assert env == {"PATH": "/bin", "FLOWGATE_TOKEN": "t", "lang": "ko"}


def test_unknown_policy_is_refused(store):
    with pytest.raises(ValueError, match="unknown child env policy"):
        process_runner.child_env(None, policy="open", base={})


def test_child_env_does_not_change_the_base(store):
    base = {"PATH": "/bin", "SECRET_KEY": "s"}
    process_runner.child_env({"X": "1"}, base=base)
    assert base == {"PATH": "/bin", "SECRET_KEY": "s"}


@posix_only
def test_popen_kwargs_give_the_child_its_own_session(store, tmp_path):
    kwargs = process_runner.popen_kwargs(tmp_path, {"X": "1"})
    assert kwargs["cwd"] == str(tmp_path) and kwargs["shell"] is True
    assert kwargs["start_new_session"] is True
    assert kwargs["stdout"] == subprocess.PIPE and kwargs["stderr"] == subprocess.PIPE
    assert kwargs["env"]["X"] == "1" and "SECRET_KEY" not in kwargs["env"]


def test_popen_kwargs_without_stdio_leave_the_streams_alone(store, tmp_path):
    kwargs = process_runner.popen_kwargs(tmp_path, None, include_stdio=False)
    assert "stdout" not in kwargs and "stderr" not in kwargs
    assert "env" in kwargs


@pytest.mark.parametrize("data, expected", [
    (None, ""),
    ("text", "text"),
    ("한글".encode("utf-8"), "한글"),
    (b"plain", "plain"),
])
def test_output_is_decoded_to_text(data, expected):
    assert process_runner.safe_decode(data) == expected


def test_undecodable_bytes_are_replaced():
    assert "\N{REPLACEMENT CHARACTER}" in process_runner.safe_decode(b"ok \xff\xfe")


def test_tail_of_a_file_is_its_last_characters(tmp_path):
    (tmp_path / "log.txt").write_text("0123456789", encoding="utf-8")
    assert process_runner.read_tail(tmp_path / "log.txt", 4) == "6789"
    assert process_runner.read_tail(tmp_path / "log.txt", 100) == "0123456789"


def test_tail_of_a_missing_file_is_empty(tmp_path):
    assert process_runner.read_tail(tmp_path / "none.txt", 10) == ""


@posix_only
def test_local_root_is_not_wrapped(tmp_path):
    assert process_runner.unc_safe_shell("echo hi", tmp_path) == ("echo hi", str(tmp_path))


def test_command_output_and_exit_code_are_returned(store, tmp_path):
    timed_out, code, output = process_runner.run_command(
        f'{PY} -c "import sys; print(\'out\'); print(\'err\', file=sys.stderr); sys.exit(3)"', tmp_path, 30, None)
    assert (timed_out, code) == (False, 3)
    assert "out" in output and "err" in output


def test_command_runs_in_the_given_folder(store, tmp_path):
    _timed_out, code, output = process_runner.run_command(f'{PY} -c "import os; print(os.getcwd())"', tmp_path, 30, None)
    assert code == 0
    assert Path(output.strip()).resolve() == tmp_path.resolve()


def test_command_gets_the_explicit_env_and_no_server_secret(store, tmp_path):
    script = "import os; print(os.environ.get('MY_EXPLICIT'), os.environ.get('SECRET_KEY'), os.environ.get('TESTING'))"
    _timed_out, _code, output = process_runner.run_command(f'{PY} -c "{script}"', tmp_path, 30, {"MY_EXPLICIT": "yes"})
    assert output.split() == ["yes", "None", "1"]


@posix_only
def test_command_over_the_timeout_is_stopped_and_keeps_its_partial_output(store, tmp_path):
    script = f"print('started', flush=True); {HOLD}"
    timed_out, code, output = process_runner.run_command(f'{PY} -c "{script}"', tmp_path, 2, None)
    assert timed_out is True and code is None
    assert "started" in output


@posix_only
def test_process_tree_is_killed_including_a_descendant_in_its_own_session(store, tmp_path):
    marker = tmp_path / "grandchild.pid"
    script = (
        "import subprocess, sys, threading;"
        f"p = subprocess.Popen([sys.executable, '-c', '{HOLD}'], start_new_session=True);"
        f"open(r'{marker}', 'w').write(str(p.pid)); {HOLD}"
    )
    proc = subprocess.Popen(f'{PY} -c "{script}"', **process_runner.popen_kwargs(tmp_path, {}))
    try:
        from testkit import wait
        wait.until(lambda: marker.exists() and marker.read_text().strip(), timeout=20)
        grandchild = int(marker.read_text())
        process_runner.kill_process_tree(proc)
        proc.wait(timeout=20)
        wait.until(lambda: not _alive(grandchild), timeout=20, message="descendant still running")
    finally:
        if proc.poll() is None:
            proc.kill()


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    stat = Path(f"/proc/{pid}/stat")
    if not Path("/proc/self/stat").exists():
        return True  # A POSIX host without procfs still has a live PID.
    try:
        return not stat.read_text().rsplit(") ", 1)[-1].startswith("Z")
    except (FileNotFoundError, ProcessLookupError):
        return False  # The process exited after the signal check.


def test_killing_a_finished_process_does_nothing(store, tmp_path):
    proc = subprocess.Popen(f'{PY} -c "pass"', **process_runner.popen_kwargs(tmp_path, {}))
    proc.communicate(timeout=30)
    process_runner.kill_process_tree(proc)
    assert proc.returncode == 0
