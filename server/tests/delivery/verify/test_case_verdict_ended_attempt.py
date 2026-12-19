"""A case run made in a card attempt's own tree is judged, once the attempt ended, on the commit it left
(``source_fingerprint.CommitTree``), measured as a checkout of that commit on a real repository: the same source keeps
the run valid, a changed one makes it stale -- also when the attempt's tree held the Group's own bytes, so the Group
still matching the run proves nothing -- and a display path with nothing remembered measures the commit once."""
import os
import stat

import pytest

from flowgate.ai.source import source_fingerprint
from flowgate.delivery.verify.runs import basis
from testkit.fakes.flow_card_scenario import attempt_hooks, checkout_umask, commit_sources  # noqa: F401 -- fixtures

DOC = {"doc_id": "ts-1", "project_id": "p-1", "group_id": "g-1"}
CASE = {"case_id": "TC-1", "execution_mode": "manual", "definition": {"case_id": "case-1", "definition_version": 1}}
# The Group's Basis when the run was made: another source (``G``), or the attempt tree's own bytes (None).
APART, HELD = "G", None


def _commit(root, sha):
    return source_fingerprint.CommitTree(repo=root, commit=sha)


def _left(root, git, tmp_path, *, change):
    """The commit a card attempt left: its own tree is checked out of ``root`` (``git worktree add``, as a card
    attempt's is), ``change`` committed there; ``root`` itself -- the Group worktree -- stays as it is."""
    tree = tmp_path / "attempt"
    git("worktree", "add", "-q", "--detach", str(tree), "HEAD")
    if change:
        (tree / "server" / "app" / "main.py").write_text("print('b')\n", encoding="utf-8")
    git("-C", str(tree), "commit", "-q", "--allow-empty", "-am", "the attempt's result")
    return _commit(root, git("-C", str(tree), "rev-parse", "HEAD"))


@pytest.mark.parametrize("checkout_umask", [0o022, 0o077])
def test_a_commit_measures_as_a_checkout_of_it_under_the_same_umask(commit_sources, checkout_umask):  # noqa: F811
    if os.name == "nt":
        pytest.skip("no execute bits on Windows")
    root, git = commit_sources
    first = git("rev-parse", "HEAD")

    tree = source_fingerprint.measure(root)
    commit = source_fingerprint.measure_commit(_commit(root, first))

    # Git checked run.sh (100755) out as 0777 less the umask: 0755, or 0700 under 077 -- no mode was set by hand.
    assert stat.S_IMODE((root / "run.sh").stat().st_mode) & 0o111 == 0o111 & ~checkout_umask
    assert commit["content_fingerprint"] == tree["content_fingerprint"]
    assert commit["hashes"] == tree["hashes"] and "run.sh" in commit["hashes"]
    assert (commit["source_revision"], commit["source_dirty"]) == (first, False)
    assert git("status", "--porcelain") == ""


def test_a_commit_holds_only_what_it_committed(commit_sources):  # noqa: F811
    root, git = commit_sources
    first = git("rev-parse", "HEAD")
    before = source_fingerprint.measure_commit(_commit(root, first))
    (root / "server" / "app" / "main.py").write_text("print('b')\n", encoding="utf-8")
    git("commit", "-q", "-am", "two")
    second = git("rev-parse", "HEAD")
    (root / "server" / "app" / "main.py").write_text("print('c')\n", encoding="utf-8")   # left uncommitted
    source_fingerprint.forget()

    assert source_fingerprint.measure_commit(_commit(root, second))["content_fingerprint"] != \
        before["content_fingerprint"]
    assert source_fingerprint.measure_commit(_commit(root, first))["content_fingerprint"] == \
        before["content_fingerprint"]


def test_a_commit_is_measured_once_then_recalled_and_a_missing_one_is_unavailable(commit_sources):  # noqa: F811
    root, git = commit_sources
    source = _commit(root, git("rev-parse", "HEAD"))
    assert source_fingerprint.commit_memo(source) is None

    measured = source_fingerprint.measured_commit(source)      # nothing remembered: measured

    assert source_fingerprint.commit_memo(source) == measured
    assert source_fingerprint.measured_commit(source) is measured   # recalled, not measured again
    for measure in (source_fingerprint.measure_commit, source_fingerprint.measured_commit):
        with pytest.raises(source_fingerprint.SourceFingerprintError) as missing:
            measure(_commit(root, "0" * 40))
        assert missing.value.code == "revision_unavailable"


