"""Provider usage: live work protects its providers from removal, history never does, and removal is serialized."""
import threading

import pytest

from flowgate.account.settings.ai import service as ai_settings
from flowgate.ai.invoke import service as ai_invoke_service
from flowgate.ai.providers import lifecycle, provider_usage
from flowgate.ai.providers.repository.ai_providers import ProviderInUseError
from testkit import seed, wait
from testkit.seed import ai_providers as provider_seed


def offered_names():
    return [row["name"] for row in ai_settings.get_system_settings(include_catalog=False)["providers"]]


def start_run(client, project, flow, document):
    response = client.post("/api/v1/ai-invoke/start", json={
        "project": project["project_id"], "module": flow.get("module") or "none",
        "group": flow["group_id"].rsplit(".", 1)[1], "doc_ref": document["doc_id"],
        "action_scope": "new", "mode": "single"})
    assert response.status_code == 200, response.json()
    return response.json()["run_id"]


@pytest.fixture
def live_run(client, project, flow, document, provider, second_provider, provider_process):
    """A run of the project that stays live until the test ends it."""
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
    """The detail of a run that has ended."""
    run_id = start_run(client, project, flow, document)
    wait.until(lambda: not ai_invoke_service.is_run_live(run_id), timeout=15, message="the run did not end")
    return ai_invoke_service.get_run_detail(run_id)


def test_calls_guarded_by_the_lifecycle_lock_never_overlap():
    inside, release, order = threading.Event(), threading.Event(), []

    @lifecycle.synchronized
    def first():
        inside.set()
        release.wait(5)
        order.append("first")

    @lifecycle.synchronized
    def second():
        order.append("second")

    holder, waiter = threading.Thread(target=first), threading.Thread(target=second)
    holder.start()
    assert inside.wait(5)
    waiter.start()
    wait.never(lambda: order, duration=0.2, message="the second call ran while the first held the lock")
    release.set()
    holder.join(5)
    waiter.join(5)

    assert order == ["first", "second"]


def test_a_guarded_function_keeps_its_name_and_result_and_may_call_another_guarded_one():
    @lifecycle.synchronized
    def inner(value):
        return value * 2

    @lifecycle.synchronized
    def outer(value):
        """Docs stay."""
        return inner(value) + 1

    assert outer(3) == 7 and outer.__name__ == "outer" and outer.__doc__ == "Docs stay."


def test_nothing_protects_a_provider_that_no_live_work_uses(store):
    assert provider_usage.deletion_reason(store, [], {"aip_a"}) is None
    assert provider_usage.deletion_reason(store, ["aip_a"], set()) is None
    assert provider_usage.deletion_reason(store, ["aip_a"], {"aip_b"}) is None


def test_a_provider_of_a_registered_run_is_reported_as_in_an_active_run(store):
    assert provider_usage.deletion_reason(store, ["aip_a", "aip_b"], {"aip_b", "aip_c"}) == "active_run"


def test_the_providers_of_a_live_run_cannot_be_removed_until_the_run_ends(live_run, provider, second_provider):
    for protected in (provider, second_provider):
        with pytest.raises(ProviderInUseError) as refused:
            provider_seed.remove_provider(protected["id"])
        assert refused.value.reason == "active_run"

    assert offered_names() == ["Probe CLI", "Probe CLI two"]
    ai_invoke_service.cancel_run(live_run)
    wait.until(lambda: not ai_invoke_service.is_run_live(live_run), timeout=15)
    provider_seed.remove_provider(provider["id"])
    assert offered_names() == ["Probe CLI two"]


def test_a_provider_the_live_run_does_not_use_can_be_removed(live_run, provider):
    later = seed.providers.register_provider(name="Registered later", kind="custom")

    provider_seed.remove_provider(later["id"])

    assert "Registered later" not in offered_names() and "Probe CLI" in offered_names()


@pytest.mark.parametrize("role", ["target", "judge"])
def test_a_provider_in_an_active_capability_evaluation_cannot_be_removed(provider, second_provider, role):
    pair = (provider, second_provider) if role == "target" else (second_provider, provider)
    evaluation = provider_seed.active_capability_evaluation(*pair)

    with pytest.raises(ProviderInUseError) as refused:
        provider_seed.remove_provider(provider["id"])

    assert refused.value.reason == "active_evaluation" and "Probe CLI" in offered_names()
    provider_seed.end_capability_evaluation(evaluation)
    provider_seed.remove_provider(provider["id"])
    assert "Probe CLI" not in offered_names()


def test_a_provider_that_is_neither_target_nor_judge_of_the_evaluation_can_be_removed(provider, second_provider):
    third = seed.providers.register_provider(name="Third", kind="custom")
    provider_seed.active_capability_evaluation(provider, second_provider)

    provider_seed.remove_provider(third["id"])

    assert "Third" not in offered_names()


def test_a_provider_of_a_review_loop_still_working_cannot_be_removed_until_the_loop_stops(finished_run, provider):
    loop = provider_seed.active_review_loop(finished_run, provider)

    with pytest.raises(ProviderInUseError) as refused:
        provider_seed.remove_provider(provider["id"])

    assert refused.value.reason == "active_loop" and "Probe CLI" in offered_names()
    provider_seed.stop_review_loop(loop)
    provider_seed.remove_provider(provider["id"])
    assert "Probe CLI" not in offered_names()


def test_a_running_connection_test_does_not_protect_its_provider_and_its_history_stays(client, project, provider,
                                                                                       second_provider):
    row = provider_seed.connection_test_row(project, provider, lifecycle="running")

    provider_seed.remove_provider(provider["id"])

    assert "Probe CLI" not in offered_names()
    body = client.get(f"/api/v1/projects/{project['project_id']}/ai-connection-tests/{row['evaluation_id']}")
    assert body.status_code == 200 and body.json()["provider_name"] == "Probe CLI"
