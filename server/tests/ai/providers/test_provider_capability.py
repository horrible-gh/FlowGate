"""Provider capability: what a connection may do, and the gate that keeps code changes off connections that cannot."""
import pytest

from flowgate.ai.providers import provider_capability as capability
from flowgate.ai.source.tools import api_server

CLI = {"id": "aip_cli", "name": "CLI", "enabled": True, "exec_type": "cli"}
API = {"id": "aip_api", "name": "API", "enabled": True, "exec_type": "api"}
FAIL_CLOSED = {key: False for key in capability.CAPABILITY_KEYS}


def test_a_cli_connection_can_do_everything():
    assert capability.provider_capabilities(CLI) == {key: True for key in capability.CAPABILITY_KEYS}
    assert capability.provider_capabilities({**CLI, "exec_type": "CLI"}) == {key: True for key in capability.CAPABILITY_KEYS}


def test_an_api_connection_has_source_access_and_tests_only_through_the_mediated_toolset_and_no_shell():
    ready = api_server.ready()

    assert capability.provider_capabilities(API) == {
        "source_read": ready, "source_write": ready, "shell": False, "test": ready, "flowgate_mutation": True}


@pytest.mark.parametrize("provider", [None, "cli", [], {}, {"exec_type": "cli"}, {"id": "", "exec_type": "cli"},
                                      {**CLI, "enabled": False}, {**API, "enabled": False},
                                      {"id": "x", "exec_type": "grpc"}, {"id": "x"}])
def test_an_unknown_or_disabled_connection_has_no_capability(provider):
    assert capability.provider_capabilities(provider) == FAIL_CLOSED


def test_the_fail_closed_answer_is_a_fresh_copy():
    first = capability.fail_closed_capabilities()
    first["shell"] = True

    assert capability.fail_closed_capabilities() == FAIL_CLOSED


@pytest.mark.parametrize("step_type", ["T", "TR", "tr", "t"])
def test_a_code_step_needs_source_write_and_test(step_type):
    assert capability.missing_capabilities(step_type, {**CLI, "enabled": False}) == ["source_write", "test"]
    assert capability.missing_capabilities(step_type, CLI) == []


@pytest.mark.parametrize("step_type", ["N", "D", "TS", "RV", "", None, 7])
def test_a_step_that_changes_no_code_misses_nothing_whatever_the_connection(step_type):
    assert capability.missing_capabilities(step_type, None) == []
    assert capability.missing_capabilities(step_type, {**CLI, "enabled": False}) == []


def test_an_api_connection_misses_what_the_mediated_toolset_lacks():
    expected = [] if api_server.ready() else ["source_write", "test"]

    assert capability.missing_capabilities("TR", API) == expected


def test_the_finding_names_the_step_the_connection_and_what_is_missing():
    finding = capability.capability_finding("step-3", "tr", {**CLI, "enabled": False})

    assert finding == {"step_key": "step-3", "step_type": "TR", "provider_id": "aip_cli", "provider_name": "CLI",
                       "missing_capabilities": ["source_write", "test"]}


def test_the_finding_falls_back_to_the_id_for_a_nameless_connection_and_to_nothing_for_none():
    nameless = capability.capability_finding(None, "T", {"id": "aip_x", "enabled": False, "exec_type": "cli"})
    absent = capability.capability_finding("s", "T", None)

    assert nameless["provider_name"] == "aip_x" and nameless["step_key"] == ""
    assert absent["provider_id"] is None and absent["provider_name"] is None
    assert absent["missing_capabilities"] == ["source_write", "test"]


def test_there_is_no_finding_when_the_connection_may_run_the_step():
    assert capability.capability_finding("s", "TR", CLI) is None
    assert capability.capability_finding("s", "N", None) is None
