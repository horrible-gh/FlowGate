"""``graph_stage_assignments`` (migration 164): which rows the CHECK rules refuse and which they keep.

Cases are ``(builder, overrides, refused)``: ``a`` is a valid instruction-stage row, ``r`` a valid result-review row.
The checks write into one database per file; a row the database accepts is removed again.
"""
import pytest

from testkit import db as testdb
from testkit.seed import migrations_ai_roles as roles
from testkit.seed import migrations_probe as probe

CASES = [
    # role value: provider, kind and name travel together
    ("a", {"role_value_provider_id": "p"}, True),
    ("a", {"role_value_kind": "assigned", "role_value_provider_id": "  "}, True),
    ("a", {"role_value_kind": "assigned"}, True),
    ("a", {"role_value_kind": "not_used", "role_value_provider_id": "p"}, True),
    ("a", {"role_value_kind": "assigned", "role_value_provider_id": "p"}, False),
    ("a", {}, False),
    # intent: kind and execution id travel together
    ("a", {"intent_exec_id": "e"}, True),
    ("a", {"intent_kind": "approval", "intent_exec_id": "e"}, True),
    ("a", {"intent_kind": "execution"}, True),
    ("a", {"intent_kind": "execution", "intent_exec_id": " "}, True),
    ("a", {"intent_kind": "execution", "intent_exec_id": "e"}, False),
    ("a", {"intent_kind": "approval"}, False),
    # author of a review
    ("r", {"author": None, "author_provider_id": "p"}, True),
    ("r", {"author": "person", "author_provider_id": "p"}, True),
    ("r", {"author": "unknown", "author_provider_id": "p"}, True),
    ("r", {"author": "ai", "author_provider_id": "p"}, False),
    # stage, role, actor and provider
    ("a", {"seq": 1}, True),
    ("r", {"seq": 0}, True),
    ("a", {"role": "execution"}, True),
    ("a", {"provider_id": None}, True),
    ("a", {"actor": "person"}, True),
    ("a", {"actor": "person", "provider_id": None}, False),
    ("a", {"actor": "wait_unavailable", "cause": "provider_deleted"}, False),
    ("a", {"actor": "wait_unavailable", "provider_id": None, "cause": "x"}, True),
    ("a", {"actor": "wait_unavailable"}, True),
    ("r", {"actor": "person", "provider_id": None, "review_rounds": None}, True),
    ("a", {"actor": "no_review", "provider_id": None}, True),
    ("r", {"actor": "no_review", "provider_id": None, "review_rounds": None}, False),
    # planned document types, reuse and review rounds
    ("a", {"plan_instruction_type": "T"}, True),
    ("a", {"plan_result_type": "TR"}, False),
    ("r", {"plan_result_type": "TR"}, True),
    ("r", {"reused_doc_id": "d"}, True),
    ("r", {"review_rounds": None}, True),
    ("r", {"review_rounds": 0}, True),
    ("r", {"review_rounds": -1}, False),
    ("a", {"review_rounds": 1}, True),
    ("a", {"rework_provider_id": "p"}, True),
    # review basis, state, failure cause and verdict
    ("r", {"basis_revision_no": None}, True),
    ("r", {"basis_rejection_count": -1}, True),
    ("a", {"stage_state": "failed"}, True),
    ("a", {"stage_state": "failed", "fail_cause": "start_refused:x"}, False),
    ("a", {"fail_cause": "x"}, True),
    ("a", {"verdict": "passed"}, True),
    ("r", {"verdict": "passed"}, False),
]


@pytest.fixture(scope="module")
def role_db(latest_sqlite_file, tmp_path_factory):
    with probe.latest_scratch(testdb.db_kind(), tmp_path_factory.mktemp("stage-checks"), latest_sqlite_file) as scratch:
        roles.seed_project(scratch)
        roles.add_parents(scratch, group="g1", run="r1", attempt="a1", user="u1")
        yield scratch


@pytest.mark.parametrize(("kind", "over", "refused"), CASES, ids=[roles.case_id(*case) for case in CASES])
def test_stage_assignment_is_refused_or_kept_by_its_checks(role_db, kind, over, refused):
    row = roles.STAGE_BUILDERS[kind](**over)

    assert roles.refuses(role_db, "graph_stage_assignments", row) is refused
