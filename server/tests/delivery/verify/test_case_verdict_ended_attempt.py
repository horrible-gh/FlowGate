"""The commit an ended card attempt left (``source_fingerprint.CommitTree``) measures as a checkout of that commit on a
real repository. A case run of a card that ended (``ended``, read by the caller from the records) is not compared with
any source: neither the commit it left nor a Group worktree that moved on or cannot be reached makes it
stale, only a change of its case definition does, and nothing is measured for it. While the attempt runs, its run is
judged on the card's own tree whatever the Group worktree holds: only a change of that tree makes it stale."""
import os
import stat
from pathlib import Path

import pytest

from flowgate.ai.source import source_fingerprint
from flowgate.delivery.verify.runs import basis
from testkit.fakes.flow_card_scenario import (  # noqa: F401 -- fixtures
    attempt_hooks, checkout_umask, commit_sources, git_timeouts, measure_limit)

DOC = {"doc_id": "ts-1", "project_id": "p-1", "group_id": "g-1"}
CASE = {"case_id": "TC-1", "execution_mode": "manual", "definition": {"case_id": "case-1", "definition_version": 1}}
# The Group's Basis when the run was made: another source (``G``), or the attempt tree's own bytes (None).
APART, HELD = "G", None


def _commit(root, sha):
    return source_fingerprint.CommitTree(repo=root, commit=sha, tmp_root=root.parent / "flow-tmp")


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


def _watched_commit(root, git, then):
    """A commit with a file whose checkout filter notes the temp folders Git gave it, then runs the shell command
    ``then``. ``(source, temp folders)``: the second answers the folders it noted."""
    noted = root.parent / "temp-dirs.txt"
    (root / ".gitattributes").write_text("*.txt filter=watched\n", encoding="utf-8")
    (root / "watched.txt").write_text("text\n", encoding="utf-8")
    git("add", "-A")
    git("commit", "-q", "-m", "watched")
    git("config", "filter.watched.smudge",
        f"printf '%s\\n' \"$TMPDIR\" \"$TMP\" \"$TEMP\" > '{noted.as_posix()}'; {then}")
    git("config", "filter.watched.required", "true")
    return (_commit(root, git("rev-parse", "HEAD")),
            lambda: {Path(line) for line in noted.read_text(encoding="utf-8").splitlines()})


def _assert_was_in_a_run_folder_that_is_gone(source, folders):
    (temp,) = folders
    assert temp.name == "tmp" and temp.parent.name.startswith("commit-")
    assert temp.parent.parent == source.tmp_root.resolve()
    assert list(source.tmp_root.iterdir()) == []


@pytest.mark.usefixtures("store")       # a folder is deleted through the write gate, which is connected with the store
def test_git_has_its_temp_folder_in_the_run_folder_a_commit_is_checked_out_in(commit_sources):  # noqa: F811
    source, folders = _watched_commit(*commit_sources, "cat")

    measured = source_fingerprint.measure_commit(source)

    assert "watched.txt" in measured["hashes"]
    _assert_was_in_a_run_folder_that_is_gone(source, folders())


@pytest.mark.usefixtures("store")
@pytest.mark.parametrize("ending", ["fails", "times out"])
def test_a_commit_whose_checkout_does_not_finish_leaves_nothing(commit_sources, measure_limit, tmp_path,  # noqa: F811
                                                                ending):
    release = tmp_path / "release.flag"
    held = f"n=0; while [ ! -e '{release.as_posix()}' ] && [ $n -lt 300 ]; do sleep 0.1; n=$((n+1)); done"
    source, folders = _watched_commit(*commit_sources, "exit 1" if ending == "fails" else held)
    if ending == "times out":
        measure_limit(3)

    try:
        with pytest.raises(source_fingerprint.SourceFingerprintError) as refused:
            source_fingerprint.measure_commit(source)
    finally:
        release.touch()

    assert refused.value.code == "revision_unavailable"
    assert source_fingerprint.commit_memo(source) is None
    _assert_was_in_a_run_folder_that_is_gone(source, folders())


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


def _group_states(state):
    """The Group's live state as the run's baseline (``state``), as a Group worktree that moved on, as a display path
    with nothing remembered of it and as a Group worktree that cannot be reached any more."""
    return (state, {"live": {"basis_id": "moved"}, "state": None, "reasons": [], "no_worktree": False},
            {"live": None, "state": basis.UNCHECKED, "reasons": [basis.REASON_NOT_MEASURED], "no_worktree": False},
            {"live": None, "state": basis.UNVERIFIABLE, "reasons": [basis.REASON_UNMEASURABLE + ":worktree_missing"],
             "no_worktree": False})


