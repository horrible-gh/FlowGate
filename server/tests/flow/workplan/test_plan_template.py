"""The template of a work plan and its contract (``template_payload``, ``template_body``, ``contract_example``): what an AI
author is told, and that what it is shown passes the validator as it stands."""
import json

import pytest

from testkit.seed import providers


@pytest.fixture(autouse=True)
def bound_store(store):
    """The database the service functions read the type registry and the AI settings from."""


def wp():
    from flowgate.flow.workplan.plan import service

    return service


def envelope(counted_type, steps):
    service = wp()
    return {"wp_version": 2, "binding": "advisory", "counted_types": [counted_type],
            "quantities": {counted_type: {"unit": service.WORK_PLAN_TYPE_UNITS[counted_type], "count": 1}},
            "provider_candidates": [], "defaults": {"provider_id": None, "note": None}, "steps": steps}


def test_the_template_is_json_and_passes_the_validator_as_it_is():
    payload = wp().template_payload("ko")

    assert payload["body_format"] == "json"
    assert wp().validate(json.loads(payload["body"]))["binding"] == "advisory"
    assert any("advisory" in rule for rule in payload["rules"])


def test_the_template_body_keeps_every_count_at_zero_and_has_no_steps():
    body = json.loads(wp().template_body())

    assert body["steps"] == [] and body["quantities"]
    assert all(quantity["count"] == 0 for quantity in body["quantities"].values())


def test_the_template_lists_the_registered_providers_and_every_locale_states_the_note_and_count_rules(project):
    provider = providers.register_provider(name="Provider A")

    body = json.loads(wp().template_body(project["project_id"]))

    candidate = next(c for c in body["provider_candidates"] if c["provider_id"] == provider["id"])
    assert (candidate["display_name"], candidate["group_label"]) == ("Provider A", "Custom · CLI")
    assert all(item["count"] == 0 for item in body["quantities"].values())
    for locale in ("ko", "en", "ja"):
        rules = "\n".join(wp().TEMPLATE_RULES[locale])
        assert all(word in rules for word in ("steps[].note", "defaults.note", "provider_candidates", "workflow_type_counts"))


def test_the_step_examples_come_from_make_step_and_every_locale_explains_pair_roles():
    service = wp()
    examples = service.canonical_step_examples()

    assert examples["single"] == service.make_step("D", 1, None, "single")
    assert examples["paired_instruction"] == service.make_step("T", 1, "TR#1", "instruction")
    assert examples["paired_result"] == service.make_step("TR", 1, "T#1", "result")
    assert examples["locked"] == service.make_step("TSR", 1, "TS#1", "result")
    assert (examples["locked"]["locked"], examples["locked"]["origin"], examples["single"]["origin"]) == (
        True, "system", "human")
    assert service.template_payload("ko")["examples"] == examples
    for locale in ("ko", "en", "ja"):
        rules = service.TEMPLATE_RULES[locale]
        assert all(any(word in rule for rule in rules) for word in ("pair_role", "origin", "examples"))


def test_each_step_example_passes_the_validator_inside_a_body():
    service = wp()

    single = envelope("D", [service.make_step("D", 1, None, "single")])
    paired = envelope("T", [service.make_step("T", 1, "TR#1", "instruction"), service.make_step("TR", 1, "T#1", "result")])
    locked = envelope("TS", [service.make_step("TS", 1, "TSR#1", "instruction"), service.make_step("TSR", 1, "TS#1", "result")])

    assert all(service.validate(body)["binding"] == "advisory" for body in (single, paired, locked))
    assert locked["steps"][1]["locked"] is True


def test_the_contract_and_the_examples_carry_the_version_2_execution_fields():
    service = wp()
    payload = service.template_payload("en")

    assert payload["contract"]["step_fields"] == list(service.STEP_FIELD_ORDER)
    assert payload["contract"]["pre_instruction_text_max_chars"] == 20_000
    assert payload["contract"]["review_count_choices"] == list(service.review_count_choices())
    assert all(example["pre_instruction_attachment"] is None for example in payload["examples"].values())
    assert all(step["pre_instruction_attachment"] is None for step in payload["example"]["steps"])


