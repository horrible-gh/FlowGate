"""The four register axes of ``flowgate.ai.source.register_binding``: comparison, records and run ledger."""
import json
import logging

import pytest

from flowgate.ai.source import register_binding as binding
from flowgate.workspace.document.repository import register_context_failures as failures
from testkit import seed

PROJECT, GROUP, DOC = "flowgate", "flowgate.default.0492", "flowgate.default.0492.0008-TR"
OTHER_GROUP, OTHER_DOC = "flowgate.default.0001", "flowgate.default.0492.0009-TR"
LOGGER = "flowgate.ai.source.register_binding"


def token(scope="new", *, project=PROJECT, group=GROUP, doc=DOC, **extra) -> dict:
    return {"token_id": "tok-1", "project": project, "group_id": group, "doc_ref": doc,
            "action_scope": scope, **extra}


def record(axes=("action",), *, boundary="inbox", correlation_id="corr-1", token_id="tok-1", **extra) -> dict:
    return binding.failure_record(
        boundary=boundary, axes=list(axes),
        run_context=binding.canonical_context("new", PROJECT, GROUP, DOC),
        token_context=binding.canonical_context("edit", PROJECT, GROUP, DOC),
        correlation_id=correlation_id, token_id=token_id, **extra)


def test_canonical_context_folds_only_the_action_case_and_trims_every_axis():
    context = binding.canonical_context(" EDIT ", " Flowgate ", " Group.A ", " Doc.1 ")
    assert context == {"action": "edit", "project": "Flowgate", "group": "Group.A", "doc": "Doc.1"}


def test_blank_axes_are_unresolved_and_never_equal_to_anything():
    first = binding.canonical_context("new", None, "", "  ")
    second = binding.canonical_context("new", None, "", "  ")
    assert binding.compare_axes(first, second) == ["project", "group", "doc"]
    assert binding.compare_axes(first, binding.canonical_context("new", PROJECT, GROUP, DOC)) == ["project", "group", "doc"]


def test_compare_axes_names_the_axes_in_the_fixed_order_whatever_the_dict_order():
    expected = binding.canonical_context("new", PROJECT, GROUP, DOC)
    actual = {"doc": "x", "group": "x", "project": "x", "action": "x"}
    assert binding.compare_axes(expected, actual) == ["action", "project", "group", "doc"]
    assert binding.compare_axes(expected, dict(expected)) == []


AXIS_CASES = [
    ({"scope": "edit"}, ["action"]),
    ({"project": "other"}, ["project"]),
    ({"group": OTHER_GROUP}, ["group"]),
    ({"doc": OTHER_DOC}, ["doc"]),
    ({"scope": "edit", "project": "other"}, ["action", "project"]),
    ({"project": "other", "group": OTHER_GROUP}, ["project", "group"]),
    ({"group": OTHER_GROUP, "doc": OTHER_DOC}, ["group", "doc"]),
    ({"scope": "edit", "project": "other", "group": OTHER_GROUP, "doc": OTHER_DOC},
     ["action", "project", "group", "doc"]),
]


@pytest.mark.parametrize("overrides, axes", AXIS_CASES)
def test_inbox_check_names_every_mismatching_axis_in_fixed_order(overrides, axes):
    found, expected, actual, relaxed, group_db, _resolved = binding.inbox_mismatches(
        action_handler="new", project=PROJECT, group=GROUP, doc=DOC, token_rec=token(**overrides))
    assert found == axes
    assert relaxed is False
    assert group_db == overrides.get("group", GROUP)
    assert expected["doc"] == DOC and actual["doc"] == overrides.get("doc", DOC)


def test_matching_context_has_no_mismatch():
    found, _expected, _actual, relaxed, _group_db, _resolved = binding.inbox_mismatches(
        action_handler="new", project=PROJECT, group=GROUP, doc=DOC, token_rec=token())
    assert found == [] and relaxed is False