def _unreachable(token, **kwargs):
    """``graph_source_hooks.judged_source`` of an ended attempt whose Group repository cannot be found."""
    from flowgate.flow.graph.ports import graph_source_hooks
    raise graph_source_hooks.GraphSourceError("graph_worktree_unavailable", reason="repository_missing")


@pytest.mark.parametrize("group", [APART, HELD])
def test_a_run_of_an_ended_attempt_stays_valid_on_the_commit_it_left(commit_sources, attempt_hooks, tmp_path,  # noqa: F811
                                                                     group):
    root, git = commit_sources
    stored, state = _card_run(root, group)
    attempt_hooks.source = _left(root, git, tmp_path, change=False)    # another commit, the same source

    shown = basis.case_verdict(DOC, stored, CASE, state, memo=True, source_root=attempt_hooks.judged, ended=True)
    judged = basis.case_verdict(DOC, stored, CASE, state, memo=False, source_root=attempt_hooks.judged, ended=True)

    assert (shown["state"], shown["reasons"]) == (basis.VALID, [])
    assert (judged["state"], judged["reasons"]) == (basis.VALID, [])
    assert source_fingerprint.commit_memo(attempt_hooks.source) is None   # nothing was measured for it
    assert attempt_hooks.asked == []                                      # no source was even asked for


@pytest.mark.parametrize("group", [APART, HELD])
def test_a_run_of_an_ended_attempt_stays_valid_when_the_commit_it_left_or_the_group_changed_the_source(  # noqa: F811
        commit_sources, attempt_hooks, tmp_path, group):
    root, git = commit_sources
    stored, state = _card_run(root, group)
    attempt_hooks.source = _left(root, git, tmp_path, change=True)     # what it left is not what the run was made on

    for live in _group_states(state):
        for memo in (True, False):      # a display, then a decision
            judged = basis.case_verdict(DOC, stored, CASE, live, memo=memo, source_root=attempt_hooks.judged,
                                        ended=True)
            assert (judged["state"], judged["reasons"]) == (basis.VALID, [])
    assert source_fingerprint.commit_memo(attempt_hooks.source) is None


@pytest.mark.parametrize("group", [APART, HELD])
def test_a_run_of_an_ended_attempt_is_stale_only_when_its_case_definition_changed(commit_sources, attempt_hooks,  # noqa: F811
                                                                                 tmp_path, group):
    root, git = commit_sources
    stored, state = _card_run(root, group)
    attempt_hooks.source = _left(root, git, tmp_path, change=False)
    changed = {**CASE, "definition": {"case_id": "case-1", "definition_version": 2}}

    for live in _group_states(state):
        judged = basis.case_verdict(DOC, stored, changed, live, memo=True, source_root=attempt_hooks.judged,
                                    ended=True)
        assert (judged["state"], judged["reasons"]) == (basis.STALE, [basis.REASON_DEFINITION])


@pytest.mark.parametrize("group", [APART, HELD])
def test_a_run_of_an_ended_attempt_keeps_its_verdict_when_its_group_repository_cannot_be_found(commit_sources,  # noqa: F811
                                                                                              group):
    """Whether the card ended is read from its records, not from a source: an ended attempt whose Group repository is
    gone (``judged_source`` raises) with a Group worktree that cannot be measured keeps its run."""
    root, _git = commit_sources
    stored, state = _card_run(root, group)
    unverifiable = _group_states(state)[-1]
    changed = {**CASE, "definition": {"case_id": "case-1", "definition_version": 2}}

    for memo in (True, False):
        judged = basis.case_verdict(DOC, stored, CASE, unverifiable, memo=memo, source_root=_unreachable, ended=True)
        assert (judged["state"], judged["reasons"]) == (basis.VALID, [])
    judged = basis.case_verdict(DOC, stored, changed, unverifiable, memo=False, source_root=_unreachable, ended=True)
    assert (judged["state"], judged["reasons"]) == (basis.STALE, [basis.REASON_DEFINITION])


