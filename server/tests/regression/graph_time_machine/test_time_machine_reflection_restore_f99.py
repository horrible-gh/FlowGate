"""F99-4: the Graph Time Machine restores from the reflections (real git; the reflection store and sessions faked).

Runs under pytest or directly (``python3 -m tests.regression.graph_time_machine.test_time_machine_reflection_restore_f99``,
cwd server). Every case also checks that no ``git revert`` / ``stash`` / ``commit`` / ``checkout`` / ``reset`` ran.
"""
import base64
import hashlib
import os
import subprocess
import sys
import tempfile
import types
from contextlib import contextmanager
from pathlib import Path

ENV = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
       "GIT_COMMITTER_EMAIL": "t@t"}
CALLS: list = []
FORBIDDEN = {"revert", "stash", "commit", "checkout", "reset", "clean"}

try:
    from flowgate.flow.graph.time_machine import git_revert
except ImportError:                     # direct run without the server's dependencies: stub git_revert's top imports
    for name in ("flowgate.flow.graph.ports.card_document_ports", "flowgate.delivery.gate.merge.review",
                 "flowgate.delivery.report.commit.commit", "flowgate.infra.git.command"):
        sys.modules[name] = types.ModuleType(name)
    sys.modules["flowgate.infra.git.command"].GIT_LOCAL_TIMEOUT_SEC = 60
    from flowgate.flow.graph.time_machine import git_revert


def _git(repo, *args):
    proc = subprocess.run(["git", *args], cwd=str(repo), capture_output=True, text=True, env=ENV)
    assert proc.returncode == 0, f"git {args}: {proc.stderr}"
    return proc.stdout


def _sub(args):
    """The git subcommand of an argument list (``-c x=y`` options skipped)."""
    it = iter(args[1:] if args and args[0] == "git" else args)
    for a in it:
        if a == "-c":
            next(it, None)
        elif not a.startswith("-"):
            return a
    return None


def _run_git(args, cwd=None, timeout=None, author_env=None, **_kw):
    CALLS.append(_sub(list(args)))
    return subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, text=True, env=ENV)


def _raw_run(args, **kw):
    CALLS.append(_sub(list(args)))
    return subprocess.run(args, **kw)


