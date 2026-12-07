import json

import pytest

WORK_PLAN_STEP_TYPES = ("T#1", "TR#1", "TS#1", "TSR#1")


@pytest.fixture
def template(token_client):
    """The ``design_template/WP`` answer of a worker writing a work plan."""
    response = token_client("WP").get("/api/v1/help/items/design_template/WP")
    assert response.status_code == 200, response.text
    return response.json()["content"]


def validate(body: dict, project: dict) -> dict:
    from flowgate.flow.workplan.plan import service

    return service.validate(body, project_id=project["project_id"])


def test_work_plan_token_lists_the_plan_template_next_to_the_design_types(token_client):
    body = token_client("WP").get("/api/v1/help/items/design_template").json()

    names = [child["name"] for child in body["children"]]
    assert "WP" in names and set(names) >= {"D", "P", "L", "DB"} and len(names) == 5


def test_template_publishes_every_step_field_enum_and_pair_key(template):
    from flowgate.flow.workplan.plan import service

    text = json.dumps(template, ensure_ascii=False)

    for value in (*service.STEP_FIELD_ORDER, *service.PAIR_ROLES, *service.ORIGINS, *WORK_PLAN_STEP_TYPES, "server_assembled"):
        assert value in text, value


def test_template_publishes_the_pairing_and_single_step_rules(template):
    contract = template["contract"]

    assert contract["pair_map"] == {"N": "NR", "T": "TR", "T2": "TR2", "TS": "TSR"}
    assert contract["single_types"] == ["DS", "D", "P", "L", "DB"]
    single = next(step for step in template["example"]["steps"] if step["pair_role"] == "single")
    assert single["pair_key"] is None


def test_template_example_passes_the_real_validator_unchanged(template, project):
    example = template["example"]

    validated = validate(example, project)

    assert [step["key"] for step in validated["steps"]] == [step["key"] for step in example["steps"]]


def test_result_steps_of_the_example_are_the_server_assembled_shape(template):
    result_steps = [step for step in template["example"]["steps"] if step["type"] == "TSR"]

    assert result_steps
    for step in result_steps:
        assert (step["provider_id"], step["provider_display_name"], step["note"]) == (None, None, None)
        assert (step["locked"], step["locked_reason"], step["origin"]) == (True, "server_assembled", "system")


def test_null_note_rule_agrees_with_the_example_and_the_validator(template, project):
    example = template["example"]
    notes = [step["note"] for step in example["steps"] if step["type"] != "TSR"]

    assert "null" in "\n".join(template["rules"])
    assert notes and all(note is None for note in notes)
    assert validate(example, project)["steps"] == example["steps"]


def test_field_count_rule_still_permits_x_prefixed_extension_fields(template, project):
    example = template["example"]
    step = dict(example["steps"][0], x_note_source="test")

    validated = validate(dict(example, steps=[step] + example["steps"][1:]), project)

    assert "x_" in "\n".join(template["rules"])
    assert validated["steps"][0]["x_note_source"] == "test"


def test_unspecified_provider_rule_is_published_and_enforced(template, project):
    from flowgate.flow.workplan.plan import service

    rules = "\n".join(template["rules"])
    steps = [dict(step) for step in template["example"]["steps"]]
    free = [step for step in steps if not step["locked"]]
    assert "provider_id" in rules and "provider_display_name" in rules
    assert free and all(step["provider_id"] is None and step["provider_display_name"] is None for step in free)

    free[0]["provider_display_name"] = "Claude Opus"
    with pytest.raises(service.WorkPlanValidationError) as refused:
        validate(dict(template["example"], steps=steps), project)

    codes = [error["code"] for error in service.render_errors(refused.value.errors, "ko")]
    assert "provider_display_name_without_provider_id" in codes
