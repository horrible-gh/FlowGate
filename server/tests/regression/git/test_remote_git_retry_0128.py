"""flowgate.v02test.0128: every remote git command is retried in one place, ``command._run_git``.

F120 had put a retry around one fetch (the push's); the fetch of the update step, the remote refresh
and every other remote command still failed on the first passing fault. The retry now lives where
every git command runs, and an architecture check keeps remote commands from running anywhere else.
"""
import ast
import os
import subprocess
from pathlib import Path

import pytest

from flowgate.infra.git import command

SERVER = Path(__file__).resolve().parents[3]
SOURCE = SERVER / "flowgate"


@pytest.fixture
def fake_git(monkeypatch, tmp_path):
    """``subprocess.run`` of git replaced by a script of (returncode, stderr) answers."""
    calls, sleeps, script = [], [], []

    def run(args, **kwargs):
        calls.append(list(args))
        answer = script.pop(0) if script else (0, "")
        if answer == "timeout":
            raise subprocess.TimeoutExpired(args, kwargs.get("timeout"))
        returncode, stderr = answer
        return subprocess.CompletedProcess(args, returncode, "", stderr)
    monkeypatch.setattr(command.subprocess, "run", run)
    monkeypatch.setattr(command, "_write_askpass", lambda: (tmp_path / "askpass", None))
    monkeypatch.setattr(command, "REMOTE_RETRY_DELAYS", (2, 5))
    monkeypatch.setattr(command, "_sleep", sleeps.append)
    return calls, sleeps, script


HUNG_UP = "fatal: the remote end hung up unexpectedly"
NO_HOST = "fatal: unable to access 'https://git.example.invalid/r.git/': Could not resolve host: git.example.invalid"
REJECTED = (" ! [rejected]        main -> main (stale info)\n"
            "error: failed to push some refs to 'https://git.example.invalid/r.git'")


@pytest.mark.parametrize("args", [
    ["fetch", "origin"], ["fetch", "--prune", "origin"], ["push", "origin", "abc:refs/heads/main"],
    ["ls-remote", "origin", "refs/heads/main"], ["clone", "--branch", "main", "url", "dir"],
    ["pull", "origin", "main"], ["-c", "protocol.version=2", "fetch", "origin"],
])
def test_a_passing_remote_failure_is_retried_until_it_passes(fake_git, args):
    calls, sleeps, script = fake_git
    script[:] = [(128, HUNG_UP), "timeout", (0, "")]
    proc = command._run_git(args, secret="s3cret")
    assert proc.returncode == 0
    assert len(calls) == 3 and sleeps == [2, 5]


def test_the_last_failure_comes_back_after_three_tries(fake_git):
    calls, sleeps, script = fake_git
    script[:] = [(128, NO_HOST)] * 3
    proc = command._run_git(["fetch", "origin"])
    assert (proc.returncode, proc.cause) == (128, "network")
    assert len(calls) == 3 and sleeps == [2, 5]
    assert command.git_failure_details(proc, "fetch") == {"stage": "fetch", "cause": "network"}


@pytest.mark.parametrize("stderr", [
    "fatal: Authentication failed for 'https://git.example.invalid/r.git/'",
    REJECTED,
    "fatal: couldn't find remote ref refs/heads/gone",
    "fatal: '/no/such/repo' does not appear to be a git repository",
    "remote: Repository not found.",
])
def test_a_failure_that_would_fail_again_stops_at_once(fake_git, stderr):
    calls, sleeps, script = fake_git
    script[:] = [(128, stderr)]
    proc = command._run_git(["fetch", "origin"])
    assert proc.returncode == 128 and len(calls) == 1 and sleeps == []


def test_an_unexplained_failure_is_retried(fake_git):
    calls, sleeps, script = fake_git
    script[:] = [(128, "fatal: unable to access 'https://x.invalid/': unspecified error"), (0, "")]
    assert command._run_git(["fetch", "origin"]).returncode == 0
    assert len(calls) == 2 and sleeps == [2]


def test_a_local_command_is_never_retried(fake_git):
    calls, sleeps, script = fake_git
    script[:] = [(128, HUNG_UP)]
    assert command._run_git(["merge", "--ff-only", "origin/main"]).returncode == 128
    assert len(calls) == 1 and sleeps == []


