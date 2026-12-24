"""Provider lifecycle: what a removal keeps and clears, and which live work or evaluation state holds it back."""
import pytest

from flowgate.account.settings.ai import service as ai_settings
from flowgate.account.settings.ai import title_provider
from flowgate.ai.evaluation import service as evaluation_service
from flowgate.ai.evaluation.repository import ai_evaluations
from flowgate.ai.invoke import service as ai_invoke_service
from flowgate.ai.providers.repository import ai_providers
from flowgate.ai.providers.repository.ai_providers import ProviderInUseError
from testkit import seed, wait
from testkit.seed import ai_providers as provider_seed

USER_DEFAULT = "/api/v1/me/ai-default"
PREFERENCES = "/api/v1/me/ai-preferences"
SYSTEM_SETTINGS = "/api/v1/system/settings"


def provider_rows():
    return ai_settings.get_system_settings(include_catalog=False)["providers"]


def offered_names():
    return [row["name"] for row in provider_rows()]


def start_run(client, project, flow, document):
    response = client.post("/api/v1/ai-invoke/start", json={
        "project": project["project_id"], "module": flow.get("module") or "none",
        "group": flow["group_id"].rsplit(".", 1)[1], "doc_ref": document["doc_id"],
        "action_scope": "new", "mode": "single"})
    assert response.status_code == 200, response.json()
    return response.json()["run_id"]


@pytest.fixture
def live_run(client, project, flow, document, provider, api_provider, provider_process):
    """A run whose chain is the CLI connection first and the API connection behind it; live until the test ends."""
    provider_process.runs_until_cancelled()
    run_id = start_run(client, project, flow, document)
    wait.until(lambda: ai_invoke_service.is_run_live(run_id), message="the run did not go live")
    yield run_id
    provider_process.stop()
    if ai_invoke_service.is_run_live(run_id):
        ai_invoke_service.cancel_run(run_id)
    wait.until(lambda: not ai_invoke_service.is_run_live(run_id), timeout=15, message="the run did not end")


@pytest.fixture
def finished_run(client, project, flow, document, provider, second_provider, provider_process):
    run_id = start_run(client, project, flow, document)
    wait.until(lambda: not ai_invoke_service.is_run_live(run_id), timeout=15, message="the run did not end")
    return ai_invoke_service.get_run_detail(run_id)


def test_a_removed_provider_gives_up_its_row_and_key_but_keeps_its_name_and_id(provider, api_provider):
    gone = api_provider["id"]

    provider_seed.remove_provider(gone)

    assert offered_names() == ["Probe CLI"]
    assert ai_providers.get_system_row(gone) is None and ai_providers.get_secret(None, gone) is None
    assert ai_providers.get_name_any(gone) == "Probe API" and gone in ai_providers.all_provider_ids()


def test_a_provider_registered_again_under_the_removed_name_gets_a_fresh_identity(provider, second_provider):
    provider_seed.remove_provider(provider["id"])
    provider_seed.remove_provider(second_provider["id"])

    again = seed.providers.register_provider(name="Probe CLI", kind="custom")

    assert again["id"] != provider["id"] and offered_names() == ["Probe CLI"]
    assert ai_providers.get_system_row(provider["id"]) is None
    assert ai_providers.get_name_any(provider["id"]) == "Probe CLI"


def test_removing_the_default_provider_moves_the_default_to_the_remaining_one(project, provider, second_provider):
    assert ai_settings.get_system_settings(include_catalog=False)["default_provider_id"] == provider["id"]

    provider_seed.remove_provider(provider["id"])

    assert ai_settings.get_system_settings(include_catalog=False)["default_provider_id"] == second_provider["id"]
    effective = ai_settings.resolve_effective(project["project_id"])
    assert [row["id"] for row in effective["providers"]] == [second_provider["id"]]


def test_a_personal_default_on_a_removed_provider_is_cleared_and_cannot_be_picked_again(api_client, provider,
                                                                                         second_provider):
    mine = api_client(seed.users.create_user())
    assert mine.put(USER_DEFAULT, json={"provider_id": provider["id"]}).status_code == 200

    provider_seed.remove_provider(provider["id"])

    assert mine.get("/api/v1/me/ai-providers").json()["default_provider_id"] is None
    refused = mine.put(USER_DEFAULT, json={"provider_id": provider["id"]})
    assert refused.status_code == 422
    assert refused.json()["detail"] == {"code": "validation_failed",
                                        "errors": [{"field": "default_provider_id", "reason": "bad_default"}]}
    assert mine.put(USER_DEFAULT, json={"provider_id": second_provider["id"]}).json()["default_provider_id"] == (
        second_provider["id"])


@pytest.fixture
def person(store):
    return seed.users.create_user()


def choose_everywhere(client, mine, chosen, other):
    """``chosen`` writes the titles of the user and of the system and leads the user's order."""
    saved = [mine.patch(PREFERENCES, json={"title_provider": chosen}),
             mine.put("/api/v1/me/ai-order", json={"order": [chosen, other]}),
             client.patch(SYSTEM_SETTINGS, json={"updates": {"ai_title_provider": chosen}})]
    assert [response.status_code for response in saved] == [200, 200, 200]


def shown_titles(client, mine):
    """The title AI the user's settings show, the one that applies, and the one the system settings show."""
    own = mine.get(PREFERENCES).json()
    rows = {row["setting_key"]: row["setting_value"] for row in client.get(SYSTEM_SETTINGS).json()["settings"]}
    return own["title_provider"], own["title_provider_effective"], rows["ai_title_provider"]


