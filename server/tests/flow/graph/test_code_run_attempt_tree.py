"""A TEST card's code run on an attempt no AI execution prepared (a two-stage card whose scenario a person wrote) has
its attempt tree made without an execution (``workspace.prepare_attempt``), on a real repository and database."""
import pytest

from flowgate.flow.graph.ports import graph_source_hooks
from flowgate.flow.graph.run.execution import workspace
from testkit.seed import delivery_gate
from testkit.seed.graph_test_cards import graph_cards  # noqa: F401 (fixture)


def git_project(graph_cards, git_remote):  # noqa: F811
    from flowgate.infra.git import config
    from flowgate.infra.git.worktree import service
    from flowgate.workspace.project.repository import projects
    from testkit.seed.infra_git import Slot

    remote = git_remote()
    config.save_config(graph_cards.project_id, {"repo_url": remote.bare.as_uri(),
                       "provider": "generic", "base_branch": "main", "enabled": True})
    slot = Slot(remote, projects.get_by_id(graph_cards.project_id), graph_cards.flow)
    assert service.ensure_worktree(slot.project_id, "none", slot.group_id) == "ok"
    return slot.work("rev-parse", "HEAD")


def executions(graph_cards, attempt_id):  # noqa: F811
    return graph_cards.store._fetch_all("SELECT exec_id FROM graph_attempt_runs WHERE attempt_id = ?", [attempt_id])


def test_a_test_card_attempt_no_ai_started_gets_its_tree_without_an_execution(graph_cards, git_remote):  # noqa: F811
    base = git_project(graph_cards, git_remote)
    ts = graph_cards.attempt("ts", input_commit=None, prepared=False)
    graph_cards.run_status("running")
    with pytest.raises(graph_source_hooks.GraphSourceError):
        workspace.source_root(ts)                 # what the code run's token was refused on (managed_worktree_missing)

    workspace.prepare_attempt(ts, project_id=graph_cards.project_id, group_id=graph_cards.flow_id)

    root = workspace.source_root(ts)
    assert root.is_dir()
    assert workspace.attempt(ts)["input_commit"] == base
    assert [event["mode"] for event in graph_cards.events(workspace.CAUSE, ts)] == ["worktree"]
    assert not executions(graph_cards, ts)       # no AI execution was asked for it

    workspace.prepare_attempt(ts, project_id=graph_cards.project_id, group_id=graph_cards.flow_id)
    assert [event["mode"] for event in graph_cards.events(workspace.CAUSE, ts)] == ["worktree"]   # once


def test_a_project_without_git_gets_no_record_from_a_code_run(graph_cards):  # noqa: F811
    ts = graph_cards.attempt("ts", input_commit=None, prepared=False)

    workspace.prepare_attempt(ts, project_id=graph_cards.project_id, group_id=graph_cards.flow_id)

    assert graph_cards.events(workspace.CAUSE, ts) == []                   # never pinned document-only
    assert workspace.attempt(ts)["input_commit"] is None


def test_an_attempt_that_ended_is_not_prepared_for_a_code_run(graph_cards):  # noqa: F811
    ts = graph_cards.attempt("ts", status="ended", input_commit=None, prepared=False)

    with pytest.raises(graph_source_hooks.GraphSourceError) as refused:
        workspace.prepare_attempt(ts, project_id=graph_cards.project_id, group_id=graph_cards.flow_id)

    assert refused.value.details["reason"] == "attempt_not_active"


def test_an_ended_attempt_is_judged_on_the_commit_it_left_and_still_never_written(graph_cards, git_remote):  # noqa: F811
    from flowgate.ai.source import source_fingerprint

    base = git_project(graph_cards, git_remote)
    ts = graph_cards.attempt("ts", status="ended", input_commit=base, prepared=False)

    with pytest.raises(graph_source_hooks.GraphSourceError) as refused:
        workspace.source_root(ts)                 # a write (``mutation``) still needs an active attempt
    assert refused.value.details["reason"] == "attempt_not_active"

    judged = workspace.judged_source(ts)          # no result commit: the input it started from
    assert isinstance(judged, source_fingerprint.CommitTree) and judged.commit == base
    assert judged.tmp_root == delivery_gate.work_folder(graph_cards.flow) / "tmp"
    assert source_fingerprint.measure_commit(judged)["source_revision"] == base   # its repository holds it
    assert list(judged.tmp_root.iterdir()) == []  # its tree was unpacked there and is gone

    graph_cards.set_result(ts, "none", result_commit="feedc0de")
    assert workspace.judged_source(ts).commit == "feedc0de"
    assert workspace.judged_source(ts, ended_only=True).commit == "feedc0de"


def test_only_an_ended_attempt_has_a_source_to_judge_when_asked_for_ended_ones(graph_cards):  # noqa: F811
    ts = graph_cards.attempt("ts", input_commit=None, prepared=False)
    for status in ("active", "invalidated"):
        graph_cards.attempt("ts", status=status, input_commit=None, prepared=False, attempt_id=ts)
        assert workspace.judged_source(ts, ended_only=True) is None     # its tree is neither resolved nor refused


def test_an_ended_attempt_with_no_commit_has_no_source_to_judge(graph_cards):  # noqa: F811
    ts = graph_cards.attempt("ts", status="ended", input_commit=None, prepared=False)

    with pytest.raises(graph_source_hooks.GraphSourceError) as refused:
        workspace.judged_source(ts)

    assert refused.value.details["reason"] == "result_missing"