@pytest.mark.parametrize("stderr", [
    HUNG_UP, "fatal: early EOF", "error: RPC failed; curl 56 Recv failure: Connection reset by peer",
    "fatal: unable to access 'https://x.invalid/': The requested URL returned error: 502",
    "fatal: unable to access 'https://x.invalid/': The requested URL returned error: 503",
    "fatal: unable to access 'https://x.invalid/': The requested URL returned error: 504",
])
def test_a_broken_connection_is_a_network_cause(stderr):
    proc = subprocess.CompletedProcess(["git", "fetch"], 128, "", stderr)
    assert command.git_failure_cause(proc) == "network"


def test_a_push_refused_after_an_unsure_try_gives_back_the_unsure_failure(fake_git):
    # The first push may have landed (the connection broke while sending); its own retry is then
    # refused (stale info). The caller must see the unsure failure, not read its landed push as refused.
    calls, sleeps, script = fake_git
    script[:] = [(128, HUNG_UP), (1, REJECTED)]
    proc = command._run_git(["push", "--force-with-lease=refs/heads/main:abc", "origin", "main"])
    assert len(calls) == 2
    assert proc.stderr == HUNG_UP and proc.cause == "network"


def test_a_push_refused_after_a_try_that_never_connected_is_a_refusal(fake_git):
    calls, sleeps, script = fake_git
    script[:] = [(128, NO_HOST), (1, REJECTED)]
    proc = command._run_git(["push", "origin", "abc:refs/heads/main"])
    assert len(calls) == 2 and "[rejected]" in proc.stderr


def test_a_git_budget_bounds_the_retries(fake_git):
    calls, sleeps, script = fake_git
    script[:] = [(128, NO_HOST)] * 3
    with command.git_budget(3):                   # covers the 2 s wait, not the 5 s one
        proc = command._run_git(["ls-remote", "origin"])
    assert proc.returncode == 128 and len(calls) == 2 and sleeps == [2]
    calls.clear(), sleeps.clear()
    with command.git_budget(0):
        command._run_git(["ls-remote", "origin"])
    assert calls == [] and sleeps == []


def test_the_waits_come_from_the_environment():
    assert command._remote_retry_delays(None) == (2, 5)
    assert command._remote_retry_delays("0,0") == (0.0, 0.0)
    assert command._remote_retry_delays("1, 3, 10") == (1.0, 3.0, 10.0)
    assert command._remote_retry_delays("") == ()
    assert command._remote_retry_delays("x") == (2, 5)


def test_a_real_missing_repository_is_tried_once(monkeypatch, tmp_path):
    if not command.git_available():
        pytest.skip("git binary not available")
    tries = []
    real = command._run_git_once
    monkeypatch.setattr(command, "_run_git_once", lambda *a, **k: tries.append(a) or real(*a, **k))
    proc = command._run_git(["ls-remote", str(tmp_path / "missing")], cwd=tmp_path)
    assert proc.returncode != 0 and len(tries) == 1


# -- architecture: no remote git command outside command._run_git ---------------------------------

_SUBPROCESS_CALLS = {"run", "Popen", "call", "check_call", "check_output", "create_subprocess_exec"}


def _literal_strings(node):
    return [n.value for n in ast.walk(node) if isinstance(n, ast.Constant) and isinstance(n.value, str)]


def test_no_remote_git_command_runs_outside_the_common_runner():
    offenders = []
    for path in sorted(SOURCE.rglob("*.py")):
        rel = path.relative_to(SERVER).as_posix()
        if rel == "flowgate/infra/git/command.py":
            continue
        try:
            tree = ast.parse(path.read_bytes(), filename=rel)
        except SyntaxError:
            continue                              # not importable Python either
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", None)
            if name == "_run_git_once":
                offenders.append(f"{rel}:{node.lineno} calls _run_git_once (use _run_git)")
            if name not in _SUBPROCESS_CALLS or not node.args:
                continue
            words = _literal_strings(node.args[0])
            if "git" in words and set(words) & command.REMOTE_GIT_COMMANDS:
                offenders.append(f"{rel}:{node.lineno} runs a remote git command without _run_git")
    assert offenders == []


def test_the_session_runner_sees_the_same_remote_commands():
    from flowgate.delivery.gate.merge import review
    assert review._NETWORK_GIT_COMMANDS == command.REMOTE_GIT_COMMANDS
    assert review._run_git is command._run_git


# -- the real git binary against a real remote that drops the connection -------------------------

def _git(*args, cwd=None):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
                   cwd=cwd, check=True, capture_output=True)


