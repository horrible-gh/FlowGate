"""The rules behind a continuous run, as ``decision/service`` states them: the instruction mode, the selection of N/T steps the server
may write itself, the per-step review count and reviewer maps, the reviewer check and the report steps added to a bare sequence."""
import pytest

from flowgate.flow.workflow.decision import service
from testkit import seed
from testkit.seed import flow_workflow


def finish(client, flow, admin_user, type_code, item_seq):
    step = flow_workflow.filed_document(flow, admin_user, type_code=type_code, doc_review_status="approved")
    recovered = client.post(f"/api/v1/documents/{step['doc_id']}/workflow/recover", json={"item_seq": item_seq})
    assert recovered.status_code == 200, recovered.text


def types(items):
    return [item["type"] for item in items]


# ── the mode ──

@pytest.mark.parametrize("given,read,folded", [
    ("auto_approved", "auto_approved", False), ("ai_direct", "ai_direct", False),
    (None, "auto_approved", True), ("", "auto_approved", True), ("weird", "auto_approved", True)])
def test_the_instruction_mode_is_kept_when_known_and_read_as_auto_approved_otherwise(given, read, folded):
    assert service.normalize_continuation_instruction_mode(given) == read
    assert service.instruction_mode_fallback_applied(given) is folded


# ── the selection of steps the server may write ──

def test_a_selection_is_made_unique_and_ascending_and_none_means_empty():
    assert service.normalize_continuation_auto_approve_item_seqs(None) == []
    assert service.normalize_continuation_auto_approve_item_seqs([]) == []
    assert service.normalize_continuation_auto_approve_item_seqs([7, 3, 3, 1]) == [1, 3, 7]


@pytest.mark.parametrize("bad", [[0], [-1], ["3"], [True], [1.5], [3, None]])
def test_a_selection_of_anything_but_positive_whole_numbers_is_refused(bad):
    with pytest.raises(ValueError, match="invalid_auto_approve_item_seq_type"):
        service.normalize_continuation_auto_approve_item_seqs(bad)


@pytest.mark.parametrize("head,item_seq,mode,selected,source,expected", [
    ("T", 3, "auto_approved", None, None, True), ("N", 1, "auto_approved", None, None, True),
    ("t", 3, "auto_approved", None, None, True),
    ("T", 3, "ai_direct", [3], None, True), ("T", 1, "ai_direct", [3], None, False), ("T", 3, "ai_direct", None, None, False),
    ("T", 3, None, None, None, True), ("T", 3, "weird", [9], None, True),
    ("TS", 3, "ai_direct", [3], None, False), ("TS", 3, "auto_approved", None, None, False),
    ("TR", 4, "auto_approved", None, None, False), ("NR", 2, "ai_direct", [2], None, False),
    ("T", 3, "auto_approved", None, "flowgate.v.0001.0004-WP", True),
    ("T", 3, "ai_direct", [3], "flowgate.v.0001.0004-WP", False)])
def test_a_step_is_handled_by_the_server_only_when_it_is_an_n_or_t_the_mode_or_the_selection_gives_it_to_the_server(
        head, item_seq, mode, selected, source, expected):
    assert service.is_auto_handled_step(head_type=head, item_seq=item_seq, instruction_mode=mode,
                                        auto_approve_item_seqs=selected, source_doc_id=source) is expected


def test_an_empty_selection_is_never_checked_against_a_sequence(unknown_doc_id):
    service.validate_continuation_auto_approve_item_seqs([], unknown_doc_id, 6)


def test_a_step_finished_since_the_selection_was_made_does_not_invalidate_the_rest_of_a_run(
        client, flow, admin_user, decided):
    finish(client, flow, admin_user, "T", 1)

    service.validate_continuation_auto_approve_item_seqs([1], decided["doc_id"], 2, reject_already_done=False)
    with pytest.raises(ValueError, match="already_done_auto_approve_item_seq:1"):
        service.validate_continuation_auto_approve_item_seqs([1], decided["doc_id"], 2)