@pytest.mark.parametrize("handler, kind, api_flag, over, axes, relaxed", [
    # a human legacy review token with an empty doc_ref: the doc axis is waived
    ("review", binding.TOKEN_KIND_HUMAN_LEGACY, False, {"doc": ""}, [], True),
    # the same token without a group column: the group could only have come from the missing doc_ref
    ("review", binding.TOKEN_KIND_HUMAN_LEGACY, False, {"doc": "", "group": None}, [], True),
    # a group the token does name is still judged
    ("review", binding.TOKEN_KIND_HUMAN_LEGACY, False, {"doc": "", "group": OTHER_GROUP}, ["group"], True),
    # a provider-run token must match its document exactly
    ("review", binding.TOKEN_KIND_API_RUN, False, {"doc": ""}, ["doc"], False),
    ("review", binding.TOKEN_KIND_HUMAN_LEGACY, True, {"doc": ""}, ["doc"], False),
    # only reviews are waived
    ("new", binding.TOKEN_KIND_HUMAN_LEGACY, False, {"doc": ""}, ["doc"], False),
    ("review", None, False, {"doc": ""}, ["doc"], False),
    # a doc_ref the token does carry is never waived
    ("review", binding.TOKEN_KIND_HUMAN_LEGACY, False, {"doc": OTHER_DOC}, ["doc"], False),
])
def test_empty_doc_ref_is_waived_only_for_a_human_legacy_review_token(handler, kind, api_flag, over, axes, relaxed):
    found, _expected, actual, was_relaxed, _group_db, _resolved = binding.inbox_mismatches(
        action_handler=handler, project=PROJECT, group=GROUP, doc=DOC, token_rec=token(handler, **over),
        token_kind=kind, api_run_bound=api_flag)
    assert found == axes
    assert was_relaxed is relaxed
    # the waiver removes the axis from the verdict only; nothing is written into the token side
    assert actual["doc"] != DOC


@pytest.mark.parametrize("rec, kind", [
    ({"ai_run_id": "aiv_test_000001"}, binding.TOKEN_KIND_API_RUN),
    ({"provider_id": "prov-1"}, binding.TOKEN_KIND_API_RUN),
    ({"ai_run_id": "aiv_test_000001", "provider_id": "prov-1"}, binding.TOKEN_KIND_API_RUN),
    ({}, binding.TOKEN_KIND_HUMAN_LEGACY),
    ({"ai_run_id": None, "provider_id": None}, binding.TOKEN_KIND_HUMAN_LEGACY),
    ({"ai_run_id": "  ", "provider_id": ""}, binding.TOKEN_KIND_HUMAN_LEGACY),
])
def test_token_kind_comes_from_the_run_and_provider_columns(rec, kind):
    assert binding.token_kind(token("review", **rec)) == kind


def test_token_group_column_is_authoritative():
    context, group_db, resolved = binding.token_axes(token("Edit"))
    assert context == {"action": "edit", "project": PROJECT, "group": GROUP, "doc": DOC}
    assert group_db == GROUP and resolved == GROUP


def test_legacy_token_group_is_completed_from_the_database_group_of_its_doc(admin_user):
    flow = seed.flows.create_flow(seed.projects.create_project(admin_user))
    doc = seed.documents.create_document(flow, admin_user, type_code="R")
    context, group_db, resolved = binding.token_axes(token("new", group=None, doc=doc["doc_id"]))
    assert group_db is None
    assert resolved == flow["group_id"] and context["group"] == flow["group_id"]


def test_legacy_token_with_an_unresolvable_doc_fails_closed_on_the_group_axis(store):
    ghost = f"{GROUP}.9999-R"
    context, group_db, resolved = binding.token_axes(token("new", group=None, doc=ghost))
    assert group_db is None and resolved is None
    assert binding.compare_axes(binding.canonical_context("new", PROJECT, GROUP, ghost), context) == ["group"]


