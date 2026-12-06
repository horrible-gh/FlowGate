"""Public functions of the work plan service (``flowgate.flow.workplan.plan.service``): expansion, validation verdicts,
canonical serialization, totals, assignment counts and loading a stored plan."""
import copy
import json

import pytest

COUNTS = {"DS": 1, "D": 2, "P": 1, "L": 1, "DB": 0, "N": 1, "T": 3, "TS": 1}
CANDIDATES = [
    {"provider_id": "aip_opus", "display_name": "Claude Opus", "group_label": "Claude · CLI"},
    {"provider_id": "aip_sonnet", "display_name": "Claude Sonnet", "group_label": "Claude · CLI"},
]


def make_body(project, counts=None):
    from flowgate.flow.workplan.plan import service as wp

    counts = counts or COUNTS
    return wp.initial_body(list(counts), CANDIDATES, project["project_id"], quantities=counts)


def verdict(project, body):
    """The codes of the first failing layer of ``validate``."""
    from flowgate.flow.workplan.plan import service as wp

    with pytest.raises(wp.WorkPlanValidationError) as raised:
        wp.validate(body, project_id=project["project_id"])
    return [e["code"] for e in wp.render_errors(raised.value.errors, "ko")]


def step_of(body, key):
    return next(s for s in body["steps"] if s["key"] == key)


# ── expansion and totals ──

def test_expansion_follows_the_designed_order_and_skips_a_count_of_zero(project):
    body = make_body(project)

    assert [s["key"] for s in body["steps"]] == [
        "DS#1", "D#1", "D#2", "P#1", "L#1", "N#1", "NR#1", "T#1", "TR#1", "T#2", "TR#2", "T#3", "TR#3", "TS#1", "TSR#1"]
    assert body["quantities"]["DB"]["count"] == 0


def test_set_steps_are_paired_and_the_server_assembled_report_is_locked(project):
    body = make_body(project)

    assert (step_of(body, "T#2")["pair_key"], step_of(body, "T#2")["pair_role"]) == ("TR#2", "instruction")
    assert (step_of(body, "TR#2")["pair_key"], step_of(body, "TR#2")["pair_role"]) == ("T#2", "result")
    assert (step_of(body, "DS#1")["pair_key"], step_of(body, "DS#1")["pair_role"]) == (None, "single")
    tsr = step_of(body, "TSR#1")
    assert (tsr["locked"], tsr["locked_reason"], tsr["origin"]) == (True, "server_assembled", "system")
    assert step_of(body, "TS#1")["locked"] is False


def test_totals_count_sheets_sets_and_steps(project):
    from flowgate.flow.workplan.plan import service as wp

    assert wp.totals(make_body(project)) == {"design_sheets": 5, "work_sets": 5, "steps": 15}


# ── canonical form ──

def test_canonical_dump_is_stable_and_ends_with_one_newline(project):
    from flowgate.flow.workplan.plan import service as wp

    text = wp.dumps(wp.validate(make_body(project), project_id=project["project_id"]))

    assert text.endswith("}\n") and not text.endswith("}\n\n")
    parsed = json.loads(text)
    assert list(parsed) == ["wp_version", "binding", "counted_types", "quantities", "provider_candidates", "defaults", "steps"]
    assert list(parsed["steps"][0]) == [f for f in wp.STEP_FIELD_ORDER if f != "instruction_mode"]
    assert all("instruction_mode" not in step for step in parsed["steps"])
    assert '\n  "binding": "advisory"' in text
    assert wp.dumps(wp.validate(json.loads(text), project_id=project["project_id"])) == text


def test_future_x_fields_are_kept_and_misspelled_fields_are_refused(project):
    from flowgate.flow.workplan.plan import service as wp

    body = make_body(project)
    body["x_experiment"] = {"a": 1}
    body["steps"][0]["x_hint"] = "keep me"
    saved = wp.validate(body, project_id=project["project_id"])
    typo = make_body(project)
    typo["steps"][0]["provider_ids"] = ["aip_opus"]

    assert saved["x_experiment"] == {"a": 1} and saved["steps"][0]["x_hint"] == "keep me"
    assert verdict(project, typo) == ["unknown_field"]


# ── validation verdicts ──

def test_body_that_is_not_an_object_or_has_no_version_cannot_be_read(project):
    no_version = make_body(project)
    del no_version["wp_version"]

    assert verdict(project, ["not", "an", "object"]) == ["json_parse_failed"]
    assert verdict(project, no_version) == ["wp_version_invalid"]


def test_a_version_newer_than_the_server_knows_is_refused(project):
    body = make_body(project)
    body["wp_version"] = 99

    assert verdict(project, body) == ["wp_version_unsupported"]


def test_binding_other_than_advisory_is_refused(project):
    body = make_body(project)
    body["binding"] = "mandatory"

    assert "binding_not_allowed" in verdict(project, body)


