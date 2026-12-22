"""Verdicts taken together (``basis.case_live_states``) look for the source of a card token once: finding an attempt's
tree runs several git commands, and a scenario window judges every case of a card at once."""
from flowgate.ai.source import source_fingerprint
from flowgate.delivery.verify.runs import basis
from testkit.fakes.flow_card_scenario import attempt_hooks, checkout_umask, commit_sources  # noqa: F401 -- fixtures

DOC = {"doc_id": "ts-1", "project_id": "p-1", "group_id": "g-1"}
CASES = [{"case_id": f"TC-{number}", "execution_mode": "manual",
          "definition": {"case_id": f"case-{number}", "definition_version": 1}} for number in range(1, 5)]


def _runs(root, token_id):
    """The stored Basis of a run of each case, made on ``root`` with the card token ``token_id``."""
    stored = basis.case_live(DOC, CASES, source=root)
    for live in stored.values():
        live.pop("probe")
        live["binding"] = {"execution_token_id": token_id, "group_id": DOC["group_id"],
                           "group_case_basis_id": live["basis_id"]}
    source_fingerprint.forget()
    return stored


def _judged(runs, states, source_root):
    keys = [case["definition"]["case_id"] for case in CASES]
    return [basis.case_verdict(DOC, runs[key], case, states[key], source_root=source_root)["state"]
            for key, case in zip(keys, CASES)]


def test_the_cases_of_one_token_ask_for_its_source_once(commit_sources, attempt_hooks):  # noqa: F811
    root, _git = commit_sources
    runs, others = _runs(root, "tok-1"), _runs(root, "tok-2")
    attempt_hooks.source = root
    states = basis.case_live_states(DOC, CASES)

    assert _judged(runs, states, attempt_hooks.judged) == [basis.VALID] * 4 and len(attempt_hooks.asked) == 1
    assert _judged(others, states, attempt_hooks.judged) == [basis.VALID] * 4 and len(attempt_hooks.asked) == 2
    _judged(runs, basis.case_live_states(DOC, CASES), attempt_hooks.judged)     # the next look asks anew
    assert len(attempt_hooks.asked) == 3


def test_a_source_that_could_not_be_found_is_not_looked_for_again(commit_sources, attempt_hooks):  # noqa: F811
    from flowgate.flow.graph.ports import graph_source_hooks

    root, _git = commit_sources
    runs, asked = _runs(root, "tok-1"), []

    def refused(token, **kwargs):
        asked.append(token["token_id"])
        raise graph_source_hooks.GraphSourceError("graph_worktree_unavailable", reason="worktree_missing")

    assert _judged(runs, basis.case_live_states(DOC, CASES), refused) == [basis.UNVERIFIABLE] * 4
    assert asked == ["tok-1"]