def test_group_of_doc_is_the_database_group_and_none_for_anything_unknown(admin_user):
    flow = seed.flows.create_flow(seed.projects.create_project(admin_user))
    doc = seed.documents.create_document(flow, admin_user, type_code="R")
    assert binding.group_of_doc(doc["doc_id"]) == flow["group_id"]
    for unknown in (f"{flow['group_id']}.9999-R", None, "", "   "):
        assert binding.group_of_doc(unknown) is None


def test_failure_record_carries_the_eight_top_level_keys_and_the_axis_telemetry():
    rec = record(["action", "doc"], run_id="aiv_test_000001", ai_run_id="aiv_test_000001",
                 action_scope_request="new", prev_doc_id_request=DOC, turn=2)
    assert {key: rec[key] for key in ("status", "code", "reason", "turn", "boundary", "axis", "axes",
                                      "correlation_id")} == {
        "status": 403, "code": "forbidden", "reason": "context_binding_mismatch", "turn": 2,
        "boundary": "inbox", "axis": "action", "axes": ["action", "doc"], "correlation_id": "corr-1"}
    telemetry = rec["telemetry"]
    assert telemetry["axis_first_mismatch"] == "action" and telemetry["axes_all_mismatches"] == ["action", "doc"]
    assert telemetry["action_scope_run"] == "new" and telemetry["action_scope_token"] == "edit"
    assert telemetry["project_token"] == PROJECT and telemetry["doc_ref_run"] == DOC
    assert telemetry["binding_relaxed"] is False and telemetry["relaxed_axis"] is None


def test_failure_record_reads_an_unresolved_axis_back_as_none_and_keeps_no_raw_token_id():
    rec = binding.failure_record(
        boundary="register_dispatch", axes=["project"],
        run_context=binding.canonical_context("new", PROJECT, GROUP, DOC),
        token_context=binding.canonical_context("new", None, GROUP, DOC),
        correlation_id="corr-2", token_id="tok-secret")
    telemetry = rec["telemetry"]
    assert telemetry["project_run"] == PROJECT and telemetry["project_token"] is None
    assert telemetry["token_id_hash"] and "tok-secret" not in json.dumps(rec)
    assert len(telemetry["expected_fingerprint"]) == 64 and telemetry["expected_fingerprint"] != telemetry["actual_fingerprint"]


def test_relaxed_failure_record_names_the_doc_axis():
    telemetry = record(["group"], binding_relaxed=True)["telemetry"]
    assert telemetry["binding_relaxed"] is True and telemetry["relaxed_axis"] == "doc"


def test_token_id_hash_and_fingerprint_hide_their_input_and_are_stable():
    hashed = binding.token_id_hash("tok-secret")
    assert hashed == binding.token_id_hash("tok-secret") and hashed != binding.token_id_hash("tok-other")
    assert "tok-secret" not in hashed and len(hashed) == 32
    assert binding.token_id_hash(None) is None and binding.token_id_hash("  ") is None
    context = binding.canonical_context("new", PROJECT, GROUP, DOC)
    assert binding.fingerprint(context) == binding.fingerprint(dict(context))
    assert binding.fingerprint(context) != binding.fingerprint(binding.canonical_context("new", PROJECT, GROUP, OTHER_DOC))
    assert DOC not in binding.fingerprint(context)


def test_forbidden_details_name_the_axes_and_nothing_else_about_the_two_sides():
    rec = record(["group", "doc"], token_id="tok-secret", correlation_id="corr-9")
    details = binding.forbidden_details(rec)
    assert details == {"code": "forbidden", "message": binding.BINDING_MESSAGE, "details": {
        "reason": "context_binding_mismatch", "axis": "group", "axes": ["group", "doc"],
        "boundary": "inbox", "correlation_id": "corr-9"}}
    assert "tok-secret" not in json.dumps(details) and DOC not in json.dumps(details)


def test_permission_denial_shares_the_code_but_never_carries_an_axis():
    error = binding.permission_denied_error("Insufficient permissions for this operation")
    assert error == {"code": "forbidden", "message": "Insufficient permissions for this operation",
                     "details": {"reason": "permission_denied"}}


