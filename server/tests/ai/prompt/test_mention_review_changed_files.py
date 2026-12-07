"""The review mention's server-computed changed-files manifest: actual changes, reporting state, scope basis."""
import json

import pytest

from flowgate.ai.prompt.mention import service

BASE = "http://testserver/flowgate/api/v1"
HEADER = "## Actual changed-files manifest (server-computed)"


def entry(path, status="M", state="reported", old_path=None):
    return {"path": path, "actual_status": status, "old_path": old_path,
            "reported_in_current_tr": state == "reported", "reported_in_prior_tr": False, "reporting_state": state}


def manifest(*items, total=None):
    return {"total": len(items) if total is None else total, "truncated": False, "items": list(items)}


def scope(**over):
    return {"tr_scope": {"verdict": "pass", "codes": [], "unconfirmed": {"count": 0, "items": []},
                         "file_manifest": manifest(), **over}}


@pytest.fixture
def review(token_rec, target_doc):
    """``review(meta)``: the review mention of a TR whose stored ``meta`` is given."""
    def build(meta):
        doc = dict(target_doc, type_code="TR", meta=meta)
        return service.build_review_mention(token_rec=token_rec, target_doc=doc, api_base_url=BASE,
                                            raw_token="tok-review", locale="en")

    return build


def test_manifest_lists_each_actual_change_with_its_reporting_state(review):
    text = review(scope(verdict="reject", codes=["TRV-004"], file_manifest=manifest(
        entry("server/a.py"), entry("server/leftover.py", "A", "unreported"))))

    assert HEADER in text
    assert "server/a.py [M] -- reported" in text
    assert "server/leftover.py [A] -- unreported" in text
    assert "scope verdict: reject  codes: TRV-004" in text


def test_an_unreported_path_comes_with_an_investigate_before_approving_instruction(review):
    text = review(scope(file_manifest=manifest(entry("server/leftover.py", "A", "unreported"))))

    assert "Investigate EACH one" in text and "  - server/leftover.py" in text
    assert "flag it for removal" in text and "do not approve" in text


def test_an_empty_manifest_says_so_instead_of_omitting_the_section(review):
    text = review(scope(verdict="pass"))

    assert HEADER in text
    assert "(no actual changes detected" in text
    assert "Unreported changes: (none)" in text
    assert "Investigate EACH one" not in text


def test_a_rename_shows_its_old_path_and_unconfirmed_paths_are_listed(review):
    text = review(scope(verdict="warn", codes=["TRV-003"],
                        unconfirmed={"count": 1, "items": ["server/ghost.py"]},
                        file_manifest=manifest(entry("server/new_name.py", "R", old_path="server/old_name.py"))))

    assert "server/new_name.py [R] <- renamed from server/old_name.py -- reported" in text
    assert "  - server/ghost.py" in text


@pytest.mark.parametrize("unconfirmed", [{"count": 0, "items": []}, []])
def test_an_empty_unconfirmed_result_is_not_printed_as_two_fake_paths(review, unconfirmed):
    text = review(scope(unconfirmed=unconfirmed))

    assert "  - count" not in text and "  - items" not in text
    assert "\n  (none)" in text


def test_a_bare_list_of_unconfirmed_paths_is_listed_too(review):
    assert "  - server/ghost.py" in review(scope(unconfirmed=["server/ghost.py"]))


@pytest.mark.parametrize("meta", [None, {}, {"other": 1}, "{not json", {"tr_scope": "text"}])
def test_the_section_is_absent_without_a_stored_verdict(review, meta):
    assert "Actual changed-files manifest" not in review(meta)


def test_a_verdict_stored_as_a_json_string_is_read_like_a_dict(review):
    text = review(json.dumps(scope(file_manifest=manifest(entry("server/a.py")))))

    assert "server/a.py [M] -- reported" in text


def test_a_graph_attempt_verdict_names_its_worktree_and_commit(review):
    text = review(scope(scope_source="graph_attempt", attempt_id="att_review", input_commit="e" * 40,
                        file_manifest=manifest(entry("client/a.ts"))))

    assert "Graph attempt worktree" in text
    assert "scope source: graph_attempt  attempt_id: att_review  input_commit: " + "e" * 40 in text
    assert "client/a.ts [M] -- reported" in text


def test_an_unresolved_attempt_says_the_group_worktree_was_not_measured(review):
    text = review(scope(verdict="warn", codes=["TRV-006"], scope_source="graph_attempt", attempt_id="att_gone",
                        input_commit=None,
                        attempt_error={"code": "graph_worktree_unavailable", "reason": "attempt_not_active"}))

    assert "graph_worktree_unavailable, attempt_not_active" in text
    assert "group worktree was NOT measured" in text
    assert "input_commit: (none)" in text


def test_a_verdict_without_a_scope_source_reads_as_the_group_worktree(review):
    text = review(scope())

    assert "the actual group worktree" in text
    assert "scope source: group  attempt_id: (none)" in text
