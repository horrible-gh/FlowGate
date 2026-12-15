"""Record post-commit jobs and control the external merge-session boundary."""
from dataclasses import dataclass, field

import pytest


@dataclass
class ApprovalJobs:
    drained: list = field(default_factory=list)
    cleaned: list = field(default_factory=list)


@pytest.fixture
def approval_jobs(monkeypatch):
    from flowgate.flow.graph.run.result import merge
    from flowgate.flow.graph.run.execution import workspace

    jobs = ApprovalJobs()
    monkeypatch.setattr(merge, "request", lambda flow_id, failed=False: jobs.drained.append(flow_id))
    monkeypatch.setattr(workspace, "cleanup_ended", lambda attempt_id: jobs.cleaned.append(attempt_id))
    return jobs


@dataclass
class SessionBoundary:
    open: set = field(default_factory=lambda: {7})
    stopped: list = field(default_factory=list)
    aborted: list = field(default_factory=list)
    refuse_abort: bool = False
    reads: int = 0

    def get(self, merge_id):
        self.reads += 1
        return {"status": "open" if merge_id in self.open else "closed"}

    def abort(self, group_id, merge_id, no_wait=False):
        from flowgate.flow.graph.run.result import merge

        assert no_wait and merge_id in self.stopped
        if self.refuse_abort:
            raise merge.GitServiceError(409, "git_busy", "busy")
        self.aborted.append(merge_id)
        self.open.discard(merge_id)


@pytest.fixture
def session_boundary(monkeypatch):
    from flowgate.flow.card.merge import auto_resolve
    from flowgate.flow.graph.run.result import merge

    boundary = SessionBoundary()
    real_get = merge.db_git.get_session
    monkeypatch.setattr(merge.db_git, "get_session", lambda key:
                        boundary.get(key) if key == 7 else real_get(key))
    monkeypatch.setattr(auto_resolve, "stop_by_person", lambda merge_id, **_: boundary.stopped.append(merge_id))
    monkeypatch.setattr(merge.conflict, "abort_tr_conflict", boundary.abort)
    return boundary


@pytest.fixture
def inflight_merge(monkeypatch):
    """Keep an integrating attempt registered as owned by a live merge."""
    from flowgate.flow.graph.run.result import merge

    def register(attempt_id):
        monkeypatch.setitem(merge._opened, attempt_id, 7)

    return register


@pytest.fixture
def forbid_result_commit(monkeypatch):
    """An obsolete test merge must not reach Git's result-commit operation."""
    from flowgate.flow.graph.run.result import merge

    def refuse(*args, **kwargs):
        pytest.fail("A test-card result must not be committed for integration")

    monkeypatch.setattr(merge.result_commit, "commit_result", refuse)


@pytest.fixture
def finish_effects(monkeypatch):
    """Observe cleanup and merge reflection without replacing their real behavior."""
    from flowgate.flow.graph.run.result import merge

    effects = {"cleaned": [], "reflected": []}
    cleanup = merge.workspace.cleanup_ended
    reflect = merge.reflection.record_merge_commit

    def observe_cleanup(attempt_id):
        effects["cleaned"].append(attempt_id)
        return cleanup(attempt_id)

    def observe_reflection(**kwargs):
        effects["reflected"].append(kwargs)
        return reflect(**kwargs)

    monkeypatch.setattr(merge.workspace, "cleanup_ended", observe_cleanup)
    monkeypatch.setattr(merge.reflection, "record_merge_commit", observe_reflection)
    return effects
