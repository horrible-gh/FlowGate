"""Execution settings of a work plan (``wp_version`` 2) in ``validate``: review counts, reviewer providers, pre-instructions and
attachment references, and the promotion of a version 1 body."""
import copy

import pytest

from testkit.seed import providers


@pytest.fixture(autouse=True)
def bound_store(store):
    """The database the service functions read the type registry and the AI settings from."""


def make_body(type_code="D"):
    from flowgate.flow.workplan.plan import service as wp

    return wp.initial_body([type_code], [], quantities={type_code: 1})


def codes_of(body, **options):
    """The codes of the first failing layer of ``validate``."""
    from flowgate.flow.workplan.plan import service as wp

    with pytest.raises(wp.WorkPlanValidationError) as raised:
        wp.validate(body, **options)
    return [e["code"] for e in raised.value.errors]


def finite_choices():
    from flowgate.flow.workplan.plan import service as wp

    return [value for value in wp.review_count_choices() if value > 0]


def test_a_version_1_body_is_promoted_in_memory_and_keeps_its_extensions():
    from flowgate.flow.workplan.plan import service as wp

    body = make_body()
    body["wp_version"] = 1
    body["x_top"] = {"keep": True}
    body["steps"][0]["x_step"] = "keep"
    for field in ("review_count", "reviewer_provider_id", "reviewer_provider_display_name", "pre_instruction_text",
                  "pre_instruction_attachment"):
        body["steps"][0].pop(field)

    promoted = wp.validate(body)

    assert promoted["wp_version"] == 2 and promoted["x_top"] == {"keep": True}
    step = promoted["steps"][0]
    assert (step["x_step"], step["review_count"], step["reviewer_provider_id"], step["pre_instruction_attachment"]) == (
        "keep", 0, None, None)
    assert body["wp_version"] == 1 and "review_count" not in body["steps"][0]


def test_a_version_2_step_missing_an_execution_field_is_not_filled_in():
    body = make_body()
    body["steps"][0].pop("review_count")

    assert "missing_field" in codes_of(body)


@pytest.mark.parametrize("value", [0, -1])
def test_review_count_of_none_or_unlimited_is_accepted(value):
    from flowgate.flow.workplan.plan import service as wp

    body = make_body()
    body["steps"][0]["review_count"] = value

    assert wp.validate(body)["steps"][0]["review_count"] == value


def test_review_count_accepts_the_largest_finite_choice_and_refuses_a_bool_or_more():
    from flowgate.flow.workplan.plan import service as wp

    largest = max(finite_choices())
    body = make_body()
    body["steps"][0]["review_count"] = largest
    wp.validate(copy.deepcopy(body))

    for invalid in (True, largest + 1):
        rejected = copy.deepcopy(body)
        rejected["steps"][0]["review_count"] = invalid
        assert "review_count_invalid" in codes_of(rejected)


def test_reviewer_must_be_registered_and_its_saved_name_is_the_current_one(project):
    from flowgate.flow.workplan.plan import service as wp

    reviewer = providers.register_provider(name="Reviewer Current")
    body = make_body()
    step = body["steps"][0]
    step.update(review_count=min(finite_choices()), reviewer_provider_id=reviewer["id"],
                reviewer_provider_display_name="stale")
    saved = wp.validate(copy.deepcopy(body), project_id=project["project_id"])
    step["reviewer_provider_id"] = "aip_gone"

    assert saved["steps"][0]["reviewer_provider_display_name"] == "Reviewer Current"
    assert "reviewer_provider_unavailable" in codes_of(body, project_id=project["project_id"])


def test_a_reviewer_name_without_an_id_and_a_reviewer_with_review_off_are_refused():
    named = make_body()
    named["steps"][0]["reviewer_provider_display_name"] = "orphan"
    chosen = make_body()
    chosen["steps"][0]["reviewer_provider_id"] = "aip_review"

    assert "reviewer_display_name_without_provider_id" in codes_of(named)
    assert "reviewer_not_allowed" in codes_of(chosen)