def test_the_contract_reads_the_constants_the_validator_uses():
    service = wp()
    contract = service.step_contract()

    assert contract["step_fields"] == list(service.STEP_FIELD_ORDER)
    assert (contract["pair_roles"], contract["origins"]) == (list(service.PAIR_ROLES), list(service.ORIGINS))
    assert contract["pair_map"] == dict(service.WORK_PLAN_PAIR_MAP)
    assert contract["locked_types"] == sorted(service.WORK_PLAN_LOCKED_TYPES)


def test_the_payload_names_every_step_field_enum_value_and_pair_key():
    service = wp()

    text = json.dumps(service.template_payload("ko"), ensure_ascii=False)

    for word in (*service.STEP_FIELD_ORDER, *service.PAIR_ROLES, *service.ORIGINS, "T#1", "TR#1", "TS#1", "TSR#1",
                 "server_assembled"):
        assert word in text


def test_the_contract_pairs_the_set_types_and_leaves_the_sheet_types_single():
    service = wp()
    contract = service.template_payload("ko")["contract"]

    assert {"N": "NR", "T": "TR", "TS": "TSR"}.items() <= contract["pair_map"].items()
    assert contract["single_types"] == list(service.WORK_PLAN_SHEET_TYPES)
    single = next(s for s in service.template_payload("ko")["example"]["steps"] if s["pair_role"] == "single")
    assert single["pair_key"] is None


def test_two_sets_of_work_and_two_of_tests_expand_into_pairs_that_point_at_each_other():
    quantities = {"T": {"unit": "set", "count": 2}, "TS": {"unit": "set", "count": 2}}

    steps = wp().expand_steps(["T", "TS"], quantities)

    assert [s["key"] for s in steps] == ["T#1", "TR#1", "T#2", "TR#2", "TS#1", "TSR#1", "TS#2", "TSR#2"]
    pairs = {s["key"]: s["pair_key"] for s in steps}
    assert pairs == {"T#1": "TR#1", "TR#1": "T#1", "T#2": "TR#2", "TR#2": "T#2",
                     "TS#1": "TSR#1", "TSR#1": "TS#1", "TS#2": "TSR#2", "TSR#2": "TS#2"}


def test_the_worked_example_passes_the_validator_unchanged_and_leaves_the_notes_empty(project):
    example = wp().contract_example(project["project_id"])

    validated = wp().validate(example, project_id=project["project_id"])

    assert validated["steps"] == example["steps"]
    assert all(step["note"] is None for step in example["steps"] if step["type"] != "TSR")


def test_the_worked_example_still_accepts_an_extension_field_on_a_step(project):
    example = wp().contract_example(project["project_id"])
    example["steps"][0]["x_note_source"] = "test"

    validated = wp().validate(example, project_id=project["project_id"])

    assert validated["steps"][0]["x_note_source"] == "test"


def test_provider_unspecified_means_both_fields_null_and_the_validator_enforces_it(project):
    payload = wp().template_payload("en")
    example = payload["example"]
    rules = "\n".join(payload["rules"])
    next(s for s in example["steps"] if not s["locked"])["provider_display_name"] = "Claude Opus"

    assert "provider_id" in rules and "provider_display_name" in rules and "null" in rules
    assert all(s["provider_id"] is None for s in payload["example"]["steps"] if not s["locked"])
    with pytest.raises(wp().WorkPlanValidationError) as raised:
        wp().validate(example, project_id=project["project_id"])
    assert "provider_display_name_without_provider_id" in [e["code"] for e in raised.value.errors]


def test_the_worked_example_shows_the_server_assembled_shape_of_a_test_report(project):
    reports = [s for s in wp().contract_example(project["project_id"])["steps"] if s["type"] == "TSR"]

    assert reports
    for step in reports:
        assert (step["provider_id"], step["provider_display_name"], step["note"]) == (None, None, None)
        assert (step["locked"], step["locked_reason"], step["origin"]) == (True, "server_assembled", "system")


def test_the_note_limit_is_one_value_and_the_template_rules_quote_it():
    from flowgate.flow.workplan.plan import sequence
    from flowgate.workspace.document.core.constants import STEP_NOTE_MAX_CHARS

    assert wp().NOTE_MAX_CHARS == STEP_NOTE_MAX_CHARS == sequence.NOTE_MAX_CHARS
    for locale in ("ko", "en", "ja"):
        lines = " ".join(line for line in wp().TEMPLATE_RULES[locale] if "note" in line.lower())
        assert str(STEP_NOTE_MAX_CHARS) in lines and "200" not in lines