class World:
    """``main`` with one ``--no-ff`` merge per card, oldest first: ``cards`` = [(node, {path: text | None})]."""

    def __init__(self, tmp: Path, mp, cards, recorded=True):
        self.repo, self.objects, self.records, self.parked, self.mp = tmp / "wt", tmp / "obj", [], {}, mp
        self.repo.mkdir(), self.objects.mkdir()
        _git(self.repo, "init", "-q", "-b", "main")
        for name, text in (("a.txt", "1\n"), ("b.txt", "x\n"), ("d.txt", "d\n"), ("e.txt", "e\n")):
            (self.repo / name).write_text(text)
        _git(self.repo, "add", "-A")
        _git(self.repo, "commit", "-q", "-m", "base")
        self.targets, self.commits, rows = [], {}, {}
        for node, files in cards:
            _git(self.repo, "checkout", "-q", "-b", node)
            for path, text in files.items():
                (self.repo / path).unlink() if text is None else (self.repo / path).write_text(text)
            _git(self.repo, "add", "-A")
            _git(self.repo, "commit", "-q", "-m", f"{node} work")
            result = _git(self.repo, "rev-parse", "HEAD").strip()
            _git(self.repo, "checkout", "-q", "main")
            _git(self.repo, "merge", "-q", "--no-ff", "-m", f"merge {node}", node)
            merge = _git(self.repo, "rev-parse", "HEAD").strip()
            parent = _git(self.repo, "rev-parse", "HEAD^1").strip()
            listed = []
            for path in files:
                fid = len(rows) + 1
                rows[fid] = {"project_id": "p", "before_sha256": self._blob(parent, path),
                             "after_sha256": self._blob(merge, path)}
                listed.append({"file_id": fid, "path_b64": base64.b64encode(path.encode()).decode()})
            self.commits[node] = {"commit_sha": merge, "parent_sha": parent, "recorded": recorded, "files": listed}
            self.targets.append({"attempt_id": f"att_{node}", "node_key": node, "commit_sha": merge,
                                 "result_commit": result})
        self.start = _git(self.repo, "rev-parse", "HEAD").strip()
        mp.set(git_revert, "git", types.SimpleNamespace(
            _run_git=_run_git, GIT_READ_TIMEOUT_SEC=15, _GIT_IDENT=["-c", "user.name=F", "-c", "user.email=f@l"],
            cancel_subject=lambda s: f'Revert "{s}"', restore_after_failed_revert=lambda s: None,
            _unmerged_paths=lambda wt: sorted(set(_run_git(["diff", "--name-only", "--diff-filter=U"],
                                                           cwd=wt).stdout.split())),
            check_git_operation_in_progress=lambda wt: None,
            open_cancel_session=lambda f, s, owned_dirt=None: {"ok": True, "session": {"wt_path": self.repo}},
            close_cancel_session=lambda s: None, db_git=types.SimpleNamespace(SESSION_KIND_TR_REVERT="tr_revert")))
        mp.set(git_revert, "subprocess", types.SimpleNamespace(run=_raw_run, TimeoutExpired=subprocess.TimeoutExpired))
        mp.set(git_revert, "tr_commit_service", types.SimpleNamespace(_tree_matches=lambda s, ref: _git(
            self.repo, "rev-parse", "HEAD^{tree}") == _git(self.repo, "rev-parse", ref + "^{tree}")))

        @contextmanager
        def write_paths(_paths):
            yield
        mp.set(git_revert, "document_write_ports", types.SimpleNamespace(write_paths=write_paths,
                                                                         write_gate=lambda _k, _p, fn: fn()))
        pkg = types.ModuleType("flowgate.delivery.report.reflection")
        pkg.service = types.SimpleNamespace(card_commits=lambda f, node: [self.commits[node]],
                                            file_row=lambda f, node, fid: rows.get(fid))
        pkg.store = types.SimpleNamespace(verified_blob=lambda p, sha: self.objects / sha)
        pkg.record = types.SimpleNamespace(record_commit=lambda **kw: self.records.append(kw["commit_kind"]))
        conflict = types.ModuleType("flowgate.delivery.gate.merge.conflict")
        conflict.open_tr_conflict_session = lambda s, **kw: self.parked.update(kw) or {"merge_id": 7, "files": []}
        mp.item(sys.modules, "flowgate.delivery.report.reflection", pkg)
        mp.item(sys.modules, "flowgate.delivery.gate.merge.conflict", conflict)

    def _blob(self, rev, path):
        proc = subprocess.run(["git", "show", f"{rev}:{path}"], cwd=str(self.repo), capture_output=True)
        if proc.returncode != 0:
            return None
        sha = hashlib.sha256(proc.stdout).hexdigest()
        (self.objects / sha).write_bytes(proc.stdout)
        return sha

    def apply(self, resume=False):
        return git_revert.apply("flow_1", "gtm_op", list(self.targets), resume=resume, context={"run_id": "r"})

    def resolve(self, path, text):
        """The conflict window: the person's file, ``git add``, then the window's commit (commit_tr_conflict's path)."""
        (self.repo / path).write_text(text)
        _git(self.repo, "add", path)
        return git_revert.commit_resolution(self.repo, "gtm_op", self.parked["subject"], self.parked["body"])

    def text(self, name):
        return (self.repo / name).read_text() if (self.repo / name).exists() else None

    def head(self):
        return _git(self.repo, "rev-parse", "HEAD").strip()


class MP:
    def __init__(self):
        self.undo = []

    def set(self, obj, name, value):
        self.undo.append(lambda o=obj, n=name, v=getattr(obj, name, None): setattr(o, n, v))
        setattr(obj, name, value)

    def item(self, mapping, key, value):
        self.undo.append(lambda m=mapping, k=key, v=mapping.get(key): m.pop(k, None) if v is None else m.update({k: v}))
        mapping[key] = value


def run(test):
    mp = MP()
    CALLS.clear()
    try:
        with tempfile.TemporaryDirectory() as tmp:
            test(Path(tmp), mp)
            assert not FORBIDDEN & set(CALLS), sorted(FORBIDDEN & set(CALLS))
    finally:
        for undo in reversed(mp.undo):
            undo()


CARD = ("gn_a", {"a.txt": "2\n", "b.txt": None, "c.txt": "new\n"})          # M, D, A