def test_a_result_step_may_be_reviewed_but_the_server_assembled_report_may_not():
    from flowgate.flow.workplan.plan import service as wp

    count = min(finite_choices())
    t_body = make_body("T")
    next(s for s in t_body["steps"] if s["type"] == "TR")["review_count"] = count
    ts_body = make_body("TS")
    next(s for s in ts_body["steps"] if s["type"] == "TSR")["review_count"] = count

    wp.validate(t_body)
    assert "reviewer_not_allowed" in codes_of(ts_body)


def test_pre_instruction_text_is_limited_and_keeps_line_breaks_and_tabs_but_no_other_control_character():
    from flowgate.flow.workplan.plan import service as wp

    body = make_body("T")
    body["steps"][0]["pre_instruction_text"] = "a" * (wp.PRE_INSTRUCTION_TEXT_MAX_CHARS - 4) + "\r\n\t끝"
    wp.validate(copy.deepcopy(body))
    too_long, controlled = copy.deepcopy(body), copy.deepcopy(body)
    too_long["steps"][0]["pre_instruction_text"] = "a" * (wp.PRE_INSTRUCTION_TEXT_MAX_CHARS + 1)
    controlled["steps"][0]["pre_instruction_text"] = "bad\x00value"

    assert "pre_instruction_too_long" in codes_of(too_long)
    assert "pre_instruction_control_char" in codes_of(controlled)


def test_a_result_step_takes_no_pre_instruction_and_an_empty_one_is_saved_as_null():
    from flowgate.flow.workplan.plan import service as wp

    emptied = make_body("T")
    emptied["steps"][0]["pre_instruction_text"] = ""
    on_result = make_body("T")
    next(s for s in on_result["steps"] if s["pair_role"] == "result")["pre_instruction_text"] = "not for a result"

    assert wp.validate(emptied)["steps"][0]["pre_instruction_text"] is None
    assert "pre_instruction_not_allowed" in codes_of(on_result)


def test_a_pre_instruction_attachment_is_checked_against_the_registry_of_its_own_document(plan):
    body = make_body("T")
    reference = {"doc_id": plan["doc_id"], "filename": "__wp_pre_instruction__T-1__0123456789abcdef.txt",
                 "original_filename": "brief.txt", "content_sha256": "a" * 64}
    options = {"project_id": plan["project_id"], "doc_id": plan["doc_id"]}

    def verdict(**changes):
        stale = copy.deepcopy(body)
        stale["steps"][0]["pre_instruction_attachment"] = {**reference, **changes}
        return codes_of(stale, **options)

    assert verdict() == ["pre_instruction_attachment_registry_missing"]
    assert verdict(doc_id="other.0001-WP") == ["pre_instruction_attachment_doc_mismatch"]
    assert verdict(filename="brief.txt") == ["pre_instruction_attachment_reserved_name_required"]
    assert verdict(content_sha256="short") == ["pre_instruction_attachment_digest_invalid"]


def test_an_ai_written_plan_may_not_carry_a_pre_instruction_attachment(plan):
    body = make_body("T")
    body["steps"][0]["pre_instruction_attachment"] = {
        "doc_id": plan["doc_id"], "filename": "__wp_pre_instruction__T-1__0123456789abcdef.txt",
        "original_filename": "brief.txt", "content_sha256": "a" * 64}

    codes = codes_of(body, project_id=plan["project_id"], doc_id=plan["doc_id"], allow_pre_instruction_attachments=False)

    assert codes == ["pre_instruction_attachment_ai_forbidden"]


def test_a_plan_read_from_disk_keeps_a_vanished_reviewer_and_attachment_visible(project):
    from flowgate.flow.workplan.plan import service as wp

    body = make_body("T")
    step = body["steps"][0]
    step.update(review_count=wp.review_count_absolute_max(), reviewer_provider_id="aip_deleted",
                reviewer_provider_display_name="Deleted reviewer",
                pre_instruction_attachment={"doc_id": "old", "filename": "__wp_pre_instruction__T-1__old.txt",
                                            "original_filename": "old.txt", "content_sha256": "b" * 64})

    loaded = wp.validate(body, project_id=project["project_id"], doc_id="current", enforce_provider_scope=False)

    assert loaded["steps"][0]["reviewer_provider_id"] == "aip_deleted"
    assert loaded["steps"][0]["pre_instruction_attachment"]["doc_id"] == "old"