def test_locked_step_refuses_a_provider_a_note_and_a_human_origin(project):
    from flowgate.flow.workplan.plan import service as wp

    body = make_body(project)
    tsr = step_of(body, "TSR#1")
    tsr.update(provider_id="aip_opus", provider_display_name="Claude Opus", note="Summary", origin="human")

    codes = verdict(project, body)
    with pytest.raises(wp.WorkPlanValidationError) as raised:
        wp.validate(body, project_id=project["project_id"])

    assert {"provider_not_allowed", "note_not_allowed", "origin_not_allowed"} <= set(codes)
    assert {e["key"] for e in wp.render_errors(raised.value.errors, "ko")} == {"TSR#1"}


def test_provider_outside_the_candidates_is_refused(project):
    body = make_body(project)
    body["steps"][1]["provider_id"] = "aip_gemini"

    assert "provider_not_candidate" in verdict(project, body)


def test_duplicate_key_is_reported_alone(project):
    body = make_body(project)
    body["steps"].append(dict(body["steps"][1]))

    assert verdict(project, body) == ["duplicate_key"]


@pytest.mark.parametrize("count,expected", [(21, "count_out_of_range"), (-1, "count_out_of_range"),
                                            ("2", "count_not_integer"), (2.0, "count_not_integer")])
def test_count_outside_the_boundaries_is_refused(project, count, expected):
    body = make_body(project, {"D": 1})
    body["quantities"]["D"]["count"] = count

    assert verdict(project, body) == [expected]


@pytest.mark.parametrize("count", [0, 20])
def test_count_at_the_boundaries_is_accepted(project, count):
    from flowgate.flow.workplan.plan import service as wp

    body = make_body(project, {"D": 1})
    body["quantities"]["D"]["count"] = count
    body["steps"] = wp.expand_steps(["D"], body["quantities"], project["project_id"])

    assert len(wp.validate(body, project_id=project["project_id"])["steps"]) == count


def test_note_is_limited_in_length_and_may_not_hold_a_line_break(project):
    from flowgate.flow.workplan.plan import service as wp

    body = make_body(project, {"D": 1})
    body["steps"][0]["note"] = "가" * wp.NOTE_MAX_CHARS
    wp.validate(copy.deepcopy(body), project_id=project["project_id"])
    long_note = copy.deepcopy(body)
    long_note["steps"][0]["note"] = "가" * (wp.NOTE_MAX_CHARS + 1)
    broken = copy.deepcopy(body)
    broken["steps"][0]["note"] = "가\n나"

    assert verdict(project, long_note) == ["note_too_long"]
    assert verdict(project, broken) == ["note_has_control_char"]


# ── assignment counts ──

def test_assignment_summary_counts_the_steps_of_each_provider_under_its_current_name(project):
    from flowgate.flow.workplan.plan import service as wp

    body = make_body(project)
    step_of(body, "N#1")["provider_id"] = "aip_sonnet"
    step_of(body, "T#1")["provider_id"] = "aip_opus"
    step_of(body, "T#2")["provider_id"] = "aip_opus"

    summary = wp.assignment_summary(body, [{"id": "aip_opus", "name": "Opus renamed"}])

    assert summary == [{"provider_id": "aip_sonnet", "display_name": "Claude Sonnet", "step_count": 1},
                       {"provider_id": "aip_opus", "display_name": "Opus renamed", "step_count": 2}]


def test_unassigned_step_count_leaves_out_the_locked_steps(project):
    from flowgate.flow.workplan.plan import service as wp

    body = make_body(project)
    before = wp.unassigned_step_count(body)
    step_of(body, "T#1")["provider_id"] = "aip_opus"

    assert (before, wp.unassigned_step_count(body)) == (14, 13)


# ── loading a stored plan ──

def test_load_body_returns_the_stored_plan_and_refuses_text_that_is_not_one(plan):
    from flowgate.flow.workplan.plan import service as wp
    from flowgate.workspace.document.repository import documents

    path = wp.plan_path_for_doc(documents.get_by_id(plan["doc_id"]))
    loaded = wp.load_body(path, project_id=plan["project_id"], doc_id=plan["doc_id"])
    path.write_text("not json", encoding="utf-8")

    with pytest.raises(wp.WorkPlanUnreadable) as raised:
        wp.load_body(path, project_id=plan["project_id"], doc_id=plan["doc_id"])

    assert [s["key"] for s in loaded["steps"]] == ["N#1", "NR#1", "T#1", "TR#1", "T#2", "TR#2"]
    assert raised.value.reason == "not_json"


def test_steps_that_do_not_match_the_quantities_are_refused(project):
    body = make_body(project, {"T": 2})
    body["steps"] = body["steps"][:2]

    assert verdict(project, body) == ["steps_quantity_mismatch"]