def _card_run(root, group):
    """A case run made in a card attempt's tree (``root`` at its first commit): ``(stored Basis, Group live state)``.
    ``group`` is the Group's Basis then and now: ``APART`` another source, ``HELD`` the attempt tree's own bytes, so
    the Group's verdict alone is valid. Nothing stays remembered."""
    stored = basis.case_live(DOC, [CASE], source=root)["case-1"]
    stored.pop("probe")
    group_id = group or stored["basis_id"]
    stored["binding"] = {"execution_token_id": "tok-1", "group_id": DOC["group_id"], "group_case_basis_id": group_id}
    source_fingerprint.forget()
    return stored, {"live": {"basis_id": group_id}, "state": None, "reasons": [], "no_worktree": False}


@pytest.mark.parametrize("group", [APART, HELD])
def test_a_run_of_an_ended_attempt_stays_valid_on_the_commit_it_left(commit_sources, attempt_hooks, tmp_path,  # noqa: F811
                                                                     group):
    root, git = commit_sources
    stored, state = _card_run(root, group)
    attempt_hooks.source = _left(root, git, tmp_path, change=False)    # another commit, the same source

    shown = basis.case_verdict(DOC, stored, CASE, state, memo=True, source_root=attempt_hooks.judged)
    judged = basis.case_verdict(DOC, stored, CASE, state, memo=False, source_root=attempt_hooks.judged)

    assert (shown["state"], shown["reasons"]) == (basis.VALID, [])     # the first look measured the commit
    assert source_fingerprint.commit_memo(attempt_hooks.source) is not None
    assert (judged["state"], judged["reasons"]) == (basis.VALID, [])


@pytest.mark.parametrize("group", [APART, HELD])
def test_a_run_of_an_ended_attempt_is_stale_when_the_commit_it_left_changed_the_source(commit_sources, attempt_hooks,  # noqa: F811
                                                                                      tmp_path, group):
    root, git = commit_sources
    stored, state = _card_run(root, group)
    attempt_hooks.source = _left(root, git, tmp_path, change=True)

    for memo in (True, False):          # the first look with nothing remembered, then a decision
        judged = basis.case_verdict(DOC, stored, CASE, state, memo=memo, source_root=attempt_hooks.judged)
        assert judged["state"] == basis.STALE and basis.REASON_SOURCE in judged["reasons"]


def test_a_run_of_an_active_attempt_that_held_the_groups_bytes_keeps_the_groups_verdict(commit_sources,  # noqa: F811
                                                                                        attempt_hooks):
    root, _git = commit_sources
    stored, state = _card_run(root, HELD)
    attempt_hooks.source = root                                         # the attempt still works in its tree

    judged = basis.case_verdict(DOC, stored, CASE, state, memo=True, source_root=attempt_hooks.judged)

    assert (judged["state"], attempt_hooks.asked) == (basis.VALID, [True])   # its tree was not even resolved


@pytest.mark.parametrize("group, expected", [
    (APART, (basis.UNVERIFIABLE, [basis.REASON_UNMEASURABLE + ":execution_source_unavailable"])),
    (HELD, (basis.VALID, [])),
])
def test_a_run_whose_source_cannot_be_resolved_fails_closed_unless_the_group_holds_it(commit_sources, group,  # noqa: F811
                                                                                      expected):
    from flowgate.flow.graph.ports import graph_source_hooks

    root, _git = commit_sources
    stored, state = _card_run(root, group)

    def refused(token, **kwargs):
        raise graph_source_hooks.GraphSourceError("graph_worktree_unavailable", reason="attempt_not_active")

    judged = basis.case_verdict(DOC, stored, CASE, state, memo=False, source_root=refused)

    assert (judged["state"], judged["reasons"]) == expected


@pytest.mark.parametrize("change, expected", [(False, basis.VALID), (True, basis.STALE)])
def test_a_spec_run_of_an_ended_attempt_that_held_the_groups_bytes_is_judged_on_its_commit(commit_sources,  # noqa: F811
                                                                                          attempt_hooks, tmp_path,
                                                                                          change, expected):
    """``run_live_state``: the Group worktree is still the baseline and the run's Basis is that baseline."""
    root, git = commit_sources
    stored = basis.resolve(DOC, [CASE], source=root)
    stored.pop("probe")
    stored["binding"] = {"execution_token_id": "tok-1", "project_id": DOC["project_id"], "group_id": DOC["group_id"],
                         "group_basis_id": stored["basis_id"]}
    attempt_hooks.source = root
    assert basis.verdict(DOC, stored, [CASE], memo=True)["state"] == basis.VALID   # active: the Group's verdict

    attempt_hooks.source = _left(root, git, tmp_path, change=change)
    for memo in (True, False):
        assert basis.verdict(DOC, stored, [CASE], memo=memo)["state"] == expected