def test_one_card_restores_only_its_files_other_changes_kept():
    def body(tmp, mp):
        w = World(tmp, mp, [CARD])
        (w.repo / "d.txt").write_text("local\n")                             # unstaged, outside
        (w.repo / "e.txt").write_text("staged\n")
        _git(w.repo, "add", "e.txt")                                          # staged, outside: not refused
        out = w.apply()
        assert out["status"] == "ok", out
        assert (w.text("a.txt"), w.text("b.txt"), w.text("c.txt"), w.text("d.txt")) == ("1\n", "x\n", None, "local\n")
        assert _git(w.repo, "diff", "--cached", "--name-only").split() == ["e.txt"]   # still staged, not committed
        assert _git(w.repo, "show", "--name-only", "--format=", "HEAD").split() == ["a.txt", "b.txt", "c.txt"]
        assert w.records == ["revert"] and out["reverts"][0]["revert_commit"] == w.head()
    run(body)


def test_differing_file_not_written_then_rest_after_resolution():
    def body(tmp, mp):
        w = World(tmp, mp, [CARD])
        (w.repo / "a.txt").write_text("2 local\n")
        out = w.apply()
        assert out["status"] == "conflict" and out["pending"] == [], out
        assert w.text("a.txt") == "2 local\n"                                 # worktree file untouched (no markers)
        assert len(_git(w.repo, "ls-files", "-u", "--", "a.txt").splitlines()) == 3
        assert (w.text("b.txt"), w.text("c.txt"), w.head()) == (None, "new\n", w.start)
        resolution = w.resolve("a.txt", "1\n")
        assert git_revert.resolution_committed(w.repo, "gtm_op", w.targets[0]["commit_sha"])   # restart evidence
        out = w.apply(resume=True)
        assert out["status"] == "ok", out
        assert (w.text("a.txt"), w.text("b.txt"), w.text("c.txt")) == ("1\n", "x\n", None)
        assert _git(w.repo, "rev-parse", "HEAD^").strip() == resolution
        assert w.records == ["conflict_resolution", "revert"]
    run(body)


def test_two_cards_resolved_then_given_up_restores_starting_content():
    def body(tmp, mp):
        w = World(tmp, mp, [("gn_old", {"b.txt": "y\n"}), ("gn_new", {"a.txt": "2\n"})])
        (w.repo / "a.txt").write_text("2 local\n")
        (w.repo / "b.txt").write_text("y local\n")
        out = w.apply()                                                      # newest card first
        assert out["conflict_session"]["node_key"] == "gn_new" and out["pending"][0]["node_key"] == "gn_old"
        assert not git_revert.resolution_committed(w.repo, "gtm_op", w.targets[1]["commit_sha"])
        w.resolve("a.txt", "1\n")
        out = w.apply(resume=True)
        assert out["status"] == "conflict" and out["conflict_session"]["node_key"] == "gn_old", out
        assert [r["node_key"] for r in out["reverts"]] == ["gn_new"]
        assert git_revert.abort_conflict(w.repo, "gtm_op")
        out = w.apply(resume=True)
        assert out["status"] == "blocked" and out["reason"] == "conflict_aborted" and out["compensated"], out
        assert (w.text("a.txt"), w.text("b.txt")) == ("2 local\n", "y local\n")   # the starting uncommitted content
        assert _git(w.repo, "diff", "--quiet", w.start, "HEAD") == "" and not _git(w.repo, "ls-files", "-u")
    run(body)


def test_mode_only_change_is_a_difference():
    def body(tmp, mp):
        w = World(tmp, mp, [CARD])
        os.chmod(w.repo / "a.txt", 0o755)                                     # same bytes, exec bit added
        out = w.apply()
        assert out["status"] == "conflict", out
        assert os.stat(w.repo / "a.txt").st_mode & 0o111 and w.text("a.txt") == "2\n"
    run(body)


def test_unrecorded_reflection_refuses_before_writing():
    def body(tmp, mp):
        w = World(tmp, mp, [CARD], recorded=False)
        out = w.apply()
        assert out["status"] == "blocked" and out["reason"] == "reflection_unrecorded", out
        assert w.head() == w.start and w.text("c.txt") == "new\n"
    run(body)


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("PASS", name)