def test_a_run_whose_attempt_ended_after_its_record_was_read_is_judged_as_ended(commit_sources, attempt_hooks,  # noqa: F811
                                                                               tmp_path):
    root, git = commit_sources
    stored, state = _card_run(root, APART)
    attempt_hooks.source = _left(root, git, tmp_path, change=True)     # the hook already gives the commit it left

    judged = basis.case_verdict(DOC, stored, CASE, state, memo=False, source_root=attempt_hooks.judged)

    assert (judged["state"], judged["reasons"]) == (basis.VALID, [])
    assert source_fingerprint.commit_memo(attempt_hooks.source) is None


def _active_run(root, git, tmp_path):
    """A case run made in an active card attempt's own tree, checked out of the Group worktree ``root`` (``git
    worktree add``) so both held the same bytes when the run was made: its Basis is the Group's of that moment
    (``group_case_basis_id``). ``(tree, stored Basis)``; nothing stays remembered."""
    tree = tmp_path / "attempt"
    git("worktree", "add", "-q", "--detach", str(tree), "HEAD")
    stored = basis.case_live(DOC, [CASE], source=tree)["case-1"]
    stored.pop("probe")
    group_id = basis.case_live(DOC, [CASE], source=root)["case-1"]["basis_id"]
    assert group_id == stored["basis_id"]
    stored["binding"] = {"execution_token_id": "tok-1", "group_id": DOC["group_id"], "group_case_basis_id": group_id}
    source_fingerprint.forget()
    return tree, stored


@pytest.mark.parametrize("changed, expected", [
    ((), (basis.VALID, [])),
    (("card",), (basis.STALE, [basis.REASON_SOURCE])),
    (("group",), (basis.VALID, [])),
    (("card", "group"), (basis.STALE, [basis.REASON_SOURCE])),
])
def test_a_run_of_an_active_attempt_is_judged_on_the_cards_own_tree_whatever_the_group_holds(  # noqa: F811
        commit_sources, attempt_hooks, tmp_path, changed, expected):
    """While the card runs only a change of its own tree makes its run stale (``source_changed``): the attempt's tree
    and the Group worktree held the same bytes when the run was made, and the Group changing alone changes nothing."""
    root, git = commit_sources
    tree, stored = _active_run(root, git, tmp_path)
    if "card" in changed:
        (tree / "server" / "app" / "main.py").write_text("print('card')\n", encoding="utf-8")
    if "group" in changed:
        (root / "server" / "app" / "main.py").write_text("print('group')\n", encoding="utf-8")
    attempt_hooks.source = tree                                         # the attempt still works in its tree
    group = basis.case_live_states(DOC, [CASE])["case-1"]               # the Group worktree measured now

    assert (group["live"]["basis_id"] == stored["basis_id"]) == ("group" not in changed)
    judged = basis.case_verdict(DOC, stored, CASE, group, memo=False, source_root=attempt_hooks.judged)

    assert (judged["state"], judged["reasons"]) == expected
    assert attempt_hooks.asked == [False]                               # its tree, never whether it ended


def test_verdicts_taken_together_measure_the_cards_tree_once(commit_sources, attempt_hooks, tmp_path):  # noqa: F811
    root, git = commit_sources
    tree, stored = _active_run(root, git, tmp_path)
    attempt_hooks.source = tree
    group = basis.case_live_states(DOC, [CASE])["case-1"]

    first = basis.case_verdict(DOC, stored, CASE, group, source_root=attempt_hooks.judged)
    (tree / "server" / "app" / "main.py").write_text("print('card')\n", encoding="utf-8")
    second = basis.case_verdict(DOC, stored, CASE, group, source_root=attempt_hooks.judged)

    assert (first["state"], second["state"]) == (basis.VALID, basis.VALID)      # the one measurement of these verdicts
    again = basis.case_live_states(DOC, [CASE])["case-1"]
    assert basis.case_verdict(DOC, stored, CASE, again, source_root=attempt_hooks.judged)["state"] == basis.STALE


