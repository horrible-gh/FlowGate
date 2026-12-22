"""The listed differences that no definition shows, and the views, with rows on both servers."""
import json

import pytest
from sqlalchemy import column, delete, insert, literal, select, table

NOW = "2026-01-01T00:00:00Z"
USER = {"user_id": "u", "username": "u", "email": "u@example.test", "password": "x", "created_at": NOW,
        "updated_at": NOW}
PROJECT = {"project_id": "p", "project_name": "p", "created_at": NOW, "updated_at": NOW}
GROUP = {"project_id": "p", "title": "x", "created_at": NOW, "updated_at": NOW}
TOKEN = {"user_id": "u", "issued_at": NOW, "expires_at": NOW}


def add(name, row):
    return insert(table(name, *map(column, row))).values(row)


@pytest.fixture
def fill(connection, attempt):
    def write(*rows):
        assert [attempt(connection, add(name, row), keep=True) for name, row in rows] == ["accepted"] * len(rows)

    return write


@pytest.fixture
def expected_deletion(installed):
    return "foreign key" if installed.kind == "mysql" else "accepted"


def test_one_statement_deletes_a_group_and_its_child(connection, attempt, fill, expected_deletion):
    fill(("projects", PROJECT), ("groups", {**GROUP, "group_id": "a"}),
         ("groups", {**GROUP, "group_id": "b", "parent_id": "a"}))

    assert attempt(connection, delete(table("groups"))) == expected_deletion


def test_one_statement_deletes_a_refresh_token_and_the_one_it_replaced(connection, attempt, fill, expected_deletion):
    fill(("users", USER), ("refresh_tokens", {**TOKEN, "jti": "a"}),
         ("refresh_tokens", {**TOKEN, "jti": "b", "replaced_by": "a"}))

    assert attempt(connection, delete(table("refresh_tokens"))) == expected_deletion
    assert attempt(connection, delete(table("users")).where(column("user_id") == "u")) == expected_deletion


def test_a_user_who_granted_a_role_to_themselves_is_kept_by_both_servers(connection, attempt, fill):
    role = {"role_id": "r", "role_name": "r", "created_at": NOW, "updated_at": NOW}
    fill(("users", USER), ("projects", PROJECT), ("roles", role),
         ("user_project_roles", {"user_id": "u", "project_id": "p", "role_id": "r", "granted_at": NOW,
                                 "granted_by": "u"}))

    assert attempt(connection, delete(table("users")).where(column("user_id") == "u")) == "foreign key"


def test_times_are_compared_in_the_order_of_the_database(installed, connection, attempt, fill):
    fill(("agents", {"agent_id": "a", "name": "a", "location": "local", "created_at": NOW, "updated_at": NOW}))
    credential = {"credential_id": "c", "agent_id": "a", "credential_digest": "0" * 64, "pepper_id": "x"}
    enrollment = {"enrollment_id": "e", "agent_id": "a", "token_digest": "0" * 64, "pepper_id": "x"}
    b_before_a = installed.kind == "mysql" or connection.execute(select(literal("B") < literal("a"))).scalar_one()

    got = [attempt(connection, add("agent_credentials", {**credential, "issued_at": "B", "revoked_at": "a"})),
           attempt(connection, add("agent_enrollments", {**enrollment, "created_at": "B", "expires_at": "a"}))]

    assert got == (["accepted"] * 2 if b_before_a else
                   ["check agent_credentials_check", "check agent_enrollments_check"])


def test_views_count_the_scenarios_of_a_document(connection, fill):
    document = {"project_id": "p", "type_code": "TV", "title": "x", "tv_type": "x", "created_at": NOW,
                "updated_at": NOW}
    meta = {"tv_clear_scope": "scope", "tv_progress": 7, "tv_baseline_doc_id": None}
    results = [("pass", 0), ("pass", 0), ("fail", 0), (None, 0), ("pass", 1)]
    scenario = {"tv_doc_id": "with", "title": "x", "updated_at": NOW}
    fill(("projects", PROJECT),
         ("documents", {**document, "doc_id": "with", "seq": 1, "status": "draft", "meta": json.dumps(meta)}),
         ("documents", {**document, "doc_id": "without", "seq": 2, "status": "closed"}),
         ("documents", {**document, "doc_id": "other", "seq": 3, "status": "draft", "tv_type": None}),
         *[("tv_scenarios", {**scenario, "scenario_idx": number, "result": result, "disabled": disabled})
           for number, (result, disabled) in enumerate(results)])
    names = ["doc_id", "tv_clear_scope", "tv_progress_note", "tv_baseline_doc_id", "tv_re_run_reason", "scenario_total",
             "scenario_active", "scenario_done", "scenario_pass", "scenario_fail"]

    def read(view):
        found = connection.execute(select(*map(column, names)).select_from(table(view)).order_by(column("doc_id")))
        return [tuple(row) for row in found]

    filled = ("with", "scope", "7", None, None, 5, 4, 3, 2, 1)
    empty = ("without", None, None, None, None, 0, 0, 0, 0, 0)
    assert read("v_tv_progress") == [filled, empty]
    assert read("v_tv_open") == [filled]
