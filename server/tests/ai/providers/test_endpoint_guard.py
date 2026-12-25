"""Endpoint guard: a personal local API connection may only talk to public internet addresses."""
import socket

import pytest

from flowgate.ai.providers import endpoint_guard as guard

PUBLIC_V4 = "93.184.216.34"
PUBLIC_V6 = "2606:4700:4700::1111"


@pytest.mark.parametrize("host", [
    "", None, "  ", "localhost", "LOCALHOST.", "api.localhost", "127.0.0.1", "127.1.2.3", "0.0.0.0", "10.0.0.5",
    "172.16.4.1", "192.168.1.1", "169.254.169.254", "100.64.0.1", "::1", "[::1]", "fe80::1%eth0", "fc00::1",
    "::ffff:10.0.0.1", "224.0.0.1", "ff02::1"])
def test_a_host_that_needs_no_lookup_to_refuse_is_blocked(host):
    assert guard.host_blocked(host) is True


@pytest.mark.parametrize("host", [PUBLIC_V4, PUBLIC_V6, "[" + PUBLIC_V6 + "]", "example.com", "api.openai.test",
                                  "localhost.example.com"])
def test_a_public_literal_or_a_name_is_not_blocked_up_front(host):
    assert guard.host_blocked(host) is False


@pytest.mark.parametrize("url", [
    "http://127.0.0.1:8080/v1", "https://localhost/v1", "http://10.1.2.3/v1", "http://[::1]/v1", "", None,
    "http://:80/v1", "http://host:notaport/v1"])
def test_a_base_url_with_an_internal_or_unusable_host_is_refused_on_save(endpoint_lookup, url):
    assert guard.url_blocked(url) is True


def test_a_base_url_of_a_public_address_is_accepted_on_save(endpoint_lookup):
    assert guard.url_blocked(f"https://{PUBLIC_V4}/v1") is False
    assert guard.url_blocked(f"http://[{PUBLIC_V6}]:8443/v1") is False


def test_a_name_is_refused_when_any_of_its_addresses_is_internal(endpoint_lookup):
    endpoint_lookup.resolves("mixed.example.test", PUBLIC_V4, "10.0.0.7").resolves("inward.example.test", "192.168.0.9")

    assert guard.url_blocked("https://mixed.example.test/v1") is True
    assert guard.url_blocked("https://inward.example.test/v1") is True


def test_a_name_that_resolves_to_public_addresses_only_is_accepted(endpoint_lookup):
    endpoint_lookup.resolves("api.example.test", PUBLIC_V4, PUBLIC_V6)

    assert guard.url_blocked("https://api.example.test/v1") is False
    assert endpoint_lookup.lookups == ["api.example.test"]


def test_a_name_that_cannot_be_looked_up_now_is_not_refused_on_save(endpoint_lookup):
    assert guard.url_blocked("https://unknown.example.test/v1") is False
    assert endpoint_lookup.lookups == ["unknown.example.test"]


def test_only_the_server_of_the_test_database_is_looked_up_for_real(endpoint_lookup, monkeypatch):
    monkeypatch.setenv("FLOWGATE_TEST_DB", "mysql")
    monkeypatch.setenv("FLOWGATE_MYSQL_TEST_DSN", "mysql://tester:secret@localhost:3306/scratch")

    assert socket.getaddrinfo("localhost", 3306, type=socket.SOCK_STREAM)[0][4][0] in ("127.0.0.1", "::1")
    assert endpoint_lookup.lookups == []
    with pytest.raises(socket.gaierror):
        socket.getaddrinfo("other.example.test", 443)
    assert endpoint_lookup.lookups == ["other.example.test"]


def test_resolve_public_returns_the_checked_addresses_and_refuses_the_rest(endpoint_lookup):
    endpoint_lookup.resolves("api.example.test", PUBLIC_V4).resolves("rebind.example.test", "127.0.0.1")

    infos = guard.resolve_public("api.example.test", 443)

    assert [info[4][0] for info in infos] == [PUBLIC_V4]
    with pytest.raises(guard.BlockedAddressError):
        guard.resolve_public("rebind.example.test", 443)
    with pytest.raises(guard.BlockedAddressError):
        guard.resolve_public("localhost", 443)
    assert endpoint_lookup.lookups == ["api.example.test", "rebind.example.test"]


def test_resolve_public_lets_a_lookup_error_through(endpoint_lookup):
    with pytest.raises(socket.gaierror):
        guard.resolve_public("unknown.example.test", 443)


def test_a_connection_to_a_name_that_now_resolves_inward_is_refused_before_any_socket_opens(endpoint_lookup):
    endpoint_lookup.resolves("rebind.example.test", "10.0.0.1")

    with pytest.raises(guard.BlockedAddressError):
        guard.create_connection(("rebind.example.test", 443), timeout=1)

    assert endpoint_lookup.lookups == ["rebind.example.test"]


@pytest.mark.parametrize("host", ["localhost", "127.0.0.1", "169.254.169.254"])
def test_a_connection_to_an_internal_host_is_refused_without_a_lookup(endpoint_lookup, host):
    with pytest.raises(guard.BlockedAddressError):
        guard.create_connection((host, 80))

    assert endpoint_lookup.lookups == []


def test_the_refusal_names_a_code_and_never_the_address(endpoint_lookup):
    endpoint_lookup.resolves("rebind.example.test", "10.9.8.7")

    with pytest.raises(guard.BlockedAddressError) as refused:
        guard.create_connection(("rebind.example.test", 443))

    assert guard.CODE_BLOCKED == "api_base_url_blocked" and guard.CODE_BLOCKED in str(refused.value)
    assert "10.9.8.7" not in str(refused.value) and "rebind" not in str(refused.value)
    assert isinstance(refused.value, OSError)