def test_verdicts_taken_together_look_for_the_source_of_a_card_token_once(commit_sources, attempt_hooks,  # noqa: F811
                                                                         tmp_path):
    """Finding an attempt's tree runs git: many cases of one run ask for it once, another token's run asks again."""
    root, git = commit_sources
    tree, stored = _active_run(root, git, tmp_path)
    other = {**stored, "binding": {**stored["binding"], "execution_token_id": "tok-2"}}
    cases = [{**CASE, "definition": {"case_id": f"case-{number}", "definition_version": 1}} for number in range(1, 5)]
    attempt_hooks.source = tree
    states = basis.case_live_states(DOC, cases)

    def judged(run, states):
        return [basis.case_verdict(DOC, run, case, states[case["definition"]["case_id"]],
                                   source_root=attempt_hooks.judged)["state"] for case in cases]

    assert judged(stored, states)[0] == basis.VALID and attempt_hooks.asked == [False]
    assert judged(other, states)[0] == basis.VALID and attempt_hooks.asked == [False] * 2
    judged(stored, basis.case_live_states(DOC, cases))                  # the next look asks anew
    assert attempt_hooks.asked == [False] * 3


def test_a_source_that_could_not_be_found_is_not_looked_for_again_for_the_next_case(  # noqa: F811
        commit_sources, attempt_hooks, tmp_path):
    from flowgate.flow.graph.ports import graph_source_hooks

    root, git = commit_sources
    _tree, stored = _active_run(root, git, tmp_path)
    state = basis.case_live_states(DOC, [CASE])["case-1"]
    asked = []

    def refused(token, **kwargs):
        asked.append(token["token_id"])
        raise graph_source_hooks.GraphSourceError("graph_worktree_unavailable", reason="worktree_missing")

    judged = [basis.case_verdict(DOC, stored, CASE, state, source_root=refused)["state"] for _ in range(2)]

    assert judged == [basis.UNVERIFIABLE] * 2 and asked == ["tok-1"]


def test_a_tree_that_could_not_be_measured_is_not_measured_again_for_the_next_case(commit_sources,  # noqa: F811
                                                                                  attempt_hooks, tmp_path):
    root, git = commit_sources
    tree, stored = _active_run(root, git, tmp_path)
    group = basis.case_live_states(DOC, [CASE])["case-1"]
    attempt_hooks.source = tmp_path / "gone"

    first = basis.case_verdict(DOC, stored, CASE, group, source_root=attempt_hooks.judged)
    tree.rename(attempt_hooks.source)                    # measurable now, but these verdicts already asked for it
    second = basis.case_verdict(DOC, stored, CASE, group, source_root=attempt_hooks.judged)

    assert (first["state"], second["state"]) == (basis.UNVERIFIABLE, basis.UNVERIFIABLE)


def test_git_gets_the_time_the_measurement_has_left(commit_sources, git_timeouts):  # noqa: F811
    """A ``git status`` that needs more than half a minute on a busy disk is waited for, not a missing revision."""
    root, _git = commit_sources

    source_fingerprint.measure(root)

    assert len(git_timeouts) == 4 and min(git_timeouts) > 30


@pytest.mark.parametrize("change, expected", [(False, (basis.VALID, [])), (True, (basis.STALE, [basis.REASON_SOURCE]))])
def test_a_run_of_an_active_attempt_apart_from_the_group_is_judged_on_the_cards_own_tree(  # noqa: F811
        commit_sources, attempt_hooks, tmp_path, change, expected):
    """The attempt's tree and the Group held other bytes when the run was made: the attempt's tree alone is judged."""
    root, git = commit_sources
    stored, state = _card_run(root, APART)
    tree = tmp_path / "attempt"
    git("worktree", "add", "-q", "--detach", str(tree), "HEAD")
    if change:
        (tree / "server" / "app" / "main.py").write_text("print('b')\n", encoding="utf-8")
    attempt_hooks.source = tree                                         # the attempt still works in its tree

    judged = basis.case_verdict(DOC, stored, CASE, state, memo=False, source_root=attempt_hooks.judged)

    assert (judged["state"], judged["reasons"]) == expected
    assert attempt_hooks.asked == [False]


@pytest.mark.parametrize("group", [APART, HELD])
def test_a_run_of_an_active_attempt_whose_source_cannot_be_resolved_fails_closed(commit_sources, group):  # noqa: F811
    from flowgate.flow.graph.ports import graph_source_hooks

    root, _git = commit_sources
    stored, state = _card_run(root, group)

    def refused(token, **kwargs):
        raise graph_source_hooks.GraphSourceError("graph_worktree_unavailable", reason="worktree_missing")

    judged = basis.case_verdict(DOC, stored, CASE, state, memo=False, source_root=refused)

    assert (judged["state"], judged["reasons"]) == (
        basis.UNVERIFIABLE, [basis.REASON_UNMEASURABLE + ":execution_source_unavailable"])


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