# ── the per-step review maps ──

def test_the_review_count_map_unifies_its_keys_and_keeps_an_explicit_zero(store):
    assert service.normalize_continuation_review_count_overrides({"3": 1, 4: 0, " 5 ": -1}) == {"3": 1, "4": 0, "5": -1}
    assert service.normalize_continuation_review_count_overrides(None) is None
    assert service.normalize_continuation_review_count_overrides({}) is None


@pytest.mark.parametrize("raw,reason", [
    ([1], "invalid_review_count_map"), ({"TR#1": 1}, "invalid_review_item_seq_key"), ({0: 1}, "invalid_review_item_seq_key"),
    ({True: 1}, "invalid_review_item_seq_key"), ({"3": True}, "invalid_review_count_value"),
    ({"3": 99}, "invalid_review_count_value"), ({"3": "1"}, "invalid_review_count_value"), ({"3": 1.5}, "invalid_review_count_value")])
def test_a_review_count_map_that_is_not_keyed_by_item_seq_or_holds_a_count_out_of_the_choices_is_refused(store, raw, reason):
    with pytest.raises(ValueError, match=reason):
        service.normalize_continuation_review_count_overrides(raw)


def test_the_reviewer_map_is_trimmed_and_the_run_default_key_is_accepted_only_when_allowed():
    assert service.normalize_continuation_reviewer_overrides({"3": " aip_1 ", 4: "aip_2"}) == {"3": "aip_1", "4": "aip_2"}
    assert service.normalize_continuation_reviewer_overrides({"*": "aip_9"}, allow_default=True) == {"*": "aip_9"}
    assert service.normalize_continuation_reviewer_overrides(None) is None and \
        service.normalize_continuation_reviewer_overrides({}) is None
    with pytest.raises(ValueError, match="invalid_review_item_seq_key"):
        service.normalize_continuation_reviewer_overrides({"*": "aip_9"})


@pytest.mark.parametrize("raw,reason", [(["aip"], "invalid_reviewer_map"), ({"3": ""}, "invalid_reviewer_provider_id"),
                                        ({"3": "   "}, "invalid_reviewer_provider_id"),
                                        ({"3": True}, "invalid_reviewer_provider_id"), ({"3": 7}, "invalid_reviewer_provider_id")])
def test_a_reviewer_map_that_is_not_an_object_or_names_no_reviewer_is_refused(raw, reason):
    with pytest.raises(ValueError, match=reason):
        service.normalize_continuation_reviewer_overrides(raw)


def test_a_reviewer_the_project_does_not_have_is_named_and_a_registered_one_is_not(client, project):
    registered = seed.providers.register_provider(name="Reviewer AI")

    missing = service.unavailable_reviewer_provider_ids(
        project["project_id"], {"1": registered["id"], "2": "aip_gone", "3": "aip_gone", "4": "aip_lost"})

    assert missing == ["aip_gone", "aip_lost"]
    assert service.unavailable_reviewer_provider_ids(project["project_id"], {"1": registered["id"]}) == []
    assert service.unavailable_reviewer_provider_ids(project["project_id"], None) == []


def test_only_a_step_with_output_to_review_can_be_given_a_review_count(client, flow, admin_user, decided):
    doc = decided["doc_id"]

    service.validate_continuation_review_item_seqs({"1": 1, "2": 2}, doc, 2, instruction_mode="ai_direct")
    for overrides, reason in (({"1": 1}, "ineligible_review_item_seq:1"), ({"9": 1}, "ineligible_review_item_seq:9")):
        with pytest.raises(ValueError, match=reason):
            service.validate_continuation_review_item_seqs(overrides, doc, 2, instruction_mode="auto_approved")
    with pytest.raises(ValueError, match="ineligible_review_item_seq:1"):
        service.validate_continuation_review_item_seqs({"1": 1}, doc, 2, instruction_mode="ai_direct",
                                                       auto_approve_item_seqs=[1])
    with pytest.raises(ValueError, match="out_of_range_review_item_seq:2"):
        service.validate_continuation_review_item_seqs({"2": 1}, doc, 1, instruction_mode="ai_direct")