def test_logged_failure_carries_ids_and_hashes_only(caplog):
    rec = record(["action"], run_id="aiv_test_000001", token_id="tok-secret", correlation_id="corr-log")
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        binding.log_failure(rec)
    line = next(r.getMessage() for r in caplog.records if "inbox_context_binding_rejected" in r.getMessage())
    logged = json.loads(line.split(" ", 1)[1])
    assert logged["axis"] == "action" and logged["correlation_id"] == "corr-log" and logged["run_id"] == "aiv_test_000001"
    assert logged["token_id_hash"] == binding.token_id_hash("tok-secret")
    assert "tok-secret" not in line and DOC not in line and GROUP not in line


def test_logged_relaxation_names_the_waived_and_the_unjudged_axes(caplog):
    with caplog.at_level(logging.INFO, logger=LOGGER):
        binding.log_relaxation(correlation_id="corr-r", token_id="tok-secret", action_handler="review",
                               unjudged_axes=["group"])
    line = next(r.getMessage() for r in caplog.records if "inbox_context_binding_relaxed" in r.getMessage())
    logged = json.loads(line.split(" ", 1)[1])
    assert logged["relaxed_axis"] == "doc" and logged["unjudged_axes"] == ["group"] and logged["binding_relaxed"] is True
    assert logged["action_handler"] == "review" and logged["token_id_hash"] == binding.token_id_hash("tok-secret")
    assert "tok-secret" not in line


def test_failure_of_a_run_that_is_not_live_only_reaches_the_log(caplog):
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        binding.record_for_run("aiv_not_live_000001", record(["action"]))
        binding.record_for_run(None, record(["action"], correlation_id="corr-2"))
    assert sum("inbox_context_binding_rejected" in r.getMessage() for r in caplog.records) == 2


@pytest.mark.parametrize("element", [None, "text", {"status": 409, "reason": "dup_body"},
                                     {"telemetry": "x"}, {"telemetry": {"correlation_id": "  "}}])
def test_ordinary_registration_errors_are_not_binding_failures(element):
    assert binding.failure_key(element) is None


def test_failure_key_is_the_correlation_id_and_boundary_pair():
    assert binding.failure_key(record(boundary="inbox", correlation_id="c1")) == ("c1", "inbox")


def test_carried_failures_are_kept_once_and_joined_with_the_current_attempt_oldest_first():
    first, second = record(correlation_id="c1", boundary="register_dispatch"), record(correlation_id="c2")
    run = {"register_errors": [first, {"status": 409, "reason": "dup_body"}, second]}
    assert binding.carry_failures(run) == 2
    assert binding.carry_failures(run) == 0
    # the attempt resets register_errors; a new attempt then fails again, and one record repeats
    third = record(correlation_id="c3")
    run["register_errors"] = [second, third]
    assert binding.carry_failures(run) == 1
    run["register_errors"] = [third, record(correlation_id="c2", boundary="register_dispatch")]
    assert [item["correlation_id"] for item in binding.run_failures(run)] == ["c1", "c2", "c3", "c2"]
    assert [item["boundary"] for item in binding.run_failures(run)][-1] == "register_dispatch"


def test_run_failures_of_a_run_without_failures_is_empty():
    assert binding.run_failures({}) == [] and binding.carry_failures({}) == 0


def test_failure_records_become_storable_rows_and_unclassified_errors_are_left_out():
    rows = failures.rows_from_run_errors(
        "aiv_test_000001",
        [{"status": 409, "reason": "dup_body", "turn": 1}, record(["action"], run_id="aiv_test_000001", turn=2),
         record(["group"], correlation_id="corr-relaxed", binding_relaxed=True)],
        recorded_at="2026-09-01T00:00:00+09:00",
        fallback={"project_id": PROJECT, "group_id": GROUP, "doc_ref": DOC},
    )
    assert [row["axis_first_mismatch"] for row in rows] == ["action", "group"] and rows[0]["turn"] == 2
    for row in rows:
        assert failures.bind_row(row)