def test_error_messages_follow_the_locale_and_keep_the_code(project):
    from flowgate.flow.workplan.plan import service as wp

    body = make_body(project)
    body["steps"][1]["provider_id"] = "aip_gemini"
    with pytest.raises(wp.WorkPlanValidationError) as raised:
        wp.validate(body, project_id=project["project_id"])

    for locale, word in (("ko", "후보"), ("en", "candidates"), ("ja", "候補")):
        payload = wp.error_response(raised.value, locale)
        assert payload["code"] == "wp_validation_failed" and any(word in e["msg"] for e in payload["errors"])


def test_empty_selection_keeps_a_word_key_that_every_locale_can_render():
    from flowgate.flow.workplan.plan import service as wp

    error = wp.empty_selection_error("counted_types")
    ko, ja = (wp.render_errors([error], locale)[0] for locale in ("ko", "ja"))

    assert ko["params"] == ja["params"] == {"what_key": "counted_types"}
    assert "수량을 확인할 타입" in ko["msg"] and "数量を確認するタイプ" in ja["msg"] and "수량을" not in ja["msg"]


def test_the_message_for_text_that_is_not_json_says_where_it_broke():
    from flowgate.flow.workplan.plan import service as wp

    raw = "# Work plan\n\n| type | count |\n"
    with pytest.raises(json.JSONDecodeError) as raised:
        json.loads(raw)

    message = wp.inbox_not_json_message(raw, raised.value, "ko")

    assert "JSON" in message and "1행 1열" in message and "'#'" in message


def test_provider_status_tells_a_renamed_provider_from_a_candidate_nobody_registered(project):
    from flowgate.flow.workplan.plan import service as wp

    body = make_body(project)
    step_of(body, "N#1").update(provider_id="aip_sonnet", provider_display_name="Claude Sonnet")

    status = {s["provider_id"]: s for s in wp.provider_status(body, [{"id": "aip_sonnet", "name": "Claude Sonnet 5", "kind": "claude", "exec_type": "cli"}])}

    assert status["aip_sonnet"]["name_changed"] is True and status["aip_opus"]["registered"] is False


def test_change_summary_reports_the_plan_and_what_changed_since_the_earlier_one(project):
    from flowgate.flow.workplan.plan import service as wp

    before = wp.validate(make_body(project))
    after_body = make_body(project, {**COUNTS, "T": 4})
    step_of(after_body, "D#1").update(provider_id="aip_opus", provider_display_name="Claude Opus")
    after = wp.validate(after_body)

    created = wp.change_summary(after)
    edited = wp.change_summary(after, before)

    assert created["kind"] == "work_plan" and "T 4세트" in created["quantities"] and created["steps"] == 17
    assert created["assigned_steps"] + created["unassigned_steps"] == created["steps"] == 17
    assert "quantities.T.count 3 → 4" in edited["changed"] and "steps 15 → 17" in edited["changed"]
    assert any("D#1].provider_id" in line for line in edited["changed"])


def test_workflow_type_counts_fold_a_report_into_its_set():
    from flowgate.flow.workplan.plan import service as wp

    items = [{"type": t} for t in ("WP", "D", "D", "T", "TR", "TS", "TSR", "AC")]

    assert wp.workflow_type_counts(items) == {"D": 2, "T": 1, "TS": 1}
    assert wp.workflow_type_counts([{"type": "TR"}, {"type": "TR"}]) == {"T": 2}
    assert wp.workflow_type_counts([]) == {}


def test_only_a_file_that_never_held_a_plan_counts_as_unwritten():
    from flowgate.flow.workplan.plan import service as wp

    assert wp.is_unwritten_plan("") is True and wp.is_unwritten_plan("---\ntype: WP\ntitle: ww\n---\n") is True
    assert wp.is_unwritten_plan("---\ntype: WP\n---\n\nA plan written here\n") is False
    assert wp.is_unwritten_plan('{"wp_version": 1,') is False


@pytest.mark.parametrize("locale,title", [
    ("ko", "작업계획 — 설계 2장 · 작업 1세트"), ("en-US", "Work plan — 2 design sheet(s) · 1 work set(s)"),
    ("ja", "作業計画 — 設計2枚 · 作業1セット"), ("unknown", "작업계획 — 설계 2장 · 작업 1세트")])
def test_title_comes_from_the_totals_in_the_normalized_locale(project, locale, title):
    from flowgate.flow.workplan.plan import service as wp

    assert wp.derived_title(make_body(project, {"D": 2, "T": 1}), locale) == title


def test_title_locale_is_read_from_the_stored_meta_first_then_inferred_from_the_title():
    from flowgate.flow.workplan.plan import service as wp

    japanese = "作業計画 — 設計2枚 · 作業1セット"

    assert wp.resolve_title_locale({"work_plan": {"title_locale": "en"}}, current_title=japanese) == "en"
    assert wp.resolve_title_locale(None, current_title=japanese) == "ja"
    assert wp.resolve_title_locale(None, current_title="legacy custom title") == "ko"
    assert wp.metadata_with_title_locale('{"other": 1}', "en-US") == {"other": 1, "work_plan": {"title_locale": "en"}}
