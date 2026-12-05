"""F147-3: a group without a ledger branch keeps its pre-``fg/`` branch (local or origin) instead of forking an
``fg/`` one beside it, and a module id the per-segment rule would empty (``-``) still names a Flow branch."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

os.environ["TESTING"] = "1"
os.environ.setdefault("SECRET_KEY", "test-secret-key-for-testing-only-32c")
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

needs_git = pytest.mark.skipif(shutil.which("git") is None, reason="git is not on PATH")

OLD, NEW = "p147_default_0001", "fg/flow/default/0001"


def _git(cwd, *args):
    out = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    return out.stdout.strip()


@pytest.fixture
def base(tmp_path):
    root = tmp_path / "main"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _git(root, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "init")
    return root


def test_a_hyphen_only_module_names_its_flow_and_lines():
    from flowgate.delivery.gate.merge import review  # noqa: F401  (the server's import order)
    from flowgate.infra.git.worktree import service as wt

    assert wt.worktree_branch_name("p147", "-", "p147.-.0001") == "fg/flow/-/0001"
    assert wt.line_branch_name("fg/flow/-/0001", 2) == "fg/line/-/0001/02"
    assert wt.worktree_branch_name("p147", "a-b", "p147.a-b.0001") == "fg/flow/a-b/0001"


@needs_git
@pytest.mark.parametrize("old_ref, new_ref, expected", [
    (f"refs/heads/{OLD}", None, OLD),                  # only the old local branch
    (f"refs/remotes/origin/{OLD}", None, OLD),         # only the old origin branch
    (f"refs/heads/{OLD}", f"refs/heads/{NEW}", NEW),   # an fg/ branch is there too: it wins
    (None, None, NEW),                                 # a new group
])
def test_a_group_without_a_ledger_name_keeps_its_old_branch(base, old_ref, new_ref, expected):
    from flowgate.delivery.gate.merge import review  # noqa: F401
    from flowgate.infra.git.worktree import service as wt

    for ref in (old_ref, new_ref):
        if ref:
            _git(base, "update-ref", ref, "HEAD")
    assert wt._pre_fg_branch(base, NEW, OLD) == expected
    assert wt._pre_fg_branch(base, NEW, "") == NEW


@needs_git
def test_the_job_does_not_fork_an_fg_branch_beside_a_fetched_old_one(base, tmp_path):
    from flowgate.delivery.gate.merge import review  # noqa: F401
    from flowgate.infra.git.worktree import provision

    slot = provision._Slot("p147", "p147.default.0001", NEW, tmp_path / NEW, base, "main", "t", {},
                           legacy_branch=OLD)
    assert provision._plan(slot)["mode"] == "fork"
    _git(base, "update-ref", f"refs/remotes/origin/{OLD}", "HEAD")
    with pytest.raises(provision._Stop) as stop:
        provision._plan(slot)
    assert stop.value.result.code == "legacy_branch_present"
    slot.legacy_branch = ""
    assert provision._plan(slot)["mode"] == "fork"