def test_a_step_that_is_finished_cannot_be_given_a_review_count_unless_the_run_is_already_going(
        client, flow, admin_user, decided):
    finish(client, flow, admin_user, "T", 1)

    with pytest.raises(ValueError, match="already_done_review_item_seq:1"):
        service.validate_continuation_review_item_seqs({"1": 1}, decided["doc_id"], 2, instruction_mode="ai_direct")
    service.validate_continuation_review_item_seqs({"1": 1}, decided["doc_id"], 2, instruction_mode="ai_direct",
                                                   reject_already_done=False)


def test_the_test_report_the_server_assembles_has_no_output_to_review(client, root):
    assert flow_workflow.decide(client, root, ("TS",)).status_code == 201

    with pytest.raises(ValueError, match="ineligible_review_item_seq:2"):
        service.validate_continuation_review_item_seqs({"2": 1}, root["doc_id"], 2, instruction_mode="ai_direct")
    service.validate_continuation_review_item_seqs({"1": 1}, root["doc_id"], 2, instruction_mode="ai_direct")


# ── the report steps added to a bare sequence ──

def test_a_bare_sequence_gets_the_report_after_every_instruction_and_its_ids_are_renumbered():
    out = service.expand_steps_with_reports([
        {"id": 1, "type": "N", "label": "Look"}, {"id": 2, "type": "T", "label": "Build"}, {"id": 3, "type": "TS", "label": "Cases"}])

    assert types(out) == ["N", "NR", "T", "TR", "TS", "TSR"] and [item["id"] for item in out] == [1, 2, 3, 4, 5, 6]


def test_a_sequence_that_already_has_its_reports_is_left_as_it_is():
    given = [{"id": 1, "type": "N", "label": "a"}, {"id": 2, "type": "NR", "label": "b"},
             {"id": 3, "type": "T", "label": "c"}, {"id": 4, "type": "TR", "label": "d"}]

    assert types(service.expand_steps_with_reports(given)) == ["N", "NR", "T", "TR"]
    assert types(service.expand_steps_with_reports(service.expand_steps_with_reports(given))) == ["N", "NR", "T", "TR"]


def test_steps_that_are_not_instructions_get_no_report_and_a_lowercase_type_is_still_recognised():
    out = service.expand_steps_with_reports([{"id": 1, "type": t, "label": t} for t in ("DS", "D", "M", "V")])

    assert types(out) == ["DS", "D", "M", "V"]
    assert types(service.expand_steps_with_reports([{"id": 1, "type": "n", "label": "x"}])) == ["n", "NR"]


def test_an_added_report_takes_the_handoff_of_its_instruction_but_the_test_report_takes_only_the_source():
    plan = "flowgate.v.0001.0004-WP"
    out = service.expand_steps_with_reports([
        {"id": 1, "type": "T", "label": "Build", "note": "Mind the edge", "source_doc_id": plan, "source_revision_no": 2,
         "provider_id": "aip_1", "provider_display_name": "One", "review_count": 2, "reviewer_provider_id": "aip_2"},
        {"id": 2, "type": "TS", "label": "Cases", "note": "Cover it", "source_doc_id": plan, "source_revision_no": 2,
         "provider_id": "aip_1", "provider_display_name": "One", "review_count": 2, "reviewer_provider_id": "aip_2"}])

    report, test_report = out[1], out[3]
    assert (report["note"], report["provider_id"], report["review_count"], report["reviewer_provider_id"]) == (
        "Mind the edge", "aip_1", 2, "aip_2")
    assert (report["source_doc_id"], report["source_revision_no"]) == (plan, 2)
    assert (test_report["note"], test_report["provider_id"], test_report["review_count"],
            test_report["reviewer_provider_id"]) == ("", None, 0, None)
    assert (test_report["source_doc_id"], test_report["source_revision_no"]) == (plan, 2)
