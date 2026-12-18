"""A remote Agent's card AI starts on the address the Agent itself reached this server on (its heartbeat)."""
from types import SimpleNamespace

import pytest

from flowgate.account.settings.repository import system_settings
from flowgate.account.settings.system import runtime_values
from flowgate.ai.agents.registry import AgentService, seen_api_base
from flowgate.ai.invoke.engine.providers import remote as provider_remote
from flowgate.flow.graph.engine.nodes import operator_base
from testkit.fakes.ai_providers import completes, pull  # noqa: F401  (fixture)
from testkit.seed.ai_providers import add_agent, remote_cli_provider, remote_cli_run


def base_at(origin):
    return operator_base.base_of_request(SimpleNamespace(base_url=f"{origin}/"))


def heartbeat(agent, api_base, service=None):
    return (service or AgentService()).heartbeat(agent["credential"], {
        "agent_id": agent["agent_id"], "protocol_version": 1, "agent_version": "test", "os": "linux",
        "architecture": "x86_64", "reported_capabilities": {"ai_cli": True, "ai_api": True, "storage": False}},
        api_base=api_base)


@pytest.fixture(autouse=True)
def restarted(monkeypatch):
    """No FLOWGATE_OPERATOR_API_BASE and no remembered person's base: what a card start sees after a restart."""
    monkeypatch.setattr(operator_base._settings(), "FLOWGATE_OPERATOR_API_BASE", None, raising=False)
    operator_base._reset_for_tests()
    yield
    operator_base._reset_for_tests()


def test_the_heartbeat_keeps_the_address_the_agent_reached(agent, agent_client, heartbeat_body):
    response = agent_client.post("/api/v1/agent/heartbeat", json=heartbeat_body(agent["agent_id"]),
                                 headers={"host": "flowgate.example"})

    assert response.status_code == 200
    assert seen_api_base(agent["agent_id"]) == base_at("http://flowgate.example")


@pytest.mark.parametrize("host", ["127.0.0.1:8092", "localhost:8092", "[::1]:8092"])
def test_a_loopback_heartbeat_address_is_not_kept(agent, agent_client, heartbeat_body, host):
    agent_client.post("/api/v1/agent/heartbeat", json=heartbeat_body(agent["agent_id"]),
                      headers={"host": "flowgate.example"})

    response = agent_client.post("/api/v1/agent/heartbeat", json=heartbeat_body(agent["agent_id"]),
                                 headers={"host": host})

    assert response.status_code == 200
    assert seen_api_base(agent["agent_id"]) == base_at("http://flowgate.example")


def test_the_same_address_is_not_written_again(monkeypatch, store):
    agent = add_agent()
    service = AgentService()
    writes = []
    execute = service.s._execute

    def counted(sql, *args, **kwargs):
        if "SET seen_api_base" in sql:
            writes.append(sql)
        return execute(sql, *args, **kwargs)

    monkeypatch.setattr(service.s, "_execute", counted)

    heartbeat(agent, base_at("https://reach.example"), service)
    heartbeat(agent, base_at("https://reach.example"), service)
    heartbeat(agent, base_at("https://moved.example"), service)

    assert len(writes) == 2
    assert seen_api_base(agent["agent_id"]) == base_at("https://moved.example")


def test_after_a_restart_a_loopback_card_start_runs_on_the_agent_address(pull):
    agent = add_agent()
    heartbeat(agent, base_at("https://reach.example"))
    operator_base._reset_for_tests()
    loopback = operator_base.resolve("u-card")
    assert loopback == operator_base.loopback_base()
    worker = pull(agent, completes())
    run = remote_cli_run(api_base_url=loopback)

    status = provider_remote.execute(remote_cli_provider(agent["agent_id"]),
                                     f"POST {loopback}/inbox then GET {loopback}/help", run)

    assert status == ("started_ok", None)
    assert run["api_base_url"] == base_at("https://reach.example")
    sent = worker.received[0]["stdin_text"]
    assert f"POST {base_at('https://reach.example')}/inbox then GET {base_at('https://reach.example')}/help" in sent
    assert loopback not in sent


def test_without_an_agent_address_a_loopback_start_is_refused_as_before():
    agent = add_agent()
    loopback = operator_base.resolve("u-card")
    run = remote_cli_run(api_base_url=loopback)

    status = provider_remote.execute(remote_cli_provider(agent["agent_id"]), f"POST {loopback}/inbox", run)

    assert status == ("spawn_failed", f"{provider_remote.API_BASE}: api_base_loopback")
    assert run["api_base_url"] == loopback and run["remote_job"]["job_id"] is None


def root(base):
    return base[:-len("/api/v1")]