def test_a_removed_provider_leaves_every_title_choice_and_saved_order(client, api_client, person, provider,
                                                                      second_provider):
    mine, gone, kept = api_client(person), provider["id"], second_provider["id"]
    neighbour = seed.users.create_user()
    choose_everywhere(client, mine, gone, kept)
    assert api_client(neighbour).patch(PREFERENCES, json={"title_provider": kept}).status_code == 200

    provider_seed.remove_provider(gone)

    assert provider_seed.stored_choices(person) == {"title": "auto", "order": [kept], "system_title": None}
    assert shown_titles(client, mine) == ("auto", "executor", "executor")
    assert provider_seed.stored_choices(neighbour)["title"] == kept


def test_a_provider_that_is_only_switched_off_keeps_every_choice(client, api_client, person, provider, second_provider):
    mine, paused, other = api_client(person), provider["id"], second_provider["id"]
    choose_everywhere(client, mine, paused, other)

    provider_seed.update_provider(paused, enabled=False)

    assert provider_seed.stored_choices(person) == {"title": paused, "order": [paused, other], "system_title": paused}
    assert shown_titles(client, mine) == (paused, paused, paused)


def test_a_title_choice_left_on_a_provider_removed_earlier_reads_as_the_default(client, api_client, person, provider,
                                                                                second_provider):
    provider_seed.remove_provider(provider["id"])
    provider_seed.store_title_choices(person, provider["id"])

    assert shown_titles(client, api_client(person)) == ("auto", "executor", "executor")
    assert title_provider.selected("answering-ai", user_id=person["user_id"]) == "answering-ai"


def test_a_refused_removal_rolls_back_the_whole_save_and_keeps_the_key(live_run, provider, api_provider):
    rows = [{key: row.get(key) for key in provider_seed.KEEP} for row in provider_rows()]
    edited = [{**rows[0], "name": "Renamed"}]

    with pytest.raises(ProviderInUseError) as refused:
        ai_settings.save_system_settings(edited, None, None)

    assert refused.value.reason == "active_run"
    assert offered_names() == ["Probe CLI", "Probe API"]
    assert ai_providers.get_secret(None, api_provider["id"]) == "sk-test-key-0001"


@pytest.mark.parametrize("role", ["target", "judge"])
@pytest.mark.parametrize("state", ["preparing", "running", "reviewing"])
def test_every_active_stage_of_an_evaluation_holds_back_both_its_providers(provider, second_provider, state, role):
    third = seed.providers.register_provider(name="Third", kind="custom")
    pair = (provider, second_provider) if role == "target" else (second_provider, provider)
    provider_seed.capability_evaluation_in(*pair, state)

    with pytest.raises(ProviderInUseError) as refused:
        provider_seed.remove_provider(provider["id"])

    assert refused.value.reason == "active_evaluation"
    provider_seed.remove_provider(third["id"])
    assert "Third" not in offered_names() and "Probe CLI" in offered_names()


@pytest.mark.parametrize("state", ["completed", "failed", "cancelled"])
def test_an_ended_evaluation_keeps_its_history_and_no_longer_holds_its_providers(provider, second_provider, state):
    before = provider_seed.capability_evaluation_in(provider, second_provider, state)

    provider_seed.remove_provider(provider["id"])
    provider_seed.remove_provider(second_provider["id"])

    assert offered_names() == [] and provider_seed.evaluation_row(before["evaluation_id"]) == before


def test_an_evaluation_left_over_from_a_restart_stops_holding_its_providers(provider, second_provider):
    evaluation_id = provider_seed.capability_evaluation_in(provider, second_provider, "pending")["evaluation_id"]

    assert ai_evaluations.recover_orphans() == 1

    assert provider_seed.evaluation_row(evaluation_id)["lifecycle"] == "failed"
    provider_seed.remove_provider(provider["id"])
    assert "Probe CLI" not in offered_names()


@pytest.mark.parametrize("removed", ["target", "judge"])
def test_an_evaluation_of_a_provider_removed_before_it_starts_is_refused_and_leaves_no_row(client, provider,
                                                                                         second_provider, removed):
    gone, other = (provider, second_provider) if removed == "target" else (second_provider, provider)
    provider_seed.remove_provider(gone["id"])
    target, judge = (gone, other) if removed == "target" else (other, gone)

    response = client.post("/api/v1/ai-evaluations", json={"target_provider_id": target["id"],
                                                             "judge_provider_id": judge["id"]})

    assert response.status_code == 404 and response.json()["error"]["code"] == "provider_not_found"
    assert evaluation_service.history(None, 20, None)["items"] == []


def test_both_stage_providers_of_a_review_loop_stay_held_through_its_stage_changes(finished_run, provider,
                                                                                   second_provider):
    loop = provider_seed.active_review_loop(finished_run, provider, second_provider)

    for stage in ("rework", "review"):
        for held in (provider, second_provider):
            with pytest.raises(ProviderInUseError) as refused:
                provider_seed.remove_provider(held["id"])
            assert refused.value.reason == "active_loop"
        loop = provider_seed.change_review_stage(loop, stage)

    provider_seed.stop_review_loop(loop)
    provider_seed.remove_provider(provider["id"])
    provider_seed.remove_provider(second_provider["id"])
    assert offered_names() == []