def _flaky(tmp_path, program, fail_times, message=HUNG_UP):
    """A stand-in for ``git <program>`` on the remote side that fails its first ``fail_times``
    calls with ``message`` (as a dropped connection looks to the client), then serves for real."""
    count = tmp_path / f"{program}.count"
    wrapper = tmp_path / f"flaky-{program}"
    wrapper.write_text(
        "#!/bin/sh\n"
        f'n=$(cat "{count.as_posix()}" 2>/dev/null || echo 0); n=$((n+1)); echo "$n" > "{count.as_posix()}"\n'
        f'if [ "$n" -le {fail_times} ]; then echo "{message}" >&2; exit 128; fi\n'
        f'exec git {program} "$@"\n', encoding="utf-8")
    wrapper.chmod(0o755)
    return wrapper, (lambda: int(count.read_text().strip()) if count.exists() else 0)


@pytest.fixture
def real_remote(monkeypatch, tmp_path):
    """A bare remote with one commit on main and a clone of it whose remote is ``origin``."""
    if not command.git_available() or os.name == "nt":
        pytest.skip("needs the git binary and a POSIX shell for the flaky remote side")
    monkeypatch.setattr(command, "REMOTE_RETRY_DELAYS", (0, 0))
    seed, bare, work = tmp_path / "seed", tmp_path / "remote.git", tmp_path / "work"
    _git("init", "-q", "--bare", "-b", "main", str(bare))
    _git("init", "-q", "-b", "main", str(seed))
    (seed / "a.txt").write_text("one\n", encoding="utf-8")
    _git("add", "a.txt", cwd=seed)
    _git("commit", "-q", "-m", "one", cwd=seed)
    _git("push", "-q", str(bare), "main", cwd=seed)
    _git("clone", "-q", "-b", "main", str(bare), str(work))
    return seed, bare, work


def test_a_real_fetch_that_drops_twice_goes_through_on_the_third_try(real_remote, tmp_path):
    seed, bare, work = real_remote
    (seed / "a.txt").write_text("two\n", encoding="utf-8")
    _git("commit", "-q", "-am", "two", cwd=seed)
    _git("push", "-q", str(bare), "main", cwd=seed)
    wrapper, calls = _flaky(tmp_path, "upload-pack", 2)
    _git("config", "remote.origin.uploadpack", str(wrapper), cwd=work)

    proc = command._run_git(["fetch", "origin"], cwd=work)

    assert proc.returncode == 0, proc.stderr
    assert calls() == 3
    head = subprocess.run(["git", "rev-parse", "main"], cwd=seed, capture_output=True, text=True).stdout
    fetched = subprocess.run(["git", "rev-parse", "origin/main"], cwd=work, capture_output=True, text=True).stdout
    assert fetched == head


def test_a_real_push_that_drops_twice_lands_on_the_third_try(real_remote, tmp_path):
    _seed, bare, work = real_remote
    (work / "a.txt").write_text("from work\n", encoding="utf-8")
    _git("commit", "-q", "-am", "work", cwd=work)
    wrapper, calls = _flaky(tmp_path, "receive-pack", 2)
    _git("config", "remote.origin.receivepack", str(wrapper), cwd=work)

    proc = command._run_git(["push", "origin", "main"], cwd=work)

    assert proc.returncode == 0, proc.stderr
    assert calls() == 3
    local = subprocess.run(["git", "rev-parse", "main"], cwd=work, capture_output=True, text=True).stdout
    remote = subprocess.run(["git", "rev-parse", "main"], cwd=bare, capture_output=True, text=True).stdout
    assert remote == local


def test_a_real_auth_failure_is_not_retried(real_remote, tmp_path):
    _seed, _bare, work = real_remote
    wrapper, calls = _flaky(tmp_path, "upload-pack", 99, "fatal: Authentication failed for 'origin'")
    _git("config", "remote.origin.uploadpack", str(wrapper), cwd=work)

    proc = command._run_git(["fetch", "origin"], cwd=work)

    assert proc.returncode != 0 and proc.cause == "auth"
    assert calls() == 1


def test_a_real_fetch_down_for_good_fails_after_three_tries_as_network(real_remote, tmp_path):
    _seed, _bare, work = real_remote
    wrapper, calls = _flaky(tmp_path, "upload-pack", 99)
    _git("config", "remote.origin.uploadpack", str(wrapper), cwd=work)

    proc = command._run_git(["fetch", "origin"], cwd=work)

    assert proc.returncode != 0 and proc.cause == "network"
    assert calls() == 3