def person_address_stored(monkeypatch, user_id, base):
    """The person's request origin kept as e0ea1dc keeps it (``system_settings`` ``operator_base_seen_<user>``),
    which ``operator_base.remembered`` answers after a restart."""
    key = getattr(operator_base, "SEEN_KEY_PREFIX", "operator_base_seen_") + user_id
    system_settings.set_value(key, base, "string")
    if hasattr(operator_base, "use_store_in_tests"):
        monkeypatch.setattr(operator_base, "_tests_use_store", True)
    else:                                                   # a tree without e0ea1dc: read the row the same way
        in_memory = operator_base.remembered
        monkeypatch.setattr(operator_base, "remembered",
                            lambda uid: in_memory(uid) or (system_settings.get_value(key) if uid == user_id else None))


def test_a_card_prompt_moves_its_v1_and_graph_v2_addresses_to_the_agent_address(pull):
    from flowgate.ai.prompt.mention.section_helpers import _help_index_section
    agent = add_agent()
    heartbeat(agent, base_at("https://reach.example"))
    loopback = operator_base.resolve("u-card")
    prompt = _help_index_section(loopback, "tok-card")
    assert f"GET {root(loopback)}/api/v2/ai/flows/{{flow_id}}/canvas" in prompt
    worker = pull(agent, completes())
    run = remote_cli_run(api_base_url=loopback)

    status = provider_remote.execute(remote_cli_provider(agent["agent_id"]), prompt, run)

    assert status == ("started_ok", None)
    reach = base_at("https://reach.example")
    sent = worker.received[0]["stdin_text"]
    assert f"GET {reach}/help" in sent
    for read in ("canvas", "runs/current", "nodes/{node_key}"):
        assert f"GET {root(reach)}/api/v2/ai/flows/{{flow_id}}/{read}" in sent
    assert root(loopback) not in sent


def test_after_a_restart_the_agent_address_wins_over_the_stored_person_address(pull, store, monkeypatch):
    agent = add_agent()
    heartbeat(agent, base_at("https://reach.example"))
    person = base_at("https://person.example")
    person_address_stored(monkeypatch, "u-card", person)
    operator_base._reset_for_tests()
    started = operator_base.resolve("u-card")
    assert started == person
    worker = pull(agent, completes())
    run = remote_cli_run(api_base_url=started, issued_to="u-card")

    status = provider_remote.execute(remote_cli_provider(agent["agent_id"]), f"POST {started}/inbox", run)

    assert status == ("started_ok", None)
    assert run["api_base_url"] == base_at("https://reach.example")
    sent = worker.received[0]["stdin_text"]
    assert f"POST {base_at('https://reach.example')}/inbox" in sent
    assert root(person) not in sent


def test_before_the_agent_connects_the_stored_person_address_is_used(pull, store, monkeypatch):
    agent = add_agent()
    person = base_at("https://person.example")
    person_address_stored(monkeypatch, "u-card", person)
    operator_base._reset_for_tests()
    started = operator_base.resolve("u-card")
    worker = pull(agent, completes())
    run = remote_cli_run(api_base_url=started, issued_to="u-card")

    status = provider_remote.execute(remote_cli_provider(agent["agent_id"]), f"POST {started}/inbox", run)

    assert status == ("started_ok", None)
    assert run["api_base_url"] == person
    assert f"POST {person}/inbox" in worker.received[0]["stdin_text"]


def test_an_explicit_operator_base_still_wins_over_the_agent_address(pull, store, monkeypatch):
    agent = add_agent()
    heartbeat(agent, base_at("https://reach.example"))
    person_address_stored(monkeypatch, "u-card", base_at("https://person.example"))
    monkeypatch.setattr(operator_base._settings(), "FLOWGATE_OPERATOR_API_BASE", "https://ops.example", raising=False)
    started = operator_base.resolve("u-card")
    assert started == base_at("https://ops.example")
    worker = pull(agent, completes())
    run = remote_cli_run(api_base_url=started, issued_to="u-card")

    status = provider_remote.execute(remote_cli_provider(agent["agent_id"]), f"POST {started}/inbox", run)

    assert status == ("started_ok", None)
    assert run["api_base_url"] == started
    assert f"POST {started}/inbox" in worker.received[0]["stdin_text"]


def test_a_chat_keeps_the_origin_of_its_own_request(pull):
    agent = add_agent()
    heartbeat(agent, base_at("https://reach.example"))
    person = base_at("https://person.example")
    operator_base.remember("u-card", SimpleNamespace(base_url="https://person.example/"))
    worker = pull(agent, completes())
    run = remote_cli_run(api_base_url=person, issued_to="u-card", action_scope="chat")

    status = provider_remote.execute(remote_cli_provider(agent["agent_id"]), f"POST {person}/inbox", run)

    assert status == ("started_ok", None)
    assert run["api_base_url"] == person
    assert f"POST {person}/inbox" in worker.received[0]["stdin_text"]


def test_a_stored_operator_api_base_setting_is_not_used(store):
    runtime_values.use_store_in_tests(True)
    try:
        system_settings.set_value("operator_api_base", "https://saved.example.test", "string")

        assert operator_base.configured_base() is None
        assert operator_base.resolve("u-card") == operator_base.loopback_base()
        assert "operator_api_base" not in runtime_values.SPECS
    finally:
        runtime_values.use_store_in_tests(False)
