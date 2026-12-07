"""Repeat-count ceiling: saved through the system settings, honoured by every start route and read path."""
import pytest

from flowgate.account.settings.system import service as system_settings
from flowgate.ai.invoke import service as ai_invoke_service
from flowgate.flow.workflow.decision import service as decision
from testkit.seed import ai_providers as provider_seed

SETTINGS = "/api/v1/system/settings"
START = "/api/v1/ai-invoke/start"
KEY = "ai_repeat_count_max"
OUT_OF_RANGE = {"code": "ai_repeat_count_out_of_range", "params": {"min": 1, "max": 30}}


def save_ceiling(client, value):
    return client.patch(SETTINGS, json={"updates": {KEY: value}})


def listed_ceiling(client):
    rows = client.get(SETTINGS).json()["settings"]
    return next(row for row in rows if row["setting_key"] == KEY)


@pytest.fixture
def body(project, flow, document):
    """body(**fields): a start request for a real document; the action scope is unknown unless a test sets it."""
    def make(**fields):
        request = {"project": project["project_id"], "module": flow.get("module") or "none",
                   "group": flow["group_id"].rsplit(".", 1)[1], "doc_ref": document["doc_id"],
                   "action_scope": "__boundary_probe__", "mode": "single"}
        request.update(fields)
        return request
    return make


def refused_fields(client, body, **fields):
    """The fields a start request is refused for (422 before any run starts)."""
    response = client.post(START, json=body(**fields))
    assert response.status_code == 422, response.json()
    assert response.json()["code"] == "validation_failed"
    return {error["loc"] for error in response.json()["errors"]}


def test_without_a_saved_value_the_ceiling_is_listed_as_the_default(client):
    row = listed_ceiling(client)

    assert (row["setting_value"], row["value_type"]) == ("3", "integer")
    assert system_settings.get_one(KEY)["setting_value"] == "3"


def test_a_saved_ceiling_is_listed_and_reaches_the_policy_and_provider_routes(client, project):
    assert save_ceiling(client, "7").status_code == 200

    policy = {"repeat_count_max": 7, "repeat_count_min": 1, "repeat_count_hard_max": 30}
    providers = client.get(f"/api/v1/ai-invoke/providers?project={project['project_id']}")
    assert listed_ceiling(client)["setting_value"] == "7"
    assert client.get(f"/api/v1/projects/{project['project_id']}/ai-execution-policy").json() == policy
    assert providers.status_code == 200 and providers.json()["execution_policy"] == policy
    assert {"ok", "project", "providers", "default_provider_id"} <= set(providers.json())


@pytest.mark.parametrize("value", ["1", "30"])
def test_a_ceiling_at_either_end_of_the_range_is_accepted(client, value):
    response = save_ceiling(client, value)

    assert response.status_code == 200 and listed_ceiling(client)["setting_value"] == value


@pytest.mark.parametrize("value", ["0", "31", "-4", "abc", "", "3.5", None])
def test_a_ceiling_outside_one_to_thirty_is_refused_with_a_stable_code_and_keeps_the_old_one(client, value):
    save_ceiling(client, "5")

    response = save_ceiling(client, value)

    assert response.status_code == 422 and response.json()["detail"] == OUT_OF_RANGE
    assert listed_ceiling(client)["setting_value"] == "5"


def test_a_bad_value_of_another_setting_keeps_its_plain_message(client):
    response = client.patch(SETTINGS, json={"updates": {"source_mode": "bogus"}})

    assert response.status_code == 422 and response.json()["detail"] == "mode must be one of: local, remote"


def test_a_restart_count_is_accepted_up_to_the_ceiling_and_refused_above_it(client, body):
    provider_seed.set_system_repeat_max("10")

    assert "continuation_restart_max_attempts" not in refused_fields(client, body, continuation_restart_max_attempts=10)
    assert "continuation_restart_max_attempts" in refused_fields(client, body, continuation_restart_max_attempts=11)


def test_the_review_loop_counts_are_accepted_up_to_the_ceiling_and_refused_above_it(client, body):
    provider_seed.set_system_repeat_max("10")
    fields = {"action_scope": "edit"}

    accepted = refused_fields(client, body, document_review_loop=provider_seed.review_loop_request(10, 10), **fields)
    refused = refused_fields(client, body, document_review_loop=provider_seed.review_loop_request(11, 11), **fields)

    assert not {"document_review_loop.review_count", "document_review_loop.failure_restart_max_attempts"} & accepted
    assert {"document_review_loop.review_count", "document_review_loop.failure_restart_max_attempts"} <= refused


def test_the_review_count_of_a_continuous_step_is_accepted_up_to_the_ceiling_and_refused_above_it(client, body):
    provider_seed.set_system_repeat_max("10")
    fields = {"mode": "continuous", "action_scope": "new", "continuation_target_seq": 1}

    def count_errors(value):
        """The messages of the count-map refusals; a start without a sequence is still refused for its step."""
        response = client.post(START, json=body(continuation_review_count_overrides={"1": value}, **fields))
        assert response.status_code == 422, response.json()
        return [error["msg"] for error in response.json()["errors"]
                if error["loc"] == "continuation_review_count_overrides"]

    assert not [msg for msg in count_errors(10) if msg.startswith("invalid_review_count_value")]
    assert [msg for msg in count_errors(11) if msg.startswith("invalid_review_count_value:11")]


def test_a_fresh_start_beyond_the_ceiling_is_refused_and_names_the_field(client, body):
    provider_seed.set_system_repeat_max("5")

    response = client.post(START, json=body(action_scope="new", continuation_restart_max_attempts=6))

    assert response.status_code == 422 and response.json()["code"] == "validation_failed"
    assert any(error["loc"] == "continuation_restart_max_attempts" for error in response.json()["errors"])


def test_a_personal_ceiling_above_the_system_one_widens_the_choices_of_its_owner(client, project, body, admin_user):
    provider_seed.set_system_repeat_max("3")
    provider_seed.set_user_repeat_max(admin_user, 12)

    own = client.get(f"/api/v1/projects/{project['project_id']}/ai-execution-policy").json()

    assert own["repeat_count_max"] == 12
    assert "continuation_restart_max_attempts" not in refused_fields(client, body, continuation_restart_max_attempts=12)
    assert "continuation_restart_max_attempts" in refused_fields(client, body, continuation_restart_max_attempts=13)
    assert listed_ceiling(client)["setting_value"] == "3"


def test_a_stored_pick_is_read_against_thirty_while_a_new_one_is_written_against_the_ceiling(store):
    provider_seed.set_system_repeat_max("5")

    with pytest.raises(ValueError, match="invalid_review_count_value"):
        decision.normalize_continuation_review_count_overrides({"5": 15})
    assert ai_invoke_service.resolve_review_count({"5": 15}, 5) == 15
    assert ai_invoke_service.resolve_review_count({"5": 31}, 5) == ai_invoke_service.REVIEW_COUNT_DEFAULT
    provider_seed.set_system_repeat_max("15")
    assert decision.normalize_continuation_review_count_overrides({"5": 15}) == {"5": 15}
    assert ai_invoke_service.resolve_review_count({"5": 15}, 5) == 15


def test_the_defaults_of_the_features_do_not_follow_the_ceiling(store):
    provider_seed.set_system_repeat_max("10")

    assert ai_invoke_service.RESTART_MAX_ATTEMPTS_DEFAULT == 1
    assert ai_invoke_service.REVIEW_COUNT_DEFAULT == 0
    assert decision.REVIEW_COUNT_DEFAULT == 0
